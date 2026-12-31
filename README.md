# Garage Audio

**An open-source, self-hosted audio platform for Linux and Docker that an AI agent can operate, with
the speaker-safety limits enforced in code.**

Tune your room by asking. Connect an MCP client, or use the optional on-platform agent, and it can play
music, measure the room, tune the EQ, set crossovers and delays, and find out why there is no sound. Its
changes apply directly, without an approval step. What it cannot do is boost the EQ, remove the limiter or
play a loud test signal: see [the limits](#hard-speaker-safety-guarantees). It runs on your own hardware and
is MIT licensed.

**Try it with no audio hardware.** The demo runs the real planners and safety checks on three synthetic rooms. It needs
git and Python 3.13 or newer on Linux, and nothing to install; it plays and applies nothing and writes no output files:

```sh
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
python3 examples/room-calibration-demos/run_calibration_demo.py
```

[Try Garage Audio in 5 minutes](docs/TRY_WITHOUT_HARDWARE.md) explains the output and what to do next. The
[example packs](docs/README.md#example-packs) go further, among them the
[demo rooms](examples/room-calibration-demos/README.md) and [four DIY builds](examples/diy-builds/README.md). Then
[open an issue](https://github.com/blankenshipz/garage-audio/issues) with what was unclear, or
[send a pull request](https://github.com/blankenshipz/garage-audio/pulls).

**Connect your AI client.** The [agent and MCP integration guide](docs/AGENT_AND_MCP_INTEGRATION_GUIDE.md) takes Claude Desktop, Cursor or
OpenCode from a copied template to a first, read-only session, with four workflows to paste. The
[client kit](examples/mcp-client-kit/README.md) has the templates and a validator that looks for leaked tokens and addresses:

```sh
python3 examples/mcp-client-kit/validate_mcp_configs.py
```

| MCP server | Tools | Use it for |
|---|---|---|
| **Ops MCP**, start here | 197, of which 136 are read-only | Diagnosis, planning, measuring and DSP. Can be set to read-only |
| **Garage Audio MCP** | 116 | Playback, rooms, scenes and the rest of a running system |
| **Remote MCP** | 3 | Access over OAuth. Source only, not deployed |

The templates were checked against the server's code, not with the real client applications. If you connect one,
[tell us how it went](https://github.com/blankenshipz/garage-audio/issues).

**Start here**, from a checkout and without audio hardware:

| Goal | Path |
|---|---|
| Decide whether it suits you | [Adoption playbook](docs/ADOPTION_PLAYBOOK.md), [FAQ and decision guide](docs/FAQ_AND_DECISION_GUIDE.md), [migration and comparison](docs/MIGRATION_AND_COMPARISON.md) |
| See it work in one command | [Showcase tour](docs/GARAGE_AUDIO_SHOWCASE_AND_DEMOS.md): five real engines on example garages |
| Plan a first weekend, or go from nothing to a calibrated system | [First weekend blueprints](docs/FIRST_WEEKEND_BLUEPRINTS.md), [zero-to-calibrated walkthrough](docs/ZERO_TO_CALIBRATED_WALKTHROUGH.md) |
| Run the tests and the acoustic planners in minutes, with only Python 3.13 | [Tests](#1-look-dont-touch), [planners](#3-check-a-host-and-prepare-its-configuration) |
| Give an agent tools for your own Music Assistant or CamillaDSP | [Ops MCP server](#2-use-the-ops-mcp-server-with-your-own-music-assistant-or-camilladsp) |
| Build the dashboard image with `docker build` | [Quickstart, building without hardware](docs/guides/quickstart.md#what-you-can-build-today-without-hardware) |
| Connect Claude Desktop, Cursor, OpenCode or your own MCP client | [Agent and MCP integration guide](docs/AGENT_AND_MCP_INTEGRATION_GUIDE.md), [client kit](examples/mcp-client-kit/README.md), [technical detail](docs/guides/agent-integration.md) |
| Bring your tuning from a miniDSP, REW, AutoEQ or an AVR | [Migration guide and 15-minute quickstart](docs/MIGRATION_AND_15_MIN_QUICKSTART.md), [migration kit](examples/migration-kit/README.md) |
| Plan a garage, a workbench and a patio on one DAC | [Multi-zone guide](docs/MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md), [zone kit](examples/multi-zone-kit/README.md) |
| Treat the room on a small budget | [DIY treatment guide](docs/DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md), [planner](examples/acoustic-treatment-kit/README.md) |
| Check a deployment bundle before you install it | [Self-hosting operations runbook](docs/SELF_HOSTING_OPERATIONS_RUNBOOK.md), [preflight kit](examples/ops-runbook-kit/README.md) |
| Work through real tasks, or choose parts for a system | [Use-case cookbook](docs/guides/use-cases.md), [hardware blueprints](docs/guides/hardware-setups.md) |
| Choose hardware for a budget | [Hardware buyer's guide](docs/HARDWARE_BUYERS_GUIDE.md), [BOM rig selector](examples/hardware-bom/README.md), [starter DSP kits](docs/STARTER_KITS_GUIDE.md) |
| Check whether a computer class can run the stack, and which buffers to try | [Performance and hardware sizing](docs/PERFORMANCE_AND_HARDWARE_SIZING.md), [sizing kit](examples/hardware-sizing-kit/README.md): estimates only, no measurements |
| Start from a verified CamillaDSP preset | [Starter preset library](docs/PRESET_LIBRARY_AND_RECIPES.md): six cut-only files and a [validator](examples/starter-presets/README.md) for your edits |
| Find a garage like yours | [Case studies and room blueprints](docs/CASE_STUDIES_AND_ROOM_BLUEPRINTS.md): five example rooms with [checked configurations](examples/room-blueprints/README.md) |
| Align an active bi-amp speaker and protect its tweeter | [Bi-amp crossover alignment engine](docs/biamp-crossover-alignment-engine.md): crossover, delay and levels from driver data |
| Wire a 2.0, 2.1 or bi-amp system, and check it before the first power-on | [Hardware wiring and safety](docs/guides/hardware-wiring-and-safety.md) |
| Calibrate with a measurement microphone, from unboxing to a blind test | [Calibration workflow playbook](docs/CALIBRATION_WORKFLOW_PLAYBOOK.md), [dry run](examples/calibration-playbooks/README.md) |
| Follow one tuning job from placement to backup, with commands and output | [End-to-end DSP workflow](docs/guides/dsp-workflow-end-to-end.md) |
| Find out why there is no sound, or why a configuration is refused | [Troubleshooting and diagnostics](docs/TROUBLESHOOTING_AND_DIAGNOSTICS.md), [diagnostics kit](examples/diagnostics-kit/README.md) |
| Check what an agent can and cannot do to your speakers | [Architecture and speaker safety](docs/guides/architecture-and-safety.md), [agent autonomy and safety guide](docs/AGENT_AUTONOMY_AND_SAFETY_GUIDE.md), [safety kit](examples/agent-safety-kit/README.md) (35 guardrail cases, run locally) |

There is no one-command install of the full stack: that is still [a porting job](#4-the-full-stack-is-a-porting-job).
Nobody has run it on a second system yet, so [your test report, issue or pull request](#contributing) helps most. A
[star](https://github.com/blankenshipz/garage-audio) helps others find it.

* **The audio stack:** Music Assistant with its Spotify Connect plugin, a Squeezelite player, a private
  PipeWire graph and CamillaDSP, driving a USB DAC (a Behringer UMC1820 on the reference host). A
  supervisor stops it on faults and recovers it within limits.
* **The agent tools:** the Garage Audio MCP server (116 tools) controls the whole system. The
  [ops MCP server](docs/ops-mcp.md) (197 tools, 136 of them read-only) runs on the audio host and adds microphone capture,
  guided measurement, acoustic planning, and mains power and hum checks.
* **For people:** a web dashboard without third-party frontend code, and the `garage-audio` command. The dashboard has
  read-only planner panels, such as [speaker and seat placement](docs/dashboard.md#speaker--seat-placement-optimizer)
  (`#placement`), [room treatment](docs/dashboard.md#room-treatment-planner) (`#treatment`),
  [speaker enclosure and port tuning](docs/dashboard.md#speaker-enclosure--port-tuning) (`#enclosure`),
  [phase, polarity and crossover group delay](docs/dashboard.md#phase-polarity--crossover-group-delay) (`#phase`),
  [stereo imaging, early reflections and comb filtering](docs/dashboard.md#stereo-imaging-early-reflections--comb-filtering)
  (`#imaging`), [hardware BOM, budget and signal-chain compatibility](docs/dashboard.md#hardware-bom-budget--signal-chain-compatibility)
  (`#bom`), [AC power circuit budget and ground loops](docs/dashboard.md#ac-power-circuit-budget--ground-loop-isolation)
  (`#power`) and [speaker wire and interconnect loss](docs/dashboard.md#speaker-wire-gauge-cable-run--interconnect-loss)
  (`#cabling`). The command has checks for a stereo pair, a new profile, a cabinet, cables, a parts list, a mains circuit
  and shop noise: `garage-audio imaging`, `phase`, `profile-diff`, `enclosure`, `cabling`, `bom`, `power` and
  `noise-floor`.

It started as one person's working garage stereo and is still an early, single-installation
integration. It is **not** a plug-and-play receiver. The per-install values (install root, DAC identity
and outputs, network interface, carrier MAC, carrier image) are configuration in root-owned files, but
nobody has installed it on a second machine and no images are published.

## Status

Version 0.1.0. MIT licensed, with separately licensed components under `vendor/`.

| | What | Evidence |
|---|---|---|
| **Works on the reference host** | Spotify Connect stereo playback on UMC1820 outputs 3 and 4 | Reported by the author. Nobody else has reproduced it |
| **Works as software, no hardware needed** | The synthetic tests; the web tests; the MCP servers, including the ops server's room model and correction-proposal math; the image builds | Tests in `tests/` and `web/tests/`; CI runs the synthetic subset and the web tests, and builds the dashboard, audio and Music Assistant images |
| **Implemented but unverified on real hardware** | [Agent tuning](#agent-tuning): worker-run measurement sweeps, microphone capture (including a USB calibrated mic), applying a DSP configuration to hardware, the protection limiter; room-correction results; subwoofers (level and phase) and the four-output layouts; USB DACs other than the UMC1820; calibration-file download | The documentation for each says so. See [measure, improve, verify](docs/guides/measure-improve-verify.md) |
| **Not supported** | The legacy native generation A; arm64; non-Linux hosts; installing from published images (none exist) | [Quickstart, path 3](docs/guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job) |
| **Source only, not deployed** | The remote MCP connector; the on-platform agent (tested with scripted providers only) | [remote-mcp.md](docs/remote-mcp.md), [agent-sdk.md](docs/agent-sdk.md) |

**Docker is the supported stack.** The Docker "network owner" stack (generation B) is the
only supported deployment, and everything on the adopter path describes it. The native
generation A (the systemd units in `config/garage-*.service`,
`config/system/garage-audio-dsp.service` and `config/system/garage-speakers.service`,
`ma_provider/`, `scripts/provision.py`, `scripts/install-native` and the modules listed in
[architecture](docs/design/architecture.md#1-two-generations-in-one-tree)) is **legacy**:
kept in the tree for reference, unsupported, and not part of any guide. Questions that are
still open are listed in the [documentation index](docs/README.md#open-questions).

## Hard speaker-safety guarantees

An agent may change the sound without asking, so the limits are in the code and not in its prompt. On the
Docker stack the device worker, the only process that opens the DAC, checks them again. No agent tool can
raise them.

| Limit | Value |
|---|---|
| **Correction EQ only cuts** | Every filter has a gain of −12 to 0 dB. A boost is refused, not clamped |
| **The limiter is always there** | It is the last step on every routed output, at −12 to −0.1 dBFS (default −1), and has no "off" |
| **Measurement signals** | Peak at −12 dBFS or lower |
| **Speaker-identify tones** | −20 dBFS or lower |
| **Bi-amp tweeter high-pass** | Mandatory, at 800 Hz or higher; the owner's policy can raise that floor. Without one a bi-amp system does not play |
| **Music playback** | Stops after 4 hours (240 minutes). No timer, scene or rule extends it |

**Stricter checks for crossover plans.** The worker does not know your drivers. The
[crossover advisor](docs/crossover-advisor.md) does, if you describe them. It proposes plans and audits them; it
applies nothing, and the worker does not run this audit.

| Check | Rule |
|---|---|
| **Tweeter floor, `fs_hz` given** | At least 800 Hz **and** at least twice the tweeter's resonance, in the advisor and in the audit. Set the floor in the owner policy to match |
| **Tweeter floor, `fs_hz` missing** | The advisor uses the higher of 800 Hz and the start of the tweeter's usable range (`f_low_hz`). The audit checks only the 800 Hz floor, and warns |
| **Filter types** | The audit accepts only types it can show to be cut-only: `Gain`; `Delay`; `Biquad` `Highpass`, `Lowpass`, `HighpassFO`, `LowpassFO` and `Peaking`; `BiquadCombo` Linkwitz-Riley and Butterworth high-pass and low-pass. Any other, such as `Biquad` `Free`, `Loudness` or `LinkwitzTransform`, is a violation, and so is a gain above 0 dB |
| **Filter Q** | Above 0 and at most 1.5 for `Biquad` `Highpass` and `Lowpass`: a higher Q boosts at the corner |
| **Ported sub** | Needs a subsonic high-pass of order 2 or higher, with its corner no more than 5% below 0.7 × the port tuning. A missing or weaker one is a violation. Without `port_tuning_hz` the audit can check only a minimal corner, and warns |

The [multi-sub](docs/multisub-optimizer.md), [loudness](docs/loudness-planner.md) and
[gain staging](docs/gain-staging.md) planners only cut as well: no trim, filter gain or volume in
their plans is above 0 dB. The [sync planner](docs/zone-sync.md) only delays.

**Check a CamillaDSP configuration of your own.** The [DSP linter](docs/dsp-linter.md) (`garage-audio lint-dsp`) reads one as
JSON and fails it if an output can get above 0 dB, has no limiter, or contains something that cannot be evaluated. Name the tweeter
and ported sub outputs, and it checks their high-pass too. It is read-only, and a pass is not a permission to play loud.

**Undo.** `dsp_revert` goes back one DSP change. The chat page lists what the agent changed in each turn
(`changes_made`) and offers **Undo DSP change**. Volume, playback and room changes have no undo button.

Every limit, with where it is enforced: [architecture and speaker safety](docs/guides/architecture-and-safety.md).

**What this does not promise.** The limits bound the digital signal. They are not a loudness guarantee and do
not protect a driver from sustained power or a wrong amplifier setting. They are tested in software, not yet on
real hardware. The ops server's legacy mode, for a native CamillaDSP without the worker, has
[limits of its own](docs/ops-mcp.md#speaker-protection-limits); only there can an owner who turns on
`require_approval` allow a boost.

## Use cases

These are intended uses, not reports of results: most of this has run only with fakes and
synthetic data ([status](#status)). Longer walkthroughs:
[Real-world use-case cookbook](docs/guides/use-cases.md).

### Play music while you work

Tools mask the music, an open door lets the bass out, and the volume creeps up. The
[real-world garage recipes](docs/REAL_WORLD_GARAGE_RECIPES.md) have a cut-only starting point for a woodshop, a detailing bay, a
home gym, late-night wrenching and a driveway cookout. The [noise floor advisor](docs/noise-floor-advisor.md) says what the shop
noise masks and what a day of it does to your ears. Do not turn up to beat a tool.

### Check the microphone and sweeps before tuning

A correction is only as good as the measurement behind it. [Measurement QA](docs/measurement-qa.md) checks the
calibration file of a microphone, the levels and noise of a sweep, and how well 2 to 16 repeated sweeps agree:

```sh
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

It judges the numbers you give it and does not measure. A sweep played above -12 dBFS always fails. If the microphone
hears too little, raise its preamp gain or move it closer, not the sweep level.

### Check the parts before you buy or build

Five read-only planners work from data sheets, nameplates and typical values, so they are useful before you own anything:

* **Does this amplifier suit these speakers?** [Amplifier matching](docs/amp-matching.md) checks the load, the power, the level and
  the cable. A load below the minimum impedance of the amplifier always fails.
* **How big is the box, and how long is the port?** The [enclosure advisor](docs/enclosure-advisor.md) works out a sealed or ported
  subwoofer cabinet before you cut wood. A ported one without a subsonic high-pass always fails, and so does a cone that moves
  beyond its `xmax` at any frequency.
* **Which panels, and are they safe to hang there?** The [treatment planner](docs/treatment-planner.md) estimates the RT60 before
  and after. Material without a known fire rating fails near a heat source, and gives a warning if you do not say whether it is.
* **Does it all fit on one mains circuit, and why does it hum?** The [power and grounding advisor](docs/power-grounding-advisor.md)
  (`garage-audio power`, or the ops MCP tools `power_circuit_budget`, `ground_loop_diagnose` and
  `power_plan_audit`) adds up the loads, gives a switching order and names safe cures for hum. **Never lift the safety earth**: a
  plan that is recognized as doing so always fails.
* **Is the cable thick enough, and will it hum?** The [cabling advisor](docs/cabling-advisor.md) (`garage-audio cabling`) checks the
  gauge and the jacket of a speaker run, and the treble loss and hum risk of a signal cable. An unrated cable in a wall or ceiling
  gives a warning.

An example: an amplifier rated for 100 W at 8 ohm, with a minimum of 4 ohm, and a 4 ohm speaker rated for 40 W:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio.amp_matching import evaluate_amp_matching

report = evaluate_amp_matching(
    {'min_rated_impedance_ohm': 4, 'rated_power_8ohm_w': 100},
    [{'nominal_impedance_ohm': 4, 'min_impedance_ohm': 4, 'rms_power_w': 40, 'sensitivity_db_1w1m': 88}])
print(report['verdict'], report['violations'])
EOF
garage-audio treatment porous --preset mineral_wool_45kg --thickness-mm 100 --air-gap-mm 50
```

```text
fail ['speakers[0]: can get 200.0 W, 5.0 times its continuous rating of 40 W and above its peak rating: the voice coil can overheat.']
```

That is the output of the first command. The second shows how much a panel absorbs in each octave. All of this is calculated from
the values you enter and tested with synthetic data only: use the data sheet of the real part, and measure what you build.

### Tune a reflective garage

You have a concrete garage or workshop, a stereo or multi-channel USB DAC, and active or bi-amped speakers. The
bass booms at one spot, disappears at another, and everything rings.

```sh
garage-audio room-modes analyze --length 6 --width 4 --height 3 --front-wall 0.6 --side-wall 1.0
garage-audio decay treatment --length 6 --width 4 --height 3
garage-audio target synthesize --measurement ./measurement.json --target harman-garage \
  --max-bands 6 --max-freq 1000
```

1. [Room modes and boundary nulls (SBIR)](docs/room-acoustics.md) say which problems come from the room and
   where to move speakers, sub or seat.
2. [Decay and treatment](docs/room-decay.md) says how long the room rings (RT60) and what absorption or bass
   traps to add. From dimensions alone this is a rough estimate; an impulse response is better.
3. A [cut-only EQ plan](docs/target-curves.md) brings the remaining peaks down to a target curve.

A null is never filled with a boost: that costs amplifier power and driver travel, and the null stays. The three
commands play nothing and apply nothing. Applying the filters is a separate step, inside the limits above.

**New engines for three common garage problems.** Each applies nothing. Add `--emit-yaml` to print a cut-only CamillaDSP configuration for review:

| Problem | Engine | Try it |
|---|---|---|
| An EQ made for one spot makes the next one worse | [Multi-mic spatial averaging](docs/multi-mic-spatial-averaging-engine.md) compares 2 to 12 microphone positions and cuts only the peaks they share | `python3 -m garage_audio.multi_mic_spatial_averaging_engine --preset two_car_garage_6pos_modal_peaks` |
| Quiet music sounds thin | The [ISO 226:2003 low-volume mode](docs/equal-loudness-contour-engine.md#low-volume-mode-after-iso-2262003) lowers the midrange instead of boosting the bass. The same engine has a separate volume ladder after ISO 226:2023: use one, never both | `python3 -m garage_audio.equal_loudness_contour_engine --preset late_night_wrenching_58db_from_80db` |
| A speaker is muddy in a corner, or thin on a stand | The [baffle-step and boundary shelf mode](docs/baffle-step-boundary-engine.md#shelf-mode) offers at most one shelf that only cuts | `python3 -m garage_audio.baffle_step_boundary_engine --preset full_bsc_bookshelf_garage_corner_lowshelf_cut` |

They are estimates tested with synthetic data only. Measure before and after, and start at a low volume.

### Even out the bass with several subs

One sub is loud at one seat and weak at the next, and EQ cannot fix a difference between seats. The
[multi-subwoofer optimizer](docs/multisub-optimizer.md) works out delay, polarity and trim for 2 to 4 subs at up to 6
seats. Try it on a calculated room, then use your own measurements:

```sh
garage-audio multisub optimize --preset garage_dual_corners
garage-audio multisub optimize --file ./responses.json --ported-tuning-hz 30 --json > plan.json
garage-audio multisub simulate --file ./responses.json --plan plan.json
garage-audio multisub audit --file plan.json --ported-tuning-hz 30
```

Give the port tuning of every ported sub. Without it the plan has no subsonic high-pass, only a warning.

A second, separate [3D modal engine](docs/multisub-optimizer-engine.md)
(`python3 -m garage_audio.multisub_optimizer_engine`) covers 2 to 4 subs and 1 to 16 seats from a room model and prints a
CamillaDSP configuration for you to review. It applies nothing.

For the EQ, the [multi-seat consensus engine](docs/multi-seat-eq-consensus-engine.md) finds one set of cuts for 2 to 8 weighted
seats, such as the workbench and the sofa. One EQ moves every seat by the same amount, so it cannot make the seats more alike.

### Play the garage and the patio in step

Two zones with different buffers sound like an echo. The [zone sync planner](docs/zone-sync.md) delays the faster
zones to match the slowest, first from their settings, then from arrival times you measured:

```sh
garage-audio sync plan --zones-json ./zones.json --mode open_doorway --json > plan.json
garage-audio sync calibrate --measurements-json ./offsets.json
garage-audio sync audit --plan-json plan.json
```

At an open door the two zones can still be heard apart, because sound from the next one travels further. No delay
fixes that for both sides.

### Listen late at night

Quiet music sounds thin, because the ear loses bass first. The [loudness planner](docs/loudness-planner.md) follows
ISO 226:2003, but lowers everything else instead of boosting the bass:

```sh
garage-audio loudness contour --listening-spl 55
garage-audio loudness budget --sensitivity 88 --amp-watts 50 --distance-m 3 --target-spl 55
```

Turning the volume back up undoes the cut: the bass then gets that extra level too. The budget shows how much headroom
the amplifier has for the level you want.

### Stop a DAC from overdriving the amplifier

A DAC with a hot output clips the input of the amplifier long before the volume is high, and its hiss can be heard at
the seat. The [gain staging planner](docs/gain-staging.md) says whether that happens, recommends a cut-only trim or pad,
and lays out which DAC channel plays which speaker:

```sh
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.4
garage-audio gain-staging matrix --topology 2.1 --dac-channels 4 --json > matrix.json
garage-audio gain-staging audit --plan-json matrix.json
```

The results come from data sheet values, not from a measurement. The mixer preview has no crossover, high-pass or
limiter: every tweeter channel still needs a high-pass of at least 800 Hz, which you set yourself before you play
anything.

### Look after ears, neighbors and gear

Read-only advisors answer the questions around the sound: [hearing safety](docs/hearing-safety-advisor.md), sound at an
[open door](docs/open-door-advisor.md), [at the neighbor's](docs/acoustic-leakage-neighbor-engine.md) or in an [outdoor zone](docs/outdoor-zone-advisor.md),
[driver excursion](docs/driver-excursion-advisor.md) and [thermal compression](docs/thermal-compression-advisor.md),
[speech clarity](docs/speech-clarity-advisor.md), [mounting](docs/mounting-advisor.md) and
[vibration](docs/vibration-advisor.md). Each page says how to call it and what it cannot tell you. Their results are
estimates from the values you enter, tested with synthetic data only.

### Let an agent tune the room or find a fault

> Measure the garage, propose a correction, show me what it changes, and apply it.

The agent can measure, propose and apply on its own, but only [inside the limits](#hard-speaker-safety-guarantees): it
cannot boost, remove the limiter or lower the tweeter floor, whatever the prompt says. `dsp_revert` undoes the last
DSP change. How it works and what is untested: [agent tuning](#agent-tuning).

> Switch to the late-night scene, set a 45-minute sleep timer, and check why Spotify Connect has no sound.

| Request | Tool | What happens |
|---|---|---|
| Late-night scene | `scene_apply` | Less bass and a volume ceiling of 40%. Playback stops, and the new sound starts at the next Play. `scene_revert` goes back ([scenes](docs/listening-scenes.md)) |
| Sleep timer | `playback_sleep_timer_set` | Stops playback after 45 minutes |
| No sound | `diagnostics_analyze` | Reads every layer, from the player to the DAC, and names the one that fails. `diagnostics_remediate` applies only known-safe fixes ([diagnostics](docs/smart-diagnostics.md)) |

Use the [on-platform agent](docs/agent-sdk.md) in the dashboard, or [your own MCP client](docs/guides/mcp.md).

### Several sources, rooms and systems

* **Sources.** Play from Spotify Connect or through Music Assistant.
  [Routing rules](docs/source-routing.md) say which scene, volume limit and play time suit a source at a time of
  the week, and a simulator shows which rule wins. Nothing applies the rules by itself yet.
* **Rooms.** [Group other Music Assistant players](docs/agent-tools.md#other-rooms-and-the-sleep-timer) with the
  garage.
* **Evenings.** [Quiet-hours rules](docs/playback-schedules.md) cap the volume, choose a scene or stop playback.
  They act when an agent or a scheduled job calls `schedule_evaluate`.
* **More than one system.** Move scenes, snapshots and room profiles in a
  [profile bundle](docs/profile-bundles.md). The [fleet planner](docs/fleet-profiles.md) checks a bundle against
  every system you registered. A bi-amp bundle is `incompatible` with a system that is not bi-amped; a 2.0, 2.1 or
  2.2 configuration for a bi-amped system is marked `needs_review`, because it could feed a tweeter without a
  high-pass. The planner contacts no system; you import the bundle on each one.

### Share a calibration for a second opinion

An [audit report](docs/audit-report.md) (`audit_report_generate` in the ops MCP server, or the Python API) checks the stored settings against the speaker-safety limits, looks for
acoustic drift and conflicting rules, and masks addresses, host names, paths, serial numbers and credentials. Paste
it into an issue or give it to an agent. Masking works by pattern, so read the report before you publish it.

## What it does

Most of this is tested with fakes and synthetic data only; the [status table](#status) says what has run on
real hardware. "Planner" means that it calculates or stores records, and never plays sound or changes the sound in
use.

| Area | Features |
|---|---|
| **Listening** | Spotify Connect; a [Now playing card](docs/dashboard.md#page-layout) with transport, source volume, mute and Up next; built-in listening presets with a one-click A/B switch to the previous sound ([dashboard](docs/dashboard.md)); [listening scenes](docs/listening-scenes.md) |
| **Rooms and timers** | [Grouping other Music Assistant players with the garage, and a sleep timer](docs/agent-tools.md#other-rooms-and-the-sleep-timer); [quiet hours](docs/playback-schedules.md); [source routing rules](docs/source-routing.md) (planner, `garage-audio routing`) |
| **Speakers** | [2.0, 2.1, 2.2 and bi-amp layouts](docs/audio-configuration.md#role-based-topologies) with crossovers, and trim and delay per speaker; a [crossover, polarity and sub alignment advisor](docs/crossover-advisor.md) (planner) |
| **DACs** | A root-owned [device policy and six built-in USB DAC profiles](docs/hardware-profiles.md) |
| **Measuring and tuning** | [Sweeps, decay and distortion](docs/ops-mcp-measurement.md), a measurement report viewer in the [dashboard](docs/dashboard.md), [cut-only room correction](docs/ops-mcp-room-correction.md), [named DSP snapshots](docs/agent-tools.md#speaker-alignment-and-snapshots) |
| **Acoustic planners** | [Guided room tuning](docs/guided-room-tuning.md) (`garage-audio tune`), [target curves and cut-only auto-PEQ](docs/target-curves.md) (`target`), [room modes and SBIR](docs/room-acoustics.md) (`room-modes`), [RT60, clarity and treatment](docs/room-decay.md) (`decay`), [multi-sub alignment](docs/multisub-optimizer.md) (`multisub`), [loudness and headroom](docs/loudness-planner.md) (`loudness`), [zone sync](docs/zone-sync.md) (`sync`), [DAC-to-amplifier gain staging and channel matrix](docs/gain-staging.md) (`gain-staging`), [limiter and driver protection](docs/limiter-advisor.md) (`limiter`), [microphone and sweep checks](docs/measurement-qa.md) (`mic-check`), [acoustic panels and bass traps](docs/treatment-planner.md) (`treatment`, and a read-only [dashboard panel](docs/dashboard.md#room-treatment-planner)), [speaker coverage of the work zones](docs/coverage-advisor.md) (`coverage`), [early reflections and stereo symmetry](docs/imaging-advisor.md) (`imaging`, and a read-only [dashboard panel](docs/dashboard.md#stereo-imaging-early-reflections--comb-filtering)), [phase, polarity and group delay](docs/phase-advisor.md) (`phase`, and a read-only [dashboard panel](docs/dashboard.md#phase-polarity--crossover-group-delay)), [speaker enclosures and port tuning](docs/enclosure-advisor.md) (`enclosure`, and a read-only [dashboard panel](docs/dashboard.md#speaker-enclosure--port-tuning)). Without a command: [amplifier matching and cable loss](docs/amp-matching.md), [speaker and seat placement](docs/placement-advisor.md) (with a read-only [dashboard panel](docs/dashboard.md#speaker--seat-placement-optimizer)) |
| **Garage and listening checks** | [Mains circuit load, switching order and hum](docs/power-grounding-advisor.md) (`garage-audio power`), [shop noise, masking and daily noise dose](docs/noise-floor-advisor.md) (`garage-audio noise-floor`), [heat, cold, condensation and dust](docs/environment-advisor.md) (`environment`), [level-matched blind listening tests](docs/listening-test-advisor.md) (`listening-test`), [equipment rack heat](docs/rack-thermal-advisor.md) (`rack-thermal`). All read-only |
| **Builds, parts and design** | [Parts list, budget and signal chain](docs/bom-advisor.md) (`bom`), [cable runs](docs/cabling-advisor.md) (`cabling`), [passive crossovers](docs/passive-crossover-advisor.md), [diffusers](docs/diffuser-advisor.md), [bass traps](docs/bass-trap-advisor.md), [port air speed](docs/port-velocity-advisor.md), [boundary reflections (SBIR)](docs/sbir-reflection-advisor.md), [group delay](docs/group-delay-advisor.md). The [documentation index](docs/README.md) lists every advisor |
| **Simulators** | An [agent policy engine](docs/agent-policy-engine.md) that checks a batch of changes against the limits before a client applies any of them (a library and a command, not an MCP tool; it applies nothing); the [listening fatigue engine](docs/listening-fatigue-hearing-engine.md), which can print a cut-only protective CamillaDSP configuration for you to review |
| **Configuration checks** | A read-only [CamillaDSP safety linter](docs/dsp-linter.md) (`garage-audio lint-dsp`) with the response of every output and a comparison of two configurations; a read-only [profile diff, preset comparison and safe migration advisor](docs/profile-diff-advisor.md) (`garage-audio profile-diff`) |
| **Keeping it that way** | [Acoustic history and drift detection](docs/acoustic-history.md) against a pinned reference; [share-safe audit reports](docs/audit-report.md); a read-only [system health, baseline drift and preventive maintenance advisor](docs/maintenance-advisor.md) (`garage-audio maintenance`) |
| **Several systems** | [Portable profile bundles](docs/profile-bundles.md) (`garage-audio bundle`); a [fleet sync planner](docs/fleet-profiles.md) that knows each system's speaker layout |
| **Agents** | [MCP](docs/guides/mcp.md) over stdio or HTTP, an optional [on-platform agent](docs/agent-sdk.md) with a chat page, [smart diagnostics](docs/smart-diagnostics.md), and an [activity log](docs/agent-tools.md#activity-log) of what the tools changed |
| **Operations** | [Bounded recovery](docs/audio-recovery.md) after network, device and host faults; the [`garage-audio` command](docs/guides/cli.md) with host checks, [backup and restore](docs/operations/backup-restore.md) and a redacted support bundle |

## What you can do today

| You want to | You need | Path |
|---|---|---|
| Read the code and run the tests | Python 3.13 | [1](#1-look-dont-touch) |
| Give an agent tools for your own Music Assistant or CamillaDSP | The above and the pinned dependencies | [2](#2-use-the-ops-mcp-server-with-your-own-music-assistant-or-camilladsp) |
| Check a host, or use the acoustic planners | Python 3.13 | [3](#3-check-a-host-and-prepare-its-configuration) |
| Run the whole stack on your speakers | A Linux host, a USB DAC, and time to port it | [4](#4-the-full-stack-is-a-porting-job) |

Full detail, prerequisites and expected output are in the
[quickstart](docs/guides/quickstart.md). Every path starts with a checkout:

```sh
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
```

### 1. Look, don't touch

Needs Python 3.13 or newer. Nothing is installed, no device is opened and no other machine
is contacted.

```sh
PYTHONPATH=. python3 -B tests/audio_recovery.py
PYTHONPATH=. python3 -B tests/audio_transport_socket.py
PYTHONPATH=. python3 -B tests/ops_mcp_tools.py
node --test web/tests/*.test.js        # needs Node.js; CI uses Node 22
```

Each Python file prints a `unittest` summary ending in `OK`. Tests are run one file at a
time; `python3 scripts/run-synthetic-tests` runs the standard-library ones for you, each
without network access where the system allows it. Do not run the whole `tests/`
directory blindly;
[some files need extra dependencies, Docker or root, and some are live checks against a
real audio host](docs/guides/quickstart.md#do-not-run-the-whole-tests-directory-blindly).

### 2. Use the ops MCP server with your own Music Assistant or CamillaDSP

The ops MCP server runs on its own, without the rest of the stack. Validate the
example configuration with nothing installed:

```sh
PYTHONPATH=. python3 -B -m garage_audio.ops_mcp \
  --config config/ops-mcp.example.json --check-config
```

To serve MCP to a client, install the pinned dependencies and point it at your own copy of
the configuration:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
.venv/bin/python -m garage_audio.ops_mcp --config /absolute/path/to/config.json
```

It applies changes directly, inside fixed speaker-safety limits. For a read-only trial set
`allow_write`, `allow_playback` and `allow_measure` to `false`. Its tools have been tested
against fakes, not against a second real installation. See [quickstart, path 2](docs/guides/quickstart.md#path-2-the-ops-mcp-server-against-your-own-music-assistant-or-camilladsp)
and [ops-mcp.md](docs/ops-mcp.md).

### 3. Check a host and prepare its configuration

From a checkout, with Python 3.13 or newer and no root:

```sh
scripts/install.sh --dry-run     # show what it would write
scripts/install.sh               # write candidates to ./garage-audio-setup, then check the host
```

This installs nothing in `/etc` and starts nothing. No DAC is needed; `--dashboard-only`
prepares the dashboard alone. `scripts/install.sh --venv .venv` also installs the
[`garage-audio` command](docs/guides/cli.md) as `.venv/bin/garage-audio`. Without installing anything, write
`PYTHONPATH=. python3 -B -m garage_audio.cli` instead of `garage-audio`.

| Command | What it does |
|---|---|
| `doctor`, `status` | Check the host and say how to fix what is missing; show the setup mode and last recorded state |
| `status-page` | Serve a read-only page with the last recorded state, which works while the dashboard is down |
| `init` | Write configuration candidates for review |
| `mcp-config` | Print an MCP client entry |
| `backup`, `backup verify`, `restore` | Save rooms, measurements, profiles and policies to one file, check it, and unpack it for review. Credentials and Music Assistant's own data are not included ([guide](docs/operations/backup-restore.md)) |
| `support-bundle` | Write redacted diagnostics to attach to an issue |
| `version` | Print the version |

These are offline planners. They play nothing, contact nothing and do not change the sound in use. You supply
measurements as files:

| Command | What it does | Writes |
|---|---|---|
| `tune` | Guided room tuning in steps you can interrupt: record a measurement, propose cuts, compare, save ([guide](docs/guided-room-tuning.md)) | Its session and saved profiles |
| `target` | List, show, save and delete target curves; work out a cut-only EQ plan from a measurement ([guide](docs/target-curves.md)) | Custom curves |
| `room-modes` | Room modes, boundary nulls and placement; what the peaks and dips of a measurement probably are ([guide](docs/room-acoustics.md)) | Nothing |
| `decay` | Reverberation time and clarity, before/after comparison, treatment advice ([guide](docs/room-decay.md)) | Nothing |
| `multisub` | Delay, polarity and cut-only trim for 2 to 4 subs, so that the bass is alike at up to 6 seats; simulate or audit a plan ([guide](docs/multisub-optimizer.md)) | Nothing |
| `loudness` | Cut-only ISO 226 loudness compensation for quiet listening, and the amplifier and speaker headroom at a level ([guide](docs/loudness-planner.md)) | Nothing |
| `sync` | Delays that line up 2 to 16 zones, from their settings or measured arrival times; audit a plan ([guide](docs/zone-sync.md)) | Nothing |
| `gain-staging` | Whether a DAC overdrives the amplifier and how loud its hiss is at the seat; which DAC channel plays what; audit a plan ([guide](docs/gain-staging.md)) | Nothing |
| `limiter` | A limiter ceiling and the high-pass filters that protect a speaker driver; simulate one level; audit a plan ([guide](docs/limiter-advisor.md)) | Nothing |
| `mic-check` | Check a microphone calibration file, one sweep, and how well 2 to 16 repeated sweeps agree; a sweep above -12 dBFS fails ([guide](docs/measurement-qa.md)) | Nothing |
| `treatment` | What acoustic panels and bass traps do to the RT60 of a room; audit a plan for exits, vents, electrical equipment and fire safety ([guide](docs/treatment-planner.md)) | Nothing |
| `coverage` | Where aimed speakers can be heard clearly, and how to turn, tilt, move or delay them; a floor map; audit a plan ([guide](docs/coverage-advisor.md)) | Nothing |
| `imaging` | Early reflections of a stereo pair and where to treat them; how alike both channels are at the seat; audit a report ([guide](docs/imaging-advisor.md)) | Nothing |
| `phase` | Whether two channels add up or cancel around a crossover, with the best delay and polarity; group delay; audit a plan ([guide](docs/phase-advisor.md)) | Nothing |
| `profile-diff` | What a new audio profile changes and whether it protects the speakers less; an ordered checklist for the change; audit a result ([guide](docs/profile-diff-advisor.md)) | Nothing |
| `enclosure` | A sealed or ported cabinet for a driver, with its port, subsonic filter and highest safe power; rank 2 to 6 cabinets; audit a plan ([guide](docs/enclosure-advisor.md)) | Nothing |
| `power` | Whether the gear fits on one mains circuit, and the switching order; likely causes of hum and safe cures; audit a result ([guide](docs/power-grounding-advisor.md)) | Nothing |
| `noise-floor` | How loud the shop is and what of the music it masks; the noise dose of a day; audit a result ([guide](docs/noise-floor-advisor.md)) | Nothing |
| `lint-dsp` | Check a CamillaDSP configuration for boosts, unstable filters and a missing limiter or high-pass; show its response; compare two ([guide](docs/dsp-linter.md)) | Nothing |
| `cabling` | Speaker wire gauge and loss, signal cable treble loss and hum risk; audit a plan ([guide](docs/cabling-advisor.md)) | Nothing |
| `bom` | Whether a DAC, amplifiers, speakers and cables fit together, and a parts list against a budget; audit a plan ([guide](docs/bom-advisor.md)) | Nothing |
| `maintenance` | Drift of the system from a baseline and a preventive maintenance schedule; audit a result ([guide](docs/maintenance-advisor.md)) | Nothing |
| `rack-thermal` | The heat load of an equipment rack and the ventilation it needs; audit a result ([guide](docs/rack-thermal-advisor.md)) | Nothing |
| `environment` | Heat, cold, condensation and dust for the gear, over the seasons; audit a result ([guide](docs/environment-advisor.md)) | Nothing |
| `listening-test` | Level matching and a plan for a blind comparison; evaluate and audit the answers ([guide](docs/listening-test-advisor.md)) | Nothing |
| `routing` | Rules that choose a scene and limits by source and time; simulate them and find conflicts ([guide](docs/source-routing.md)) | The stored rules |
| `bundle` | Export scenes, snapshots and room profiles without host values; check, compare, import and roll back ([guide](docs/profile-bundles.md)) | The bundle file, or the stored records after a backup |

### 4. The full stack is a porting job

The hardware path admits exactly one USB audio interface, the one described in the root-owned
device policy. Six [built-in profiles](docs/hardware-profiles.md) help you write that policy
for your DAC; only the UMC1820 has been used on real hardware. The install root, the network interface, the carrier MAC and the carrier
image come from the root-owned boot configuration; `python3 scripts/check-host-config`
validates all of them without starting anything. No images are published. The
[quickstart](docs/guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job) lists
every blocker with its file. [Architecture](docs/design/architecture.md#10-what-is-compiled-in)
lists what is compiled in and what is configuration. The
[porting guide](docs/operations/porting.md) gives every key, its format and its error
message, and the [install procedure](docs/operations/install.md) says how far an
installation on another host can get today and where it is known to break.
[Docker packaging and gates](docs/docker-install.md) and
[everyday Spotify playback](docs/spotify-only-quickstart.md) describe the reference
installation; read them as background, not as install steps. A host that ran
the earlier, compiled-in version must follow the
[host configuration migration](docs/operations/host-config-migration.md) before its next
redeploy.

## Architecture

```mermaid
flowchart TB
  phone[Spotify app on a phone] -- "Spotify Connect over the LAN" --> SOL

  subgraph host["Linux amd64 host (root)"]
    OWNER["garage-audio-network.service<br/>scripts/audio-lifecycle.py<br/>bounded retries"]
    GUARD["guard process<br/>re-verifies every 0.2 s"]
    OPS["ops MCP server (optional)<br/>python -m garage_audio.ops_mcp"]
    OWNER --> GUARD
    OPS -. "reads state; can restart it" .-> OWNER
  end

  subgraph carrier["carrier network namespace: own DHCP lease, default-drop firewall"]
    MA["music-assistant (patched 2.10.5)"]
    SOL["Soloist: Spotify Connect receiver"]
    TR["audio-transport<br/>PipeWire + WirePlumber + squeezelite"]
    OBS["audio-observer"]
    MA --- SOL
    MA -- "slimproto" --> TR
    OBS -- "watches" --> SOL
  end

  subgraph dev["audio-device: no network"]
    CAP["pw-record"] -- "pipe" --> DSP["CamillaDSP 4.1.3"]
  end

  subgraph dash["dashboard: port 8098"]
    WEB[HTTP UI and API]
    DMCP["Garage Audio MCP server<br/>stdio or HTTP /mcp"]
  end

  TR -- "PipeWire socket on a shared volume" --> CAP
  OBS -- "one-use play ticket" --> dev
  dash -- "control socket: status, stop, DSP changes, measurement" --> dev
  DSP -- "ALSA" --> DAC["USB DAC from the device policy<br/>(reference: Behringer UMC1820)"]
  DAC -- "2 to 4 outputs" --> AMP[amplifier] --> SPK[speakers]
  agent[MCP client] -- "ssh + docker exec, or HTTP" --> DMCP
  browser[browser on the trusted LAN] --> WEB
```

The audio path in short:

1. The Spotify app connects to **Soloist**, the receiver used by Music Assistant's Spotify
   Connect plugin. Music Assistant lives in a private network namespace that has its own
   address on your LAN.
2. Music Assistant plays to a **Squeezelite** player over slimproto.
3. Squeezelite writes into a headless **PipeWire** sink. That container has no sound card.
4. A separate container with no network, the **device worker**, records from that sink with
   `pw-record` and pipes it into **CamillaDSP**.
5. CamillaDSP applies headroom, routing, optional crossovers and optional cut-only EQ,
   ends in a protection limiter, and writes to the DAC through ALSA.
6. The worker opens the DAC only after the observer has seen a fresh "playing" transition,
   and CamillaDSP starts muted at -90 dB before it is unmuted.

A root service, the **lifecycle owner**, creates all of this as one *generation*, a guard
process re-verifies it five times a second, and any change tears the generation down.
Failures are classified as recoverable, pre-admission, lease outage or terminal. The first
two are retried at most three times, a count that resets only after a generation has stayed
ready for 6 hours; a lost DHCP lease is retried without a count limit
until a lease is obtained again; terminal failures are not retried by the owner.

Details with code citations, and a glossary of the project's vocabulary:
[docs/design/architecture.md](docs/design/architecture.md).

## Requirements

For paths 1 and 2 you need only Python 3.13 or newer (and Node.js for the web tests).

For the full stack, as implemented:

| Need | Detail | Source |
|---|---|---|
| Host | Linux x86_64 with systemd and root access | `config/system/garage-audio-network.service`, `scripts/audio-lifecycle.py` |
| Containers | Docker Engine and a Compose that supports the `!reset` and `!override` tags. Minimum version is not stated in the repository | `compose.audio.yaml`, `compose.audio-network.yaml` |
| Host tools | `docker`, `ip`, `nsenter`, `nft`, `busybox` (for `udhcpc`), `tcpdump`, `/usr/bin/python3` | [audio-boot.md](docs/audio-boot.md) |
| Network | A LAN port that will give a **second DHCP lease** to an additional MAC address (macvlan). The phone must be on the same network for discovery | `garage_audio/audio_network.py` |
| Audio interface | One USB DAC with 2 to 32 output channels, described in the root-owned device policy. 48 kHz is recommended, and measurement needs it. Verified on real hardware: the Behringer UMC1820 only | [hardware-profiles.md](docs/hardware-profiles.md), `garage_audio/audio_device.py` |
| Accounts | uid 1000 owns Music Assistant and dashboard state. uids 1001 and 1002 and gid 1003 are used by the audio containers and the device nodes | `compose*.yaml`, `Dockerfile.audio` |
| Root-owned files | `/etc/garage-audio/audio-boot.json`, `/etc/garage-audio/docker-device.json`, `/var/lib/garage-audio/device-lock/`; for agent tuning also `/etc/garage-audio/tuning/tuning.json` and `/var/lib/garage-audio/approvals/` | `garage_audio/audio_boot.py`, `compose.audio-hardware.yaml` |
| Images | Three locally built images referenced by `sha256:` image id; there is no pull fallback | `garage_audio/audio_boot.py` |
| Music Assistant | Already set up, with the Spotify Connect plugin bound to player `02:00:00:00:21:01`, using the patched image from `Dockerfile.ma` | `scripts/audio-lifecycle-policy.py` |
| Amplification | Amplifiers and speakers on the outputs named in the policy: 2.0, 2.1, 2.2 or bi-amp. The reference host uses outputs 3 and 4 | [audio-configuration.md](docs/audio-configuration.md#role-based-topologies) |
| Optional | A measurement microphone (a USB calibrated mic with its calibration files, or an analogue mic on an interface input) and the `numpy` extra for the ops MCP sweep engine | `pyproject.toml` (extra `measurement`) |

Planning advice for hardware and music sources:
[docs/guides/building-your-own-system.md](docs/guides/building-your-own-system.md).

## Configuration: where host values go

Tokens live in private files (mode 0600) that the configuration only points to. The one
exception is an AI provider key, which may go in your private `.env` instead. Never commit
either.

| Where | What goes there | Reference |
|---|---|---|
| `.env`, copied from [`.env.example`](.env.example) | Compose values. Required, with no defaults: `GARAGE_MA_STATE_DIR`, `GARAGE_MUSIC_DIR`, `GARAGE_DASHBOARD_DATA_DIR`, `GARAGE_DASHBOARD_AUTH_DIR`, `GARAGE_LAN_IP`, `GARAGE_APP_AUTHORITIES`, `GARAGE_TRUSTED_LAN_AUTHORITY` (may be empty, which disables LAN access), `DASHBOARD_IMAGE`, `AUDIO_IMAGE`. For the enrollment overlay: `GARAGE_MA_ENROLLMENT_DIR`. Optional: `GARAGE_MA_PLAYER_ID` for playback tools and the [agent provider variables](docs/agent-sdk.md#choose-a-provider) | `compose.yaml`, `compose.dashboard.yaml`, `compose.audio.yaml` |
| The frozen environment file named in the boot configuration | The same, plus `MA_PATCHED_IMAGE`, `GARAGE_CONNECT_PROVIDER` and `GARAGE_MA_TOKEN_FILE`. These three appear in `.env.example` only as commented-out examples | `compose.audio-boot.yaml` |
| `/etc/garage-audio/audio-boot.json` (root, mode 0600, eleven required keys and the optional `ma_enrollment`) | Compose file list, environment file and DHCP hook, each with a sha256; image ids per role; the Soloist binary's sha256; the per-install values `install_root`, `parent_interface` (macvlan parent), `carrier_mac` and `carrier_image`; `ma_settings`, which must equal `install_root` + `/state/ma/settings.json`. Start from [`config/audio-boot.example.json`](config/audio-boot.example.json) | [porting](docs/operations/porting.md#the-boot-configuration-at-a-glance), [audio-boot.md](docs/audio-boot.md) |
| `/etc/garage-audio/docker-device.json` (root-owned) | The device policy, written by `scripts/bootstrap-container-audio.py`. **Version 2** describes any supported USB DAC: identity, channels, format, rate, two to four `outputs`, and a `layout` when there are four. **Version 1** is the UMC1820 with your unit's serial and `outputs` `[3, 4]` or `[3, 4, 5]`; [`config/audio-device-policy.example.json`](config/audio-device-policy.example.json) shows it | [hardware-profiles.md](docs/hardware-profiles.md), `garage_audio/audio_device.py` |
| `/etc/garage-audio/tuning/tuning.json` (root-owned, no group/other write; optional) | The tuning policy the device worker reads: the owner switches `hardware_apply` and `measurement`, `confirm_seconds`, `measurement_max_dbfs` and the `protection` values. **Without the file, agents may change the DSP and measure directly**, and default protection applies. A file with a switch set to `false`, as in the example, refuses those changes. Only the older operations that need an approval record require the file with the switch set to `true`. Start from [`config/audio-tuning.example.json`](config/audio-tuning.example.json); check with `scripts/check-host-config --tuning <file>` | [Agent tuning](#agent-tuning), [audio-configuration.md](docs/audio-configuration.md#hardware-apply) |
| `/var/lib/garage-audio/approvals/` (root-owned) | Short-lived human approval records, written only by `sudo scripts/approve-audio-change`. Not secrets | [ops-mcp.md](docs/ops-mcp.md#human-approval) |
| Ops MCP configuration, copied from [`config/ops-mcp.example.json`](config/ops-mcp.example.json) | Everything the ops server needs. Overridable with `GARAGE_OPS_MCP_*` variables, for example `GARAGE_OPS_MCP_CONFIG`, `GARAGE_OPS_MCP_ALLOW_WRITE`, `GARAGE_OPS_MCP_MA_URL`, `GARAGE_OPS_MCP_TOKEN_FILE` | [ops-mcp.md](docs/ops-mcp.md#configuration) |
| Your shell, on your workstation | `GARAGE_HOST=<user>@<audio-host>` for `scripts/dashboard-mcp`, `scripts/dashboard-status`, `scripts/stage` and `scripts/dashboard-stage`; `GARAGE_REMOTE_ROOT` for the last three; `GARAGE_EXPECTED_HOSTNAME` for `scripts/stage`. None of these has a default. `GARAGE_MCP_CONTAINER` names the dashboard container for `scripts/dashboard-mcp` and defaults to `garage-audio-dashboard` | the scripts themselves |
| Owner unit environment | `GARAGE_AUDIO_GUARD_HEARTBEAT_TOLERANCE`, 10 to 300 seconds, default 12 | `garage_audio/audio_network.py` |
| Remote MCP | `GARAGE_REMOTE_RESOURCE`, `GARAGE_REMOTE_ISSUER`, `GARAGE_REMOTE_JWKS_FILE`, `GARAGE_REMOTE_POLICY_FILE`, `GARAGE_REMOTE_SOURCE_REVISION` | `garage_audio/remote_mcp.py` |

Variables such as `GARAGE_AUDIO_CARRIER_ID`, `GARAGE_AUDIO_NETWORK_GENERATION` and
`GARAGE_AUDIO_LAN_LEASE` are generated by the owner for each generation
(`garage_audio/audio_boot.py`). Do not set them yourself.

Check the two root-owned files and `.env` against each other before a start; the check
is read-only and prints key names and verdicts, never values:

```sh
python3 scripts/check-host-config --boot-config /path/to/audio-boot.json \
  --device-policy /path/to/docker-device.json --env /path/to/.env
```

The few values that are still **not** configurable (such as the fixed uids and gids, the
Compose project name and the player id) are listed in
[architecture, "What is compiled in"](docs/design/architecture.md#10-what-is-compiled-in).

## MCP servers

**There is one MCP server for the whole system**, `python -m garage_audio.mcp_server`:

| | Canonical endpoint |
|---|---|
| stdio (default) | `sh scripts/dashboard-mcp` |
| Streamable HTTP | `http://127.0.0.1:8770/mcp`, with `--transport http` and a bearer token |

It controls playback, volume, presets, EQ and crossover, snapshots, rooms, measurement, room
correction, health, recovery and setup ([agent tools](docs/agent-tools.md)), and `agent_ask` hands a request to the on-platform agent. **Changes apply
directly, without an approval step.** The [fixed limits](#hard-speaker-safety-guarantees) stay.

Client entry:

```json
{"command": "sh",
 "args": ["/absolute/path/to/garage-audio/scripts/dashboard-mcp"],
 "env": {"GARAGE_HOST": "<user>@<audio-host>"}}
```

The wrapper runs `ssh -T -o BatchMode=yes`, so key-based SSH must already work. It targets a
container named `garage-audio-dashboard` unless `GARAGE_MCP_CONTAINER` is set; under the
boot overlay the container is named `garage-audio-next-dashboard`
(`compose.audio-boot.yaml`). Do not copy the dashboard token into client configuration.
The dashboard's own "copy configuration" text contains the placeholder
`<user>@<audio-host>`; replace it with your SSH target.

Two more entrypoints exist for special cases:

* **Ops MCP** (`python -m garage_audio.ops_mcp`; stdio, or HTTP on `127.0.0.1:8766`) runs on the
  audio host. It adds microphone capture, guided measurement, a legacy native CamillaDSP, and tools for
  target curves, crossover plans, room modes, placement, room decay, multiple subs, loudness, zone sync, gain staging,
  amplifier matching, speaker enclosures, room treatment, mains power and ground loops, cabling, maintenance, rack heat, passive crossovers, diffusers, the environment, blind listening tests, limiter calibration, microphone and sweep checks, bundles, routing rules, fleet planning and audit reports.
  See [ops-mcp.md](docs/ops-mcp.md).
* **Remote MCP** offers the same tools to a hosted assistant over OAuth. It is not deployed
  ("source only, unactivated"). See [remote-mcp.md](docs/remote-mcp.md) and
  [remote-oauth.md](docs/remote-oauth.md).

HTTP setup, tokens and every tool: [connecting MCP clients](docs/guides/mcp.md).

Client entry for the ops MCP server:

```json
{"command": "/absolute/path/to/garage-audio/.venv/bin/python",
 "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/config.json"],
 "cwd": "/absolute/path/to/garage-audio"}
```

## Agent tuning

An agent can measure the room and apply a correction on the Docker stack directly. Everything
here is **implemented and tested with fakes only; none of it has been run on real hardware.**

* **One worker path.** The device worker is the only process that opens the DAC, so it is
  the only DSP writer and the only source of measurement sound:
  `agent -> ops MCP (host) -> dashboard /api/operations on loopback -> device worker`.
  Set `worker.url` in the ops configuration to use it. On the Docker stack the CamillaDSP
  websocket path is retired: the EQ, delay, gain, crossover, snapshot and preset tools go through
  the worker, and `dsp_set_main_volume`, `dsp_set_mute`, `dsp_confirm_change` and
  `dsp_restore_backup` are refused. Mic capture stays on the host, in the ops server.
* **Direct apply.** No root record and no confirmation is needed. A change stops playback and
  takes effect at the next Play. `dsp_revert`, or `room_revert_correction` in the ops server,
  undoes it.
* **Owner switch.** The root-owned file `/etc/garage-audio/tuning/tuning.json` is how you switch
  direct changes off. No file: they are allowed. `hardware_apply: false` or `measurement: false`
  in the file: refused. An unusable file: refused. The worker checks the file itself, from a read-only mount.
* **Optional approval.** With `require_approval: true` the ops server also needs a record that a
  human writes with `sudo scripts/approve-audio-change`, and each change is a trial that reverts
  unless it is confirmed. It covers the ops server only. See
  [optional human approval](docs/ops-mcp.md#human-approval).
* **Cut-only.** At most six filters per channel, gain −12 to 0 dB. No boost can be
  expressed on the worker path.
* **Every speaker layout.** Corrections work on 2.0, 2.1, 2.2 and bi-amp. The device policy
  decides which outputs exist. A bi-amp system does not play until a configuration with an
  explicit tweeter high-pass is applied. See
  [audio configuration](docs/audio-configuration.md#role-based-topologies).
* **Protection.** Every compiled graph ends in a limiter on every routed output, with
  optional mains and sub high-pass filters, set by the root policy and not by proposals.
  The limiter is a clipper: it bounds the digital peak and distorts on overs. It is not a
  loudness guarantee.
* **USB calibrated mic.** A UMIK-style microphone with its 0° and 90° calibration files
  is supported, as is an analogue mic on an interface input. SPL figures are estimates
  unless you have verified them with a calibrator.
* **4-hour playback cap.** The worker stops the music after 4 hours; no tool can extend that.

Read next: [how a change reaches the speakers](docs/guides/measure-improve-verify.md#how-a-change-reaches-the-speakers),
the [commissioning order L1 to L7](docs/guides/measure-improve-verify.md#commissioning-order-l1-to-l7),
[measurement and the UMIK-style workflow](docs/ops-mcp-measurement.md#umik-style-workflow-usb-calibrated-mic),
the [host-side steps](docs/operations/install.md#10-agent-tuning-optional) and the
[refusal codes](docs/guides/troubleshooting.md#tuning-approval-trial-and-measurement-refusals).

More: [connecting MCP clients](docs/guides/mcp.md),
[what to ask an agent](docs/guides/agent-workflows.md), and the agent instructions in
[`skills/garage-audio/SKILL.md`](skills/garage-audio/SKILL.md) (`sh scripts/install-agent-skill`
symlinks them into `~/.claude/skills` and `~/.config/opencode/skills`).

## Troubleshooting

Rule zero: the generation's containers are `restart: "no"` on purpose. **Never
`docker start` or `docker rm -f` them.** Recover only by starting or restarting the owner
unit, `garage-audio-network.service`, and know that doing so can resume playback audibly.

Start with `garage-audio doctor`: it is read-only and gives a fix for each problem it finds
([how](docs/guides/troubleshooting.md#start-with-garage-audio-doctor)).

Then a read-only first look, on the audio host:

```sh
systemctl status garage-audio-network --no-pager
sudo python3 -B -m garage_audio.audio_recovery status
docker ps --filter label=garage.audio.generation
```

The second command must run from a directory where the `garage_audio` package is
importable. Where that is on an installed host depends on the release layout, which is not
documented.

| Symptom | Most likely cause | Go to |
|---|---|---|
| Visible in Spotify, shows playing, no sound; status reason `capture_connect_failed` | The device worker could not connect to the PipeWire socket (a permission race, fixed in this release) | [architecture 6.1](docs/design/architecture.md#61-visible-in-spotify-shows-playing-no-sound-the-pipewire-socket-permission-race) |
| Pressed Play, nothing happens, readiness `waiting_for_play` | Admission needs a fresh "playing" transition; a stale state after reconnect is ignored. Pause, then Play | [spotify-only-quickstart.md](docs/spotify-only-quickstart.md) |
| Owner fails at boot with a name-resolution error | Music Assistant or the resolver was not ready. Classified transient and retried, then exit 75 | [architecture 6.2](docs/design/architecture.md#62-name-resolution-failure-at-boot-the-transient-network-retry) |
| Playback paused for a while after the router changed the address | A changed DHCP address closes the generation, and the owner builds a new one with the new address: at most three retries, after 5, 30 and 120 s. (A lost lease is retried without a count limit, state `waiting_for_dhcp`.) A DHCP reservation for the carrier's MAC address on the router avoids it (a suggestion; not tested here) | [architecture 5](docs/design/architecture.md#5-supervisor-guard-and-recovery) |
| State `terminal` with a permission error after a reboot or USB replug | The DAC's device nodes are not owned `1002:1003` mode 0600 | [`skills/garage-audio/SKILL.md`](skills/garage-audio/SKILL.md) |
| Ops MCP `dsp_set_main_volume`, `dsp_set_mute`, `dsp_confirm_change` or `dsp_restore_backup` returns `not_available_worker_mode` (or a `dsp_*` tool says `camilladsp_unreachable` without `worker.url`) | Expected in the Docker topology: the CamillaDSP websocket is inside a container with no network. Do not publish it. Set `worker.url`; the EQ, delay, gain, crossover, snapshot and preset tools then go through the device worker | [ops-mcp.md](docs/ops-mcp.md#two-modes-worker-docker-stack-and-legacy) |
| A correction or sweep is refused with `hardware_apply_disabled`, `measurement_disabled`, `approval_required` or similar | The owner tuning policy switches it off or is unusable, or (`approval_required`) the ops server has `require_approval` on | [troubleshooting](docs/guides/troubleshooting.md#tuning-approval-trial-and-measurement-refusals) |
| Music stopped a while after a correction was applied | Only with `require_approval`: the trial was not confirmed, so the worker reverted it (`configuration_trial_expired`). Press Play again | [ops-mcp.md](docs/ops-mcp.md#trial-and-automatic-revert-dead-man) |

Full list: [docs/guides/troubleshooting.md](docs/guides/troubleshooting.md).

## Safety and security

* **Starting the owner can make sound.** It runs in hardware mode, and a retained Spotify
  session can resume by itself. Turn the amplifier down or disconnect the speakers before
  the first start. See "Startup sound risk" in [audio-recovery.md](docs/audio-recovery.md).
* **Never run test signals or raise amplifier gain unattended.** DSP headroom is not a
  loudness guarantee.
* **The dashboard speaks plain HTTP.** With `GARAGE_TRUSTED_LAN_AUTHORITY` set, anyone on
  that LAN gets a view-only session without a token: they can read rooms, photos and agent
  conversations, and stop the music. Use it only on a network you trust.
  Never expose port 8098 to the internet. See [dashboard.md](docs/dashboard.md).
* **What runs as root:** the lifecycle owner, its guard, and the installer and bootstrap
  scripts. The dashboard has no Docker socket and no sound device.
* **A connected agent can make sound and change settings without asking.** That is the design:
  whoever can use an MCP server controls the system inside the fixed limits. Protect the SSH
  key and the bearer tokens, and keep HTTP on loopback, a private network or behind TLS. To
  allow less, use the ops server's switches ([security model](docs/ops-mcp.md#security-model)),
  the remote connector's read-only mode, or the owner tuning policy ([agent
  tuning](#agent-tuning)). Reading container state needs the Docker socket, which is
  equivalent to root.
* **The on-platform agent sends data to the provider you configure**: your messages, tool results
  and room data. It is off until you set one up; a local model keeps the data on your network. See
  [SECURITY.md](SECURITY.md#the-on-platform-agent-and-your-data).
* **Never publish or proxy the CamillaDSP websocket.**
* **Credentials** live in private files with mode 0600. Keep them out of Git, chat
  and MCP arguments. An AI provider key can also go in `.env`, which Git ignores; keep that
  file at mode 0600 too.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Project layout

| Path | Contents |
|---|---|
| `garage_audio/` | The Python package. `audio_*.py`: the Docker stack's supervisor, worker and observer. `ops_mcp/`: the ops MCP server. `mcp_server.py`, `webserver.py`, `application.py`: the MCP server and the dashboard. `capability_registry.py`, `control_bridge.py`: the shared agent tools. `agent_*.py`: the on-platform agent. `cli.py`: the `garage-audio` command. `measurement*.py`, `room_profiles.py`, `calibration*.py`: measurement and room records. `remote_mcp.py`, `remote_oauth.py`: the undeployed remote connector |
| `web/` | The dashboard frontend: plain ES modules, no build step, with tests in `web/tests/` |
| `scripts/` | Owner entry points, installers, bootstrap and release tooling. Many are specific to the reference host. Checks: `check-host-config` (per-install configuration), `gen-audio-boot-inputs.py` (installer manifest), `check-no-host-values.py`, `check-mcp-docs.py` (MCP tool tables), `run-synthetic-tests`. `provision.py`, `install-native` and the other native helpers are legacy generation A |
| `compose*.yaml`, `Dockerfile.*` | The Docker stack. The two `*.cached` Dockerfiles depend on images that exist only on the author's host |
| `config/` | PipeWire, WirePlumber and ALSA configuration; systemd units under `config/system/` (the `garage-*.service` user units, `garage-audio-dsp.service` and `garage-speakers.service` are legacy generation A); example files ending in `.example`; USB DAC profiles in `hardware-profiles/`; the generated installer manifest `audio-boot-inputs.json` |
| `tests/` | Python tests, run one file at a time, and Playwright browser checks |
| `docs/` | Documentation. Start at [docs/README.md](docs/README.md) |
| `skills/` | Agent instructions for the MCP server |
| `profiles/` | Two shipped DSP profiles, `basic-stereo.json` and `uncalibrated.json` |
| `vendor/` | The CamillaDSP 4.1.3 binary with its source and licenses, the ALSA library sources, the Music Assistant patch, and an undeployed Squeezelite patch |
| `ma_provider/` | Legacy, unsupported: the custom Music Assistant provider plugin of the native generation A |
| `research/` | Synthetic numerical research, unrelated to the running system |
| `API_CONTRACT.md`, `API_CONTRACT_ROOM.md` | The dashboard application's typed operation contracts |

## Architecture, safety model and contributor kit

- **[Architecture and safety model](docs/ARCHITECTURE_AND_SAFETY_MODEL.md)** shows the sound and control paths, the invariants
  and the code that enforces each, and why the limits sit below any agent. Its
  [contributor preflight](examples/contributor-kit/verify_engine_pr.py) checks the test lists and the three repository checks
  before you open a pull request. It runs no tests and does not judge your formulas.
- **[Speaker directivity, toe-in and comb-filtering engine](docs/speaker-directivity-toe-in-engine.md)** estimates off-axis treble,
  sidewall and ceiling comb-filter notches, and a toe-in angle from a few distances. It is read-only and its Highshelf only cuts.
  It is an estimate from the values you enter, not a measurement.

Adopt or extend it: [open an issue](https://github.com/blankenshipz/garage-audio/issues),
[open a pull request](https://github.com/blankenshipz/garage-audio/pulls), or read the [contributing guide](CONTRIBUTING.md).

## Documentation

[docs/README.md](docs/README.md) indexes every document and says which are guides, which
are design contracts, and which are historical records of the reference installation.
Many older documents are records: follow their stated scope and do not replay their
commands against a live system.

| You want to | Guide |
|---|---|
| Try the project without hardware, and decide whether it suits you | [Adopt or integrate](docs/guides/open-source-adoption.md) |
| Connect an AI agent | [Agent integration](docs/guides/agent-integration.md) |
| See the parts, the path of a change and every limit | [Architecture and speaker safety](docs/guides/architecture-and-safety.md) |
| Follow worked examples | [Use-case cookbook](docs/guides/use-cases.md) |
| Choose parts | [Hardware blueprints](docs/guides/hardware-setups.md) |
| Wire the parts, and switch them on for the first time | [Hardware wiring and safety](docs/guides/hardware-wiring-and-safety.md) |
| Go from placement to a checked, saved tuning | [End-to-end DSP workflow](docs/guides/dsp-workflow-end-to-end.md) |
| Fix a problem | [Troubleshooting](docs/guides/troubleshooting.md), [decision tree](docs/TROUBLESHOOTING_DECISION_TREE.md) |
| Read how speaker safety is designed | [Speaker safety architecture](docs/SPEAKER_SAFETY_ARCHITECTURE.md) |
| Give an agent useful tasks | [Agent MCP cookbook](docs/AGENT_MCP_COOKBOOK.md), [home automation and voice recipes](docs/HOME_AUTOMATION_AND_VOICE_RECIPES.md) |
| Measure your own room | [DIY acoustic measurement guide](docs/DIY_ACOUSTIC_MEASUREMENT_GUIDE.md) |
| Check hardware and builds | [Hardware compatibility and builds](docs/HARDWARE_COMPATIBILITY_AND_BUILDS.md), [buyer's guide](docs/HARDWARE_BUYERS_GUIDE.md) |
| Run and harden a host | [Deployment operations runbook](docs/DEPLOYMENT_OPERATIONS_RUNBOOK.md), [Linux host hardening and tuning](docs/LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md) |
| Plan several zones or sources | [Multi-zone workshop architectures](docs/MULTI_ZONE_WORKSHOP_ARCHITECTURES.md), [streaming and source integration](docs/STREAMING_AND_SOURCE_INTEGRATION.md) |
| Contribute code, or show your build | [Contributor and plugin guide](docs/CONTRIBUTOR_AND_PLUGIN_GUIDE.md), [community showcase template](docs/COMMUNITY_SHOWCASE_TEMPLATE.md) |

Background reading moved out of this file:
[why this project exists and how it compares to an AVR](docs/guides/why-not-an-avr.md),
[planning your own system](docs/guides/building-your-own-system.md),
[what an agent can help you do](docs/guides/agent-workflows.md),
[measure, improve, verify, roll back](docs/guides/measure-improve-verify.md).

## Development

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
```

`requirements.lock` pins versions without hashes. One dependency, `camilladsp`, is fetched
as a source archive from GitHub (`requirements.txt`). The optional extra `measurement`
adds `numpy`. Installing the package adds one command, `garage-audio`
([docs](docs/guides/cli.md)); everything else is started with `python -m ...`.
There is no linter, formatter or type-checker configuration.

**Tests.** Run one file at a time: `PYTHONPATH=. python3 -B tests/<name>.py`, or the
standard-library set with `python3 scripts/run-synthetic-tests` (add `--web` for the web
tests). Web tests alone: `node --test web/tests/*.test.js`. Which files need what, and which
must not be run casually, is in the [quickstart](docs/guides/quickstart.md#do-not-run-the-whole-tests-directory-blindly).

**CI** (`.github/workflows/ci.yml`) runs, on every push and pull request:

* `python scripts/check-no-host-values.py`, which rejects the author's host-specific values
  in tracked files;
* `python scripts/gen-audio-boot-inputs.py --check`, which fails if the hash-pinned
  installer manifest `config/audio-boot-inputs.json` does not match the tree;
* `python scripts/check-mcp-docs.py`, which fails if the tool tables in
  [the MCP guide](docs/guides/mcp.md) do not match the tools in the code;
* `python scripts/publication-check.py`, which builds the package twice from a source
  snapshot and compares the results;
* an install of the lock file and the built wheel, `pip check`, and
  `scripts/publication-runtime-check.py`;
* the web tests;
* `python scripts/run-synthetic-tests --web --require-isolation`: every standard-library
  test file in its list and the web tests, each without network access;
* 15 more test files that need the pinned dependencies, `numpy==2.2.6` or the vendored
  CamillaDSP, also without network access. The `python-dependency-tests` job lists them;
* a `Dockerfile.dashboard` build with the same runtime check inside the image;
* a `Dockerfile.audio` build on top of that dashboard image, with an import check of its
  modules, and a `Dockerfile.ma` build.

CI does **not** run the rest of `tests/` (other files that need the pinned dependencies,
Docker, root or a real audio host). CI never opens an audio device.

To run the packaging check locally:

```sh
python -m pip install build==1.2.2.post1
python scripts/publication-check.py --output /absolute/private/receipt-directory
```

A wheel bundles the UI and profiles under `<venv>/share/garage-audio`
(`pyproject.toml`); `python -m garage_audio.webserver` takes a `--web` directory.
A built package is not a commissioned audio system.

## Contributing

Nobody has run this on a second system yet, so a report from yours is worth a lot, also when the install got stuck.
Ways to help, easiest first:

* **Star the repository** at [github.com/blankenshipz/garage-audio](https://github.com/blankenshipz/garage-audio), so
  that others find it.
* **Try it without hardware**: run the [five-minute demo](docs/TRY_WITHOUT_HARDWARE.md) or the [five-minute
  sandbox](docs/guides/open-source-adoption.md#five-minute-sandbox-without-hardware), which need only Python: no DAC, no
  speakers and no microphone. Then put the values of your own garage into one of the
  [eighteen recipes](docs/guides/use-cases.md), such as the
  [winter garage checkup](docs/guides/use-cases.md#15-winter-garage-checkup--hardware-bom-safety-frost-point-condensation-guard--acoustic-drift-check).
  Their output is copied from live runs of the commands with made-up numbers, not from a real garage. Open an issue with
  what was unclear or gave another output.
* **Connect what you already have**: point the
  [ops MCP server](#2-use-the-ops-mcp-server-with-your-own-music-assistant-or-camilladsp) at your own Music Assistant or
  CamillaDSP, read-only at first. It has been tested against fakes only, so your result is news. The
  [integration guide](docs/AGENT_AND_MCP_INTEGRATION_GUIDE.md) has templates for three clients: say which client and
  version worked, or send a template for another one.
* **Build one of the [hardware blueprints](docs/guides/hardware-setups.md)**, or something close, with the
  [wiring and safety guide](docs/guides/hardware-wiring-and-safety.md), and tell us which DAC and layout you used. The blueprints are worked examples, not tested systems.
* **Share a tuning**: a [profile bundle](docs/profile-bundles.md) or an [audit report](docs/audit-report.md) from your
  room. Both leave out or mask host-specific values, but names you chose are included, so read the file first.
* **[Open an issue](https://github.com/blankenshipz/garage-audio/issues)** for a bug, an idea, or an install that got
  stuck. Attach the output of `garage-audio support-bundle`; it is redacted and sends nothing by itself, but review it
  first. Report vulnerabilities through [SECURITY.md](SECURITY.md) instead.
* **[Send a pull request](https://github.com/blankenshipz/garage-audio/pulls).** Documentation, the ops MCP server, the dashboard, the acoustics math and tests can all be
  verified without hardware. A good first project is a read-only advisor: the
  [contributor guide for advisors](docs/guides/contributing-advisors.md) has a small, complete example with its test.

What is known so far: stereo playback works on real hardware, as reported by the author. 2.1, bi-amp, the limiter and
measuring are verified in software only, so reports on those help too.

Start with [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md).
Changes are recorded in [CHANGELOG.md](CHANGELOG.md). Never commit host-specific values;
use `192.0.2.10`, `<user>@<audio-host>`, `/srv/garage-audio` and `<SERIAL>`.

## License

Original code is [MIT licensed](LICENSE), copyright (c) 2026 Zach Blankenship.
The repository also contains components under other licenses in `vendor/`, including a CamillaDSP binary (GPL-3.0-only or MPL-2.0) and
ALSA library sources (LGPL). See
[third-party notices and source provenance](THIRD_PARTY_NOTICES.md).
