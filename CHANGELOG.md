# Changelog

Notable changes to Garage Audio. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions are the ones in
`garage_audio/_version.py` and the Git tags.

This file was first written after 0.1.0 was tagged. The 0.1.0 entry is reconstructed from
the Git history and the three merged pull requests; it summarises rather than lists every
commit.

"Works" in this file means what the code and its synthetic tests do. Only Spotify Connect
stereo playback has been reported working on real hardware, and only on the author's
installation. See the status table in the [README](README.md#status).

## [Unreleased]

**Agents now control the system directly.** One set of tools serves the MCP server, the
on-platform agent and the dashboard: playback, volume, EQ, presets, measurement and room
correction. Changes apply without an approval step, inside fixed speaker-safety limits; the
owner can restrict this. Also new: the `garage-audio` command, hardware profiles for ordinary USB
DACs, 2.2 and bi-amp layouts, a reworked dashboard with view-only LAN sessions, and backup and
restore.

**Read the "Breaking" entries before you upgrade.** The boot configuration schema changed, so an
existing host must act before its next redeploy, and an ops MCP configuration that leaves out the
`allow_*` keys becomes writable. Host-specific values are no longer in the source: some scripts
and Compose files now require variables that used to have the author's values as defaults.

Nearly all of this is tested with fakes and synthetic data only, not on real hardware.

### Added: hardware sizing and agent safety guides with verification kits (PRs #381, #391)

- [Performance and hardware sizing](docs/PERFORMANCE_AND_HARDWARE_SIZING.md) and its [sizing kit](examples/hardware-sizing-kit/README.md),
  `sizing_check.py`: estimates CPU, RAM, USB bandwidth and a `PASS`, `WARN` or `OVERLOAD` verdict for four computer tiers. Estimates only,
  nothing benchmarked; the full stack runs on Linux x86_64 only, so a Raspberry Pi cannot run it.
- [Agent autonomy and safety guide](docs/AGENT_AUTONOMY_AND_SAFETY_GUIDE.md) and its [safety kit](examples/agent-safety-kit/README.md),
  `verify_safety_bounds.py`: 35 safe and adversarial requests checked against the code in this checkout, read-only. Tested in software only;
  not confirmed on real speakers.

### Added: architecture and safety model with contributor preflight (PR #352)

- [Architecture and safety model](docs/ARCHITECTURE_AND_SAFETY_MODEL.md): the sound and control paths, each speaker-safety invariant with
  the code that enforces it, and how to add an engine.
- [Contributor preflight](examples/contributor-kit/verify_engine_pr.py): read-only checks of the test lists and the three repository
  checks, with an optional import and `--help` of your engine. It runs no tests.

### Added: speaker directivity, toe-in and comb-filtering engine (PR #458)

- [Speaker directivity and toe-in engine](docs/speaker-directivity-toe-in-engine.md)
  (`python3 -m garage_audio.speaker_directivity_toe_in_engine`): off-axis level, woofer and tweeter crossover match, sidewall and
  ceiling comb-filter notches and peaks, and a toe-in recommendation. Its treble cut is a cut-only Highshelf, and a request to boost a
  notch or an off-axis loss is refused. Read-only, and an estimate, not a measurement.

### Added: starter presets, room blueprints and bi-amp crossover alignment

They play and apply nothing. The configurations are checked by validators and the DSP linter, not measured or heard in a real garage.

- [Preset library and recipes](docs/PRESET_LIBRARY_AND_RECIPES.md) with [six CamillaDSP starter presets](examples/starter-presets/README.md)
  for 2.0, 2.1 and bi-amp, and a validator for your own edits (PR #363).
- [Case studies and room blueprints](docs/CASE_STUDIES_AND_ROOM_BLUEPRINTS.md) with
  [five configurations and a validator](examples/room-blueprints/README.md). Example scenarios, not customer stories (PR #372).
- [Bi-amp crossover alignment engine](docs/biamp-crossover-alignment-engine.md)
  (`python3 -m garage_audio.biamp_crossover_alignment_engine`): crossover, delay, cut-only level match and vertical lobing for an active
  two-way speaker. It refuses a tweeter high-pass below 800 Hz or twice the tweeter's resonance (PR #441).

### Added: agent and MCP client integration guide

- [Agent and MCP integration guide](docs/AGENT_AND_MCP_INTEGRATION_GUIDE.md) with a [client kit](examples/mcp-client-kit/README.md):
  templates that connect Claude Desktop, Cursor and OpenCode to the ops MCP server, and a validator that refuses real-looking tokens,
  addresses and home directories. Checked against the server's code, not with the real client applications (PR #347).

### Added: multi-mic averaging, low-volume and shelf modes, neighbor level and bass traps

They calculate from the values you enter, play and apply nothing, and are tested with synthetic data only. None has a `garage-audio`
command, MCP tool or panel.

- [Multi-mic spatial averaging engine](docs/multi-mic-spatial-averaging-engine.md)
  (`python3 -m garage_audio.multi_mic_spatial_averaging_engine`): averages 2 to 12 microphone positions, cuts only the peaks they
  share, and never boosts a null (PR #373).
- A low-volume mode after ISO 226:2003 in the
  [equal-loudness engine](docs/equal-loudness-contour-engine.md#low-volume-mode-after-iso-2262003), with adjustable strength and
  deepest cut. The ISO 226:2023 volume ladder of PR #332 stays as it is. Use one of them, never both (PR #397).
- A [shelf mode](docs/baffle-step-boundary-engine.md#shelf-mode) in the baffle step and boundary engine of PR #300: it adds up the
  baffle-step compensation of the speaker and the gain of nearby walls, and offers at most one cut-only shelf. The older subcommands
  stay as they are (PR #430).
- The [early reflection engine](docs/early-reflection-comb-filter-engine.md) of PR #320 gets an `impulse` command, with
  frequency-dependent absorption, a ranking of the surfaces, and the clarity figures C50 and D50 (PR #350).
- [Acoustic leakage and neighbor engine](docs/acoustic-leakage-neighbor-engine.md)
  (`python3 -m garage_audio.acoustic_leakage_neighbor_engine`): predicts the level next door in dBA and dBC, and can print a cut-only
  night mode. A prediction, not a compliance measurement (PR #302).
- [Bass trap advisor](docs/bass-trap-advisor.md) for porous corner traps and tuned membrane or slat traps, with fire, fiber, moisture
  and weight checks. Python only, without a command (PR #148).

### Added: migration, multi-zone, treatment and operations guides

- [Migration guide and 15-minute quickstart](docs/MIGRATION_AND_15_MIN_QUICKSTART.md) with a
  [migration kit](examples/migration-kit/README.md) that turns miniDSP, REW and AutoEQ exports into cut-only configurations. They have
  not been played on speakers (PR #339).
- [Multi-zone garage and patio guide](docs/MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md) with a [zone kit](examples/multi-zone-kit/README.md)
  for a CamillaDSP you run yourself. Designs, not tested systems (PR #337).
- [DIY acoustic treatment guide](docs/DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md) with a
  [planner](examples/acoustic-treatment-kit/README.md) for three packages. Costs and acoustic effects are estimates (PR #342).
- [Self-hosting operations runbook](docs/SELF_HOSTING_OPERATIONS_RUNBOOK.md) with a
  [preflight kit](examples/ops-runbook-kit/README.md) that audits a deployment bundle and changes nothing (PR #345).

### Fixed: a test that broke when another test was registered

- The multi-mic engine's test now checks that it is registered in `scripts/run-synthetic-tests`, not that it is the last entry. Tests
  only (PR #407).

### Changed: documentation index, README links and ops tool counts

- The [documentation index](docs/README.md) lists the guides, engines and example packs above and below, and the [README](README.md)
  links the calibration, hardware, troubleshooting and agent integration guides.
- Seven guides still gave an older count for the ops MCP server. They now say 197 tools, 136 of them read-only. Documentation only.

### Added: calibration, hardware and troubleshooting guides

- [Calibration workflow playbook](docs/CALIBRATION_WORKFLOW_PLAYBOOK.md) with a
  [dry run on three synthetic garages](examples/calibration-playbooks/README.md) (PR #329).
- Four budget tiers in the [hardware buyer's guide](docs/HARDWARE_BUYERS_GUIDE.md#four-budget-tiers) and a
  [BOM rig selector](examples/hardware-bom/README.md). Prices are approximate, and nobody has tested the builds (PR #330).
- [Troubleshooting and diagnostics runbook](docs/TROUBLESHOOTING_AND_DIAGNOSTICS.md) with a
  [diagnostics kit](examples/diagnostics-kit/README.md) that audits a CamillaDSP configuration (PR #334).
- [Diagnostics and recovery playbook](docs/DIAGNOSTICS_AND_RECOVERY_PLAYBOOK.md) with five
  [synthetic troubleshooting bundles](examples/troubleshooting-bundles/README.md) (PR #299).
- [Blind ABX calibration verification](docs/BLIND_ABX_CALIBRATION_VERIFICATION.md) with a
  [scoring script](examples/abx-listening-tests/README.md) (PR #301).
- [DIY acoustic treatment plans](docs/DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md) with an
  [RT60 estimator](examples/diy-acoustic-treatments/README.md) (PR #304).

### Added: adoption, deployment and agent guides

- [Showcase tour](docs/GARAGE_AUDIO_SHOWCASE_AND_DEMOS.md): [one command](examples/interactive-demos/README.md) runs five engines
  without hardware (PR #328).
- [Starter kits](docs/STARTER_KITS_GUIDE.md) with [four CamillaDSP configurations](examples/garage-starter-kits/README.md) (PR #289),
  and [real-world garage recipes](docs/REAL_WORLD_GARAGE_RECIPES.md) with [five more](examples/garage-audio-recipes/README.md)
  (PR #321). They are starting points, not tuned systems.
- [Migrating from REW and miniDSP](docs/MIGRATING_FROM_REW_AND_MINIDSP.md) with a
  [converter](examples/migrating-from-rew-minidsp/README.md) that only cuts (PR #307).
- [Self-hosted deployment recipes](docs/SELF_HOSTED_DEPLOYMENT_RECIPES.md) with
  [three Compose profiles](examples/docker-compose-recipes/README.md), checked with a validator but not started (PR #298).
- [Benchmarks and system sizing](docs/BENCHMARKS_AND_SYSTEM_SIZING.md) with a
  [benchmark script](examples/audio-benchmarks/README.md). Most sizing figures are estimates (PR #316).
- [AI agent and MCP quickstart](docs/AI_AGENT_AND_MCP_QUICKSTART.md) with a
  [client config kit](examples/mcp-client-configs/README.md) (PR #322), and
  [agent workflow examples](docs/AGENT_WORKFLOW_EXAMPLES.md) with [four checked tool-call files](examples/agent-workflows/README.md)
  (PR #291).
- [Home Assistant garage automations](docs/HOME_ASSISTANT_GARAGE_AUTOMATIONS.md) with
  [four blueprints](examples/home-assistant-automations/README.md), not tested in a real Home Assistant (PR #311).

### Added: acoustic and DSP planning engines

Each is a Python module with its own `python3 -m garage_audio.<module>` command. None has a `garage-audio` command, MCP tool or panel.
They calculate from the values you enter, play and apply nothing, and are tested with synthetic data only.

- Subwoofers: [cardioid and end-fire arrays](docs/subwoofer-array-cardioid-engine.md) (PR #318) and
  [excursion, port air speed and subsonic protection](docs/subwoofer-excursion-protection-engine.md) (PR #333).
- Crossovers: [active crossover designer](docs/crossover-designer-engine.md) (PR #278),
  [bi-amp and tri-amp driver alignment](docs/active-speaker-biamp-alignment-engine.md) (PR #331) and
  [passive crossover network](docs/passive-crossover-network-engine.md) (PR #303).
- Amplifiers, level and cable: [amplifier headroom](docs/amp-headroom-engine.md) (PR #283),
  [speaker sensitivity and SPL](docs/speaker-sensitivity-spl-planner.md) (PR #326) and
  [speaker wire and damping](docs/speaker-wire-damping-engine.md) (PR #306).
- Room and seats: [multi-seat EQ consensus](docs/multi-seat-eq-consensus-engine.md) (PR #325),
  [early reflections and comb filtering](docs/early-reflection-comb-filter-engine.md) (PR #320) and
  [baffle step and boundary loading](docs/baffle-step-boundary-engine.md) (PR #300).
- Quiet listening: [equal-loudness contours after ISO 226:2023](docs/equal-loudness-contour-engine.md) (PR #332) and a
  [late-night compressor](docs/dynamic-range-compressor-engine.md) (PR #312).
- Noise, speech and microphones: [ambient noise floor](docs/ambient-noise-floor-engine.md) (PR #317),
  [speech intelligibility](docs/speech-intelligibility-sti-engine.md) (PR #313) and
  [acoustic feedback and howl guard](docs/acoustic-feedback-howl-guard.md) (PR #327).
- Measuring and commissioning: [microphone calibration and loopback](docs/mic-calibration-engine.md) (PR #280) and a
  [seven-gate commissioning suite](docs/commissioning-suite.md) (PR #250).
- Running it: [DSP pipeline latency, CPU and memory budget](docs/dsp-pipeline-budget-engine.md), an unmeasured estimate (PR #324),
  and a [scene scheduler with quiet hours](docs/scene-scheduler.md) that decides but does not act (PR #251).

### Changed: the README, the documentation index and this changelog catch up

- The [documentation index](docs/README.md) lists every document under `docs/`, grouped by what you want to do, and links the
  example packs. The [README](README.md) shows how to try the project without hardware. Documentation only.

### Added: multi-sub modal engine, agent policy simulator and listening fatigue engine

- A [3D modal multi-sub engine](docs/multisub-optimizer-engine.md) (`python3 -m garage_audio.multisub_optimizer_engine`) for 2 to
  4 subs and 1 to 16 seats. It prints a CamillaDSP configuration for review and applies nothing (PR #281).
- An [agent policy engine](docs/agent-policy-engine.md) that checks a batch of changes against the safety limits, with a rollback
  plan. It is a simulator: a library and a command, not an MCP tool, and it applies nothing (PR #260).
- A [listening fatigue and hearing dose engine](docs/listening-fatigue-hearing-engine.md)
  (`python3 -m garage_audio.listening_fatigue_hearing_engine`), which can print a cut-only protective CamillaDSP configuration
  and applies nothing. It is not a measurement and not medical advice (PR #295).
- Tested with synthetic data only.

### Added: acoustic isolation and port velocity advisors

- A read-only [isolation and neighbor spill advisor](docs/isolation-advisor.md) (PR #98) and a read-only
  [port velocity and chuffing advisor](docs/port-velocity-advisor.md) (PR #249). The port velocity advisor has a command,
  `python3 -m garage_audio.port_velocity_advisor`. Neither has a `garage-audio` command, MCP tool or panel. Tested with synthetic
  data only.

### Added: zero-hardware demos and DIY builds

- [Try Garage Audio in 5 minutes](docs/TRY_WITHOUT_HARDWARE.md) with [three synthetic demo rooms](examples/room-calibration-demos/README.md)
  (PR #292).
- A [hardware compatibility and builds guide](docs/HARDWARE_COMPATIBILITY_AND_BUILDS.md) with
  [four DIY builds](examples/diy-builds/README.md) and a verifier (PR #294). The builds are worked examples, not tested systems.

### Added: adoption, operations and design guides

- [Use cases](docs/USE_CASES.md), an [adoption playbook](docs/ADOPTION_PLAYBOOK.md) and a
  [quickstart audit](examples/quickstart-audit/run_quickstart_audit.py) (PR #256).
- [Hardware buyer's guide](docs/HARDWARE_BUYERS_GUIDE.md), [agent MCP cookbook](docs/AGENT_MCP_COOKBOOK.md) (PR #262),
  [migration and comparison](docs/MIGRATION_AND_COMPARISON.md), [community showcase template](docs/COMMUNITY_SHOWCASE_TEMPLATE.md)
  (PR #264), and [FAQ and decision guide](docs/FAQ_AND_DECISION_GUIDE.md) with
  [Linux host hardening and tuning](docs/LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md) (PR #285).
- [First weekend blueprints](docs/FIRST_WEEKEND_BLUEPRINTS.md), [troubleshooting decision tree](docs/TROUBLESHOOTING_DECISION_TREE.md)
  (PR #266), [zero-to-calibrated walkthrough](docs/ZERO_TO_CALIBRATED_WALKTHROUGH.md) and
  [deployment operations runbook](docs/DEPLOYMENT_OPERATIONS_RUNBOOK.md) (PR #268).
- [Agent integration](docs/AGENT_INTEGRATION_GUIDE.md), [DIY acoustic measurement](docs/DIY_ACOUSTIC_MEASUREMENT_GUIDE.md) (PR #272),
  [speaker safety architecture](docs/SPEAKER_SAFETY_ARCHITECTURE.md), [contributor and plugin guide](docs/CONTRIBUTOR_AND_PLUGIN_GUIDE.md)
  (PR #277), [multi-zone workshop architectures](docs/MULTI_ZONE_WORKSHOP_ARCHITECTURES.md) and
  [streaming and source integration](docs/STREAMING_AND_SOURCE_INTEGRATION.md) (PR #279).
- [Home automation and voice recipes](docs/HOME_AUTOMATION_AND_VOICE_RECIPES.md) and
  [calibration case studies](docs/REAL_WORLD_CALIBRATION_CASE_STUDIES.md), which are illustrations and not measured results
  (PR #284). These guides are documentation; PR #256 also added the audit script.

### Added: guides with example planners

- [Build budget and seasonal maintenance](docs/guides/maintenance-and-bom-planning-guide.md) (PR #215),
  [outdoor and driveway zones](docs/guides/outdoor-and-driveway-audio-guide.md) (PR #216),
  [turntable, phono and analog input](docs/guides/turntable-phono-and-analog-input-guide.md) (PR #221),
  [multi-sub arrays](docs/guides/multi-sub-array-and-bass-uniformity-guide.md) (PR #248) and
  [speaker impedance and amplifier load](docs/guides/speaker-impedance-and-amp-load-guide.md) (PR #253). The scripts calculate from
  stated values and apply nothing.

### Fixed: DSP linter YAML, example presets and a delay cap

- The [DSP linter](docs/dsp-linter.md) example refuses YAML that CamillaDSP would read differently (some Unicode line breaks, and a
  leading `?` in a flow collection) and exits with 2 (PR #217).
- The hearing safety example treats `--nrr 0` as no protection, also on a dual-protection preset, and the driver excursion example
  notes when changed values are still checked with the preset's power (PR #222).
- The thermal compression advisor keeps its verdict when the pipe closes and checks YAML for cut-only gain more strictly, and the
  DAC routing example fails a delay above 20 ms (PR #261).

### Changed: a more conservative class AB efficiency in the rack thermal advisor

- The default is now the smaller of 0.55 and the class B bound for the stated duty. The old fixed 0.55 could understate the heat
  considerably. A real amplifier is below that bound, so real heat can still be higher than the new result; measure when a decision
  depends on it (PR #149).

### Added: cabling in the dashboard, on the command line and for agents

- The read-only [`#cabling` panel](docs/dashboard.md#speaker-wire-gauge-cable-run--interconnect-loss) (PR #150).
- `garage-audio cabling speaker-run`, `interconnect` and `audit`, and the agent operations `cabling.evaluate_speaker_run`,
  `cabling.evaluate_interconnect_run` and `cabling.audit_plan` (PR #151).

### Added: rack heat, passive crossover and diffuser tools in the ops MCP server

- Nine read-only tools, `rack_thermal_*`, `passive_crossover_*` and `diffuser_*`. The ops server now has 197 tools, 136 of them
  read-only (PR #153).

### Added: BOM, DSP linter and listening test tools, commands and agent operations

- Seven read-only ops MCP tools: `bom_check_compatibility`, `bom_budget_plan`, `bom_audit`, `dsp_lint_check`,
  `dsp_lint_chain_response`, `dsp_lint_diff` and `abx_level_match` (PR #137).
- `garage-audio bom` (`chain`, `budget`, `audit`), `garage-audio dsp-linter` (`check`, `response`, `diff`; the checks of `lint-dsp`
  with configuration and options in one JSON object) and `garage-audio listening-test` (`level-match`, `plan`, `evaluate`,
  `audit`) (PR #140).
- The agent operations `bom.validate_signal_chain`, `bom.evaluate_budget`, `bom.audit_plan`, `listening_test.level_match`,
  `listening_test.plan`, `listening_test.evaluate` and `listening_test.audit` (PR #140).
- They calculate and report; they play and apply nothing.

### Added: maintenance, rack heat, environment and power surfaces

- Nine read-only ops MCP tools for maintenance, cabling and profile diff (PR #142).
- `garage-audio maintenance`, `rack-thermal` and `environment`, with their agent operations (PR #146).
- The read-only [`#power` panel](docs/dashboard.md#ac-power-circuit-budget--ground-loop-isolation) for circuit budget and ground
  loops (PR #145).

### Added: more read-only advisors

All are Python modules, some with their own `python3 -m` command. They have no `garage-audio` command, MCP tool or panel unless
another entry says otherwise. None plays or applies anything, and all are tested with synthetic data only.

- [Rack thermal](docs/rack-thermal-advisor.md) (PR #141), [passive crossover](docs/passive-crossover-advisor.md) (PR #144),
  [diffuser](docs/diffuser-advisor.md) (PR #147), [vibration](docs/vibration-advisor.md) (PR #154),
  [open door](docs/open-door-advisor.md) (PR #157), [measurement sweep](docs/sweep-advisor.md) (PR #161).
- [Mounting](docs/mounting-advisor.md) (PR #165), [network audio](docs/network-audio-advisor.md) (PR #169),
  [analog input](docs/analog-input-advisor.md) (PR #174), [headphone monitor](docs/headphone-monitor-advisor.md) (PR #178),
  [outdoor zone](docs/outdoor-zone-advisor.md) (PR #185), [latency and codec](docs/latency-codec-advisor.md) (PR #191).
- [Sample rate](docs/sample-rate-advisor.md) (PR #196), [speech clarity](docs/speech-clarity-advisor.md) (PR #201),
  [driver excursion](docs/driver-excursion-advisor.md) (PR #205), [hearing safety](docs/hearing-safety-advisor.md) (PR #210),
  [phono cartridge](docs/phono-cartridge-advisor.md) (PR #214), [SBIR reflection](docs/sbir-reflection-advisor.md) (PR #220).
- [Feedback margin](docs/feedback-margin-advisor.md) (PR #227), [loudness contour](docs/loudness-contour-advisor.md) (PR #233),
  [group delay](docs/group-delay-advisor.md) (PR #240), [thermal compression](docs/thermal-compression-advisor.md) (PR #245).

### Fixed: safety findings in advisors, examples and hardware profiles

- A ported enclosure's default subsonic filter follows the tuning its port length really gives (PR #158).
- The Scarlett 2i2 and miniDSP Flex hardware profiles match only their own devices (PR #177).
- The commissioning pre-flight checker refuses line breaks hidden in YAML comments (PR #180).
- The rack power example counts stated amplifier, subwoofer and other equipment power in the circuit budget (PR #190).
- Speech clarity judges hearing safety on the total level and fails from 95 dBA (PR #211).
- The rack thermal example keeps the named circuit's wire gauge when its breaker is overridden, and a thermal failure stays a
  failure when airflow is unknown (PR #228).
- The mounting vibration example limits the isolation natural frequency to the range its rattle check accepts, and says so
  (PR #236).
- Closed-pipe exit codes, input limits, the 20 ms delay cap, the limiter bound and the ported subsonic guard in several advisors and
  examples (PRs #242 and #247).

### Added: guides, examples and project documentation

- Project files and reference documents: build blueprints (PR #155), contributing and security playbooks and safety invariants
  (PR #156), troubleshooting runbook and prompt library (PR #159), issue forms and checklists (PR #160), comparison and buying
  guide (PR #162), starter CamillaDSP profiles (PR #163), MCP client config templates (PR #164).
- Walkthroughs and tools: example measurements (PR #166), deployment templates (PR #168), architecture diagrams and glossary
  (PR #167), Python SDK examples (PR #170), REW and AutoEQ interop (PR #171), hardware compatibility (PR #172), Day-0
  commissioning (PR #173), listening scenes and automation (PR #175), multi-sub walkthrough (PR #176), Home Assistant, REST and
  MQTT (PR #179).
- Guides with examples: PRs #181, #183, #184, #186, #187, #188, #189, #192, #193, #194, #195, #197, #198, #199, #200, #202,
  #203, #204, #206, #207, #208, #209, #212, #213, #218, #219, #223, #224, #225, #226, #229, #230, #231, #232, #234, #235, #237,
  #238, #239, #241, #243, #244 and #246. The [documentation index](docs/README.md#guides) lists them.
- Install and hardware profile docs synced, with a guide to DIY acoustic panels (PR #182).
- Documentation waves, including recipes and changelog entries (PRs #100, #127, #139, #143 and #152).

### Added: scenes, room history, routing, fleet planning and acoustic planners

These were merged without entries here. The acoustic planners change no sound, though target curves can be saved. Listening
scenes, quiet hours, the sleep timer and profile bundle imports can change playback or stored settings when asked. Ops write
tools also store routing rules, acoustic history records, fleet targets, and guided-tuning sessions and profiles.

The new `garage-audio` commands here are `tune`, `bundle`, `routing`, `target`, `room-modes`, `decay`, `multisub`, `loudness`,
`sync`, `gain-staging` and `mic-check`.

- Dashboard tool timeline, quick actions and health strip, and the read-only agent operation `agent.context` (PR #39).
- [Listening scenes](docs/listening-scenes.md) and [guided room tuning](docs/guided-room-tuning.md), both new since 0.1.0, with
  their ops MCP tools (PR #40) and a dashboard panel for scenes and source routing (PR #51).
- Portable [profile bundles](docs/profile-bundles.md) (PRs #41 and #46), and [quiet hours and a sleep
  timer](docs/playback-schedules.md), which never start playback, and whose volume ceilings only lower the volume (PR #42).
- [Acoustic history and drift](docs/acoustic-history.md), with agent operations, a dashboard panel and ops MCP tools (PRs #43,
  #44 and #62),
  [source routing](docs/source-routing.md) (PR #45), [fleet planning](docs/fleet-profiles.md) (PR #47) and
  [audit reports](docs/audit-report.md) (PR #49).
- [Target curves](docs/target-curves.md) (PR #50), [crossover advisor](docs/crossover-advisor.md) (PR #52),
  [room modes](docs/room-acoustics.md) (PR #54), [room decay](docs/room-decay.md) (PR #58),
  [multi-sub](docs/multisub-optimizer.md) (PR #61).
- [Loudness](docs/loudness-planner.md) (PRs #64 and #71), [zone sync](docs/zone-sync.md) (PR #67),
  [gain staging](docs/gain-staging.md) (PR #70), [measurement QA](docs/measurement-qa.md) (PR #75).
- Dashboard panels for target curves and audit reports (PR #56), room modes and crossover (PR #63), room decay and multi-sub
  (PR #66), and loudness, quiet hours and the sleep timer (PR #72).
- Ops MCP tools and agent operations for many of these (PRs #53, #55, #57, #59, #65, #69, #74 and #76), hardening of the
  crossover audit, room decay, multi-sub and tuning ledger (PR #68), and README and guide refreshes (PRs #60 and #73).

### Added: smart diagnostics, conversation management and more ops MCP tools

- [Smart diagnostics](docs/smart-diagnostics.md): `diagnostics_analyze` names the layer that stops the sound and changes nothing.
  `diagnostics_remediate` applies only four fixes, each at most once: abort a measurement that blocks playback, revert an
  expired or broken trial (worker mode only), unmute, which can make a running stream audible, and run one recovery while
  nothing plays. Use `dry_run` first (PR #33). The ops MCP server has both, and `system_capabilities` (PR #38).
- The ops MCP tools `dsp_update_peq`, `dsp_set_channel_delay` and `dsp_set_channel_gain` now work in worker mode (the Docker
  stack), through the device worker. By default they apply without human approval (`require_approval: false`); an owner policy
  with `hardware_apply: false` still refuses them (PR #34).
- New worker-mode ops MCP tools (PR #34): `dsp_set_crossover` and `dsp_preset_apply` change the DSP configuration, also without
  approval by default. `dsp_ab_compare` can switch between the configurations before and after a change. `dsp_preset_list` is
  read-only. `dsp_identify_speaker` plays three short tones on one speaker.
- In worker mode, applying a DSP change stops playback, and the change takes effect at the next Play. It is kept until
  `room_revert_correction` undoes it; with `require_approval: true` it is a trial that must be confirmed (PR #34).
- The agent operations `agent.session.rename`, `.clear` and `.export`, a list of the changes each agent turn made, and a one-step
  undo of its last DSP change (PR #35).

### Changed: a pre-purchase recipe, and links from the parts list to maintenance

- The [use-case cookbook](docs/guides/use-cases.md#18-hardware-bom-signal-chain-compatibility--budget-pre-purchase-check) has a
  recipe for checking a parts list before you buy (18): the signal chain and tweeter capacitors of a bi-amp system with a subwoofer, a
  budget with optional items, and an audit of edited results, with output from live runs. It now has eighteen recipes.
- The [quickstart](docs/guides/quickstart.md#from-parts-list-to-maintenance) and the
  [wiring guide](docs/guides/hardware-wiring-and-safety.md) link the BOM advisor, the cabling advisor, the maintenance advisor and the
  `#bom`, `#imaging` and `#phase` panels in the order of a build.
- The README and the [documentation index](docs/README.md) list the `#bom` panel of PR #136.
- Recipe 18, recipe 15, the quickstart and the documentation index name the read-only ops MCP tools of PR #137 for the BOM
  advisor: `bom_check_compatibility`, `bom_budget_plan` and `bom_audit`.
- They also name the command `garage-audio bom` and the agent operations of PR #140.
- This changelog has the entry for PR #136. Documentation only.

### Added: hardware BOM, budget and signal-chain panel in the dashboard

- The read-only [`#bom` panel](docs/dashboard.md#hardware-bom-budget--signal-chain-compatibility) on **Measure** checks whether a DAC, amplifiers,
  speakers and cables fit together, adds up a parts list against a budget and names optional items that could be dropped, and audits an
  edited plan, which fails if anything is missing, changed or unreadable.
- It calculates in the browser with the rules of `garage_audio/bom_advisor.py`. It buys, saves, plays and applies nothing. Tested with
  synthetic data only (PR #136).

### Changed: a cable run recipe, and the safety rules of gain staging and profile changes

- The [use-case cookbook](docs/guides/use-cases.md#17-long-garage-speaker-wire--interconnect-run-check) has a recipe for long cable
  runs in a garage (17): speaker wire overhead, a signal cable near a 240 V circuit, and an audit of edited results, with output from
  live runs.
- The [architecture and safety guide](docs/guides/architecture-and-safety.md#gain-staging-and-profile-changes) describes the rules of
  PR #133. The README and the [documentation index](docs/README.md) list the cabling advisor.
- This changelog has the entries for PRs #130 and #133. Documentation only (PR #138).

### Fixed: safety of the gain staging audit and the profile diff

Five findings of a native Fable safety review; the maintenance advisor had none. Plans that passed before can now warn or fail (PR #133).

- **Clipping:** the gain staging audit counts `amp_input_sensitivity_dbu`, and the worst of contradicting levels. A stated `overdrive_db`
  above 0 fails, and so does a `headroom_margin_db` or `digital_clip_point_dbfs` below 0.
- **Tweeter:** a stated high-pass below the highest stated `min_hpf_hz` fails.
- **Placement:** analyses and mixer sources are checked wherever they are in a plan.
- **Channels:** `dac_channel_1based` and the `in` and `out` of a mixer must be whole numbers, not `true` or `1.0`.
- **Profile diff:** a `2.0` profile that leaves out the protection of a ported sub no longer passes, unless the old profile stated nothing
  about the sub. A change from `2.1` to `2.0` gives a warning;
  otherwise the lost protection warns or fails.
- The dashboard audit (`web/sync_gain.js`) has the four gain staging fixes too. Tested with synthetic data only.

### Added: speaker wire gauge, cable run and interconnect loss advisor

- `garage_audio/cabling_advisor.py` checks the gauge, conductor and jacket of a speaker run, and the treble loss and hum risk of a signal
  cable ([cabling advisor](docs/cabling-advisor.md)). It also audits a result.
- Python only, with no command, no MCP tool and no dashboard panel. Read-only: it measures, plays and applies nothing. Tested with
  synthetic data only (PR #130).

### Changed: guides for the power, noise floor and enclosure commands, and a pre-flight recipe

- The [power and grounding](docs/power-grounding-advisor.md), [noise floor](docs/noise-floor-advisor.md) and
  [enclosure](docs/enclosure-advisor.md) pages describe the commands, exit statuses and agent operations of PR #131. The
  [environment](docs/environment-advisor.md) page names its three ops MCP tools.
- The README and the [documentation index](docs/README.md) list the new commands and the `#imaging` panel of PR #132.
- The [use-case cookbook](docs/guides/use-cases.md#16-stereo-imaging-power-circuit--subwoofer-enclosure-pre-flight-check)
  has a recipe that checks stereo imaging, the mains circuit and a subwoofer cabinet before anything is built (16), with output
  from live runs.
- This changelog has the entries for PRs #131 and #132. Documentation only (PR #135).

### Changed: a winter checkup recipe, and the safety rules of the read-only advisors

- The [use-case cookbook](docs/guides/use-cases.md#15-winter-garage-checkup--hardware-bom-safety-frost-point-condensation-guard--acoustic-drift-check)
  has a recipe for a winter garage checkup (15): tweeter protection in a parts list, frost on the equipment, due maintenance and
  acoustic drift, with output from live runs.
- The [architecture and safety guide](docs/guides/architecture-and-safety.md#parts-list-climate-and-listening-tests) describes the rules
  of PR #128. The README and the [documentation index](docs/README.md) list the maintenance advisor.
- This changelog has the entries for PRs #126, #128 and #129. Documentation only (PR #134).

### Added: commands and agent operations for the power, noise floor and enclosure advisors

- `garage-audio power` (`budget`, `ground-loop`, `audit`), `garage-audio noise-floor` (`floor`, `exposure`, `audit`) and
  `garage-audio enclosure` (`design`, `compare`, `audit`) read JSON and print a summary, or the whole result with `--json`. An
  unsafe result exits with 1.
- Nine read-only operations for agents: `power.circuit_budget`, `power.ground_loop`, `power.audit_plan`, `noise_floor.evaluate`,
  `noise_floor.session_exposure`, `noise_floor.audit_plan`, `enclosure.design`, `enclosure.compare` and `enclosure.audit_plan`
  ([API contract](API_CONTRACT.md)).
- They store, switch, play and apply nothing. Tested with synthetic data only (PR #131).

### Added: stereo imaging, early reflections and comb filtering in the dashboard

- **Stereo imaging, early reflections & comb filtering** (`#imaging`) on **Measure** shows where the first reflections of two
  speakers come from, which frequencies they cancel at the seat and whether both channels are alike there, and audits an edited plan
  ([dashboard](docs/dashboard.md#stereo-imaging-early-reflections--comb-filtering)). It calculates in the browser with the rules of
  `garage_audio/imaging_advisor.py`; tests compare the two.
- The panel is read-only: it plays, saves and applies nothing. What the audit cannot confirm fails. Tested with synthetic data only
  (PR #132).

### Changed: ops MCP tool counts, advisor access and quickstart

- The [ops MCP page](docs/ops-mcp.md) and the architecture guide give the current count of 172 tools, 111 of them read-only. The
  [imaging](docs/imaging-advisor.md) and [coverage](docs/coverage-advisor.md) pages name the ways to use each advisor.
- The [quickstart](docs/guides/quickstart.md) and the [contributor guide for advisors](docs/guides/contributing-advisors.md) are updated.
  Documentation only (PR #129).

### Fixed: safety of the BOM, environment and listening test advisors

Findings of a safety review. Plans that passed before can now warn or fail (PR #128).

- **BOM:** `tweeter_protection_cap: false` wins over item names. End caps, dust caps, cap screws and names that state a lack no longer
  count as capacitors. A stated tweeter capacitor without a listed tweeter gives a warning.
- **Environment:** with a dew point below 0 degrees C, the condensation margin counts from the higher of the dew point and the frost
  point. New field: `frost_point_c`.
- **Listening test:** a matched `measured_spl_db` more than 3 dB above the planned level gives a warning, and fails above 100 dB.
- Tested with synthetic data only.

### Added: system health, baseline drift and preventive maintenance advisor

- `garage_audio/maintenance_advisor.py` compares a checkup with a baseline, names likely causes with an inspection checklist, and says
  which maintenance task is due ([maintenance advisor](docs/maintenance-advisor.md)). It also audits a result.
- Python only, with no command and no MCP tool. Read-only: it measures, plays and applies nothing, and keeps no record. Tested with
  synthetic data only (PR #126).

### Changed: guides for the new commands and tools, and a stereo and phase recipe

- The [use-case cookbook](docs/guides/use-cases.md#14-stereo-imaging--submain-phase-alignment-check) has a recipe for stereo imaging and
  the alignment of sub and main speakers (14), with output from live runs. Recipe 13 names the new `profile-diff` command.
- The README, the [documentation index](docs/README.md), the [agent integration guide](docs/guides/agent-integration.md) and the phase,
  noise floor and profile diff pages name the commands and MCP tools that exist now. The index lists the BOM advisor.
- `scripts/check-mcp-docs.py` accepts the field names `phase_deg` and `coverage_pct`. Otherwise documentation only.

### Added: speaker coverage, stereo imaging and phase tools in the ops MCP server

- Nine read-only tools: `coverage_evaluate`, `coverage_map`, `coverage_plan_audit`, `imaging_mirror_points`, `imaging_comb_filter`,
  `imaging_plan_audit`, `phase_crossover_align`, `phase_group_delay` and `phase_plan_audit`
  ([MCP guide](docs/guides/mcp.md#speaker-coverage-stereo-imaging-and-phase)). The server now has 172 tools instead of 163, and 111 of
  them are read-only.
- They compute from their arguments only, store nothing, play nothing and measure nothing. Tested with synthetic data only (PR #125).

### Added: phase, polarity and crossover group delay in the dashboard

- **Phase, polarity & crossover group delay** (`#phase`) on **Measure** shows how two channels add up around a crossover, compares the
  group delay of a filter chain with what is audible, classifies measured dips and audits an edited plan
  ([dashboard](docs/dashboard.md#phase-polarity--crossover-group-delay)). It calculates in the browser with the rules of
  `garage_audio/phase_advisor.py`; tests compare the two.
- The panel is read-only: it plays, saves and applies nothing. What the audit cannot read fails. Tested with synthetic data only
  (PR #124).

### Added: commands and agent operations for stereo imaging, phase and profile diffs

- `garage-audio imaging` (`reflections`, `symmetry`, `audit`), `garage-audio phase` (`summation`, `group-delay`, `audit`) and
  `garage-audio profile-diff` (`diff`, `plan`, `audit`) read JSON and print a summary, or the whole result with `--json`.
- Nine read-only operations for agents: `imaging.early_reflections`, `imaging.stereo_symmetry`, `imaging.audit_plan`,
  `phase.polarity_summation`, `phase.group_delay`, `phase.audit_plan`, `profile_diff.diff`, `profile_diff.migration_plan` and
  `profile_diff.audit` ([API contract](API_CONTRACT.md)).
- They store, play and apply nothing. Tested with synthetic data only (PR #123).

### Changed: limiter troubleshooting, safety guide and a recipe for comparing profiles

- The troubleshooting guide shows the current limiter ceiling of -8.99 dBFS, and the
  [architecture and safety guide](docs/guides/architecture-and-safety.md) describes the stricter power and noise rules of PR #119.
- The [use-case cookbook](docs/guides/use-cases.md) has a recipe for comparing two profiles and planning a change with a way back (13).
- This changelog has the entries for PRs #115 to #120. Documentation only (PR #122).

### Added: hardware BOM, budget and signal chain advisor

- `garage_audio/bom_advisor.py` checks a parts list before you buy: whether the DAC, amplifiers, speakers and cables fit together, and
  whether the list fits the budget without leaving out something you need ([BOM advisor](docs/bom-advisor.md)). It also audits a result.
- Python only, with no command and no MCP tool. It looks up no prices and buys nothing. Tested with synthetic data only (PR #121).

### Changed: limiter, DSP linter and measurement guides follow the safety review, and a guide for new advisors

- The [limiter](docs/limiter-advisor.md), [DSP linter](docs/dsp-linter.md) and [measurement QA](docs/measurement-qa.md) guides describe
  the stricter rules of PR #114, with example output from the current code. The default limiter ceiling in the example is now
  -8.99 dBFS.
- New: a [contributor guide for advisors](docs/guides/contributing-advisors.md) on building, testing and exposing read-only advisors
  that use only the standard library.
- Documentation only (PR #120).

### Fixed: safety of the power, noise and coverage advisors

Five findings of a safety review. Plans that passed before can now fail (PR #119).

- **Power:** 125 % of the continuous loads plus all other loads must fit the breaker. More wordings that lift the safety earth or
  bypass a GFCI are rejected, and so are larger breakers or fuses. Naming a signal as the purpose no longer excuses lifting the earth.
  The audit fails a plan with too much text to screen. The check still looks for English phrases and can miss others.
- **Noise:** while the music has to pause, the remaining playback time is 0 and there is no advice to use a limiter.
- The review covered the coverage advisor too; its code did not change. Tested with synthetic data only.

### Added: speaker enclosure and port tuning in the dashboard

- **Speaker enclosure & port tuning** (`#enclosure`) on **Measure** designs a sealed or ported cabinet, compares 2 to 6 of them and
  audits an edited plan, with curves for the response, the port air velocity and the cone excursion
  ([dashboard](docs/dashboard.md#speaker-enclosure--port-tuning)). It calculates in the browser with the rules of
  `garage_audio/enclosure_advisor.py`; tests compare the two.
- The panel is read-only: it plays, saves and applies nothing. It names the subsonic high-pass a ported cabinet needs, but does not
  set it. What the audit cannot read fails.
- Tested with synthetic data only (PR #118).

### Added: profile diff, preset comparison and safe migration advisor

- `garage_audio/profile_diff_advisor.py` shows what differs between two audio profiles, blocks a new one that protects the speakers
  less, such as with a lowered tweeter high-pass or an EQ boost, and gives an ordered checklist that starts with a snapshot and ends
  with keeping it ([profile diff advisor](docs/profile-diff-advisor.md)). A blocked change gets no steps.
- Python only, with no command and no MCP tool. Read-only, and tested with synthetic data only (PR #117).

### Changed: complete documentation index and more use cases

- The [documentation index](docs/README.md) lists every page, and the guides give the current number of ops MCP tools.
- The [use-case cookbook](docs/guides/use-cases.md) has new recipes for the power circuit, hum and hearing safety (11) and for garage
  climate and workbench coverage (12). Recipe 9, the ported subwoofer, shows the output after the safety review of PR #102.
- This changelog has the entries for PRs #103 to #114. Documentation only (PR #115).

### Added: blind listening test, garage climate and shop noise tools in the ops MCP server

- Nine read-only tools give agents the listening test, environment and noise floor advisors: `abx_test_plan`, `abx_test_score`,
  `abx_test_audit`, `environment_drift_analyze`, `environment_endurance_assess`, `environment_plan_audit`, `noise_floor_assess`,
  `noise_exposure_plan` and `noise_plan_audit` ([MCP guide](docs/guides/mcp.md#blind-listening-tests-garage-climate-and-shop-noise)).
  The server now has 163 tools instead of 154.
- They compute from their arguments only, store nothing, play nothing and measure nothing. Tested with synthetic data only (PR #116).

### Fixed: safety of the DSP linter, limiter advisor and measurement QA

Seven findings of a safety review of the DSP linter, the limiter advisor and the measurement QA. Plans that passed before can now
fail or get a warning (PR #114).

- **DSP linter:** the response below the tweeter high-pass is checked, so a later boost that undoes the high-pass fails. In bi-amp
  guess mode, an output with only a high low-pass is no longer taken for a woofer. Very large repeated configurations are refused
  quickly.
- **Limiter:** the ceiling stays at least about 3 dB below the thermal limit, whatever safety margin the plan states, because a
  signal driven far above a clamping limiter becomes a square wave. A ceiling inside the stated margin now fails. The dashboard
  panel follows the same rules.
- **Measurement QA:** the spread of repeated sweeps is checked for any number of sweeps, non-finite rows at the top of a calibration
  file are not taken for headers, unknown keys give a warning, and a session needs signal-to-noise evidence before it is ready for
  PEQ. The dashboard panel follows the same rules.
- Tested with synthetic data only.

### Added: phase, polarity and group-delay advisor

- `garage_audio/phase_advisor.py` checks whether two channels that play the same sound add up or cancel, how much a crossover or
  filter chain delays some frequencies more than others, and audits a finished plan ([phase advisor](docs/phase-advisor.md)).
- Python only, with no command. Read-only: every result is marked `applied: false`. Tested with synthetic data only (PR #113).

### Added: stereo imaging and early-reflection advisor

- `garage_audio/imaging_advisor.py` finds the early reflections that colour the sound at the seat and where to treat them, compares
  the two channels at the seat, and checks whether a stereo report can be trusted ([imaging advisor](docs/imaging-advisor.md)).
- Python only, with no command. Read-only. Tested with synthetic data only (PR #111).

### Added: hardware wiring guide and end-to-end DSP workflow guide

- [Hardware wiring and pre-power-on safety](docs/guides/hardware-wiring-and-safety.md) goes from the parts to a first quiet test
  tone for 2.0, 2.1 and bi-amp systems: topologies, cables, grounding, tweeter protection and a checklist.
- [DSP workflow from placement to backup](docs/guides/dsp-workflow-end-to-end.md) follows one tuning job through every check, with
  commands and their output on synthetic values.
- Documentation only (PR #112).

### Added: garage environment and climate advisor

- `garage_audio/environment_advisor.py` works out what temperature and humidity do to the sound, whether equipment may be switched
  on, and what changes between two seasons ([environment advisor](docs/environment-advisor.md)).
- A surface at or below the dew point gives `power_on_allowed: false`. Trims for cold surrounds and hot amplifiers are cuts only.
- Python only, with no command and no MCP tool. Read-only, and tested with synthetic data only (PR #107).

### Added: speaker coverage and directivity advisor

- `garage-audio coverage evaluate`, `map` and `audit` estimate how much treble is lost off the axis, how clear the sound is in each
  work zone and where two speakers disturb each other ([coverage advisor](docs/coverage-advisor.md)). Agents have the harness
  operations `coverage.evaluate`, `coverage.coverage_map` and `coverage.audit_plan`.
- It suggests to turn, tilt, move or delay a speaker, never to boost. A filter above 0 dB fails the audit.
- Read-only: every report is marked `applied: false`. Tested with synthetic data only (PR #109).

### Added: shop noise floor, masking and hearing-safety advisor

- `garage_audio/noise_floor_advisor.py` rates the background noise (NC, dBA and dBC), says what of the music it masks, and adds up the
  noise dose of a session or a day by the NIOSH limit of 85 dBA for 8 hours, with the derating of hearing protection
  ([noise floor advisor](docs/noise-floor-advisor.md)).
- Noise of 80 dBA or more fails, with the advice to pause the music. The ceiling can be lowered but not raised.
- Python only, with no command and no MCP tool. Read-only, and tested with synthetic data only (PR #110).

### Added: mains circuit budget and ground-loop safety tools in the ops MCP server

- `power_circuit_budget`, `ground_loop_diagnose` and `power_plan_audit` check the load on one branch circuit, give a switching order,
  and rank the causes of hum with safe remedies ([power and grounding advisor](docs/power-grounding-advisor.md)). The server now has
  154 tools instead of 151.
- A proposed fix that is recognized as lifting the safety earth or bypassing a GFCI always fails. The check looks for English phrases
  and can miss others.
- All three are read-only and return `applied: false`. There is no command for them. Tested with synthetic data only (PR #105).

### Changed: planner guides follow the safety review

- The enclosure, amplifier matching and treatment guides describe the stricter rules of PR #102, with example output from the
  current code. The README and the [architecture page](docs/guides/architecture-and-safety.md) have the rules and the DSP linter.
- The tests compare the examples in those guides with the code directly again. No change to the planners (PR #104).

### Added: speaker and seat placement optimizer in the dashboard

- **Speaker & listening seat placement optimizer** (`#placement`) on **Measure** scores a layout of two speakers and the seat on a
  floor plan, searches for better ones, and audits a plan ([dashboard](docs/dashboard.md#speaker--seat-placement-optimizer)).
  It calculates in the browser with the rules of `garage_audio/placement_advisor.py`; tests compare the two.
- The panel is read-only: it plays, saves and applies nothing. What the audit cannot read is a violation.
- Tested with synthetic data only (PR #106).

### Added: blind listening test advisor

- `garage_audio/listening_test_advisor.py` matches the levels of 2 to 6 configurations by cuts only, plans an ABX, preference or
  ABC/HR blind test with a worksheet and a separate answer key, and says whether the answers beat chance
  ([listening test advisor](docs/listening-test-advisor.md)). A positive trim fails the audit.
- Python only, with no command. It plays and switches nothing. Tested with synthetic data only (PR #103).

### Fixed: heat source warnings in the dashboard treatment panel

- The `#treatment` panel now warns like `garage_audio/treatment_planner.py` if `near_heat_source` is not stated: in the audit for every
  material, and in a plan for material without a known fire rating (PR #108).

### Fixed: safety and physics of the enclosure, amplifier matching and treatment planners

Seven findings of a safety review. Plans that passed before can now get a warning or fail (PR #102).

- **Enclosure, port length:** if `port_length_mm` is stated, the response, subsonic filter, excursion and port velocity are judged at
  the tuning which that length gives, not at a different `fb_hz` ([enclosure advisor](docs/enclosure-advisor.md)).
- **Enclosure, driver:** a `qes` or `qms` that is worked out from the other Q values has the same limits as a stated one. A motor with
  almost no force is refused instead of looking safe.
- **Enclosure, excursion:** a cone that moves beyond `xmax_mm` fails at any frequency. Below the tuning or f3 it was only a warning.
- **Enclosure, peaks:** the search for the largest excursion goes below 10 Hz and above 500 Hz where needed, and is finer around
  resonances.
- **Amplifier matching, heat:** below the lowest rated impedance, the check for too much power counts the full voltage of the
  amplifier. The level and the headroom still count only its current ([amplifier matching](docs/amp-matching.md)).
- **Amplifier matching, impedance:** a `min_impedance_ohm` above the nominal impedance is refused, and the load check never counts
  more than the nominal impedance. The dashboard panel follows both amplifier rules.
- **Treatment, heat:** the audit warns if `near_heat_source` is not stated, and so does a plan for material without a known fire rating
  ([treatment planner](docs/treatment-planner.md)). The dashboard panel gives the same warnings since PR #108.
- The guides, the README and the architecture page describe these rules. Tested with synthetic data only.

### Added: room treatment planner in the dashboard

- **Room treatment planner** (`#treatment`) on **Measure** estimates what a porous panel absorbs, sizes a bass trap, compares
  the RT60 of a room before and after a treatment, and audits a plan
  ([dashboard](docs/dashboard.md#room-treatment-planner)). It calculates in the browser with the rules of
  `garage_audio/treatment_planner.py`; tests compare the two.
- The panel is read-only: it plays, saves and applies nothing. What the audit cannot read is a violation.
- Tested with synthetic data only (PR #101).

### Added: CamillaDSP config safety linter, chain response analyzer and config diff

- `garage-audio lint-dsp check`, `response` and `diff` check a CamillaDSP configuration for boosts, unstable filters and a
  missing limiter or high-pass, show the response of every output, and say what changes between two configurations
  ([DSP linter](docs/dsp-linter.md)). Agents have the harness operations `dsp_lint.check`, `dsp_lint.chain_response` and
  `dsp_lint.diff`.
- A chain that gets above 0 dB at any frequency fails, and so does everything that cannot be evaluated.
- Read-only: every report is marked `applied: false`. Tested with synthetic data only (PR #99).

### Added: room treatment and acoustic panel tools in the ops MCP server

- `treatment_porous`, `treatment_plan` and `treatment_audit` give agents the read-only treatment planner
  ([treatment planner](docs/treatment-planner.md)). The server now has 151 tools instead of 148.
- They compute from their arguments only, store nothing and always return `applied: false`. Tested with synthetic data only
  (PR #97).

### Added: amplifier matching and cable loss in the dashboard

- **Amplifier matching & cable loss** (`#amp-match`) on **Measure** checks whether one amplifier channel suits its speakers in any
  wiring, works out what the speaker cable loses and which gauge would do, and audits an edited plan
  ([dashboard](docs/dashboard.md#amplifier-matching-and-cable-loss)). It calculates in the browser with the rules of
  `garage_audio/amp_matching.py`; tests compare the two.
- The panel is read-only: it plays, saves and applies nothing. What the audit cannot read is a violation.
- Tested with synthetic data only (PR #96).

### Added: speaker enclosure, port tuning and excursion planner in the ops MCP server

- `enclosure_design`, `enclosure_compare` and `enclosure_audit` work out sealed and ported cabinets from the data sheet of the
  driver ([enclosure advisor](docs/enclosure-advisor.md)). The server now has 148 tools instead of 145.
- A ported cabinet without a subsonic high-pass always fails the audit. So do port air above 25 m/s, power above the thermal
  rating, and too much excursion in the usable range.
- All three are read-only and return `applied: false`. There is no command for them. Tested with synthetic data only (PR #95).

### Changed: architecture and speaker safety guide, and refreshed agent evaluation

- [Architecture and speaker safety](docs/guides/architecture-and-safety.md) shows the stack on one page, how a request becomes sound,
  and every speaker-safety limit with where it is enforced.
- [Evaluating an agent](docs/guides/agent-evaluation.md) says that the missing `untrusted_text` note on `dsp_snapshot_list` is fixed.
  The README has the current tool count and links to the newer guides.
- Documentation only (PR #94).

### Added: acoustic panel, bass trap and room treatment planner

- `garage-audio treatment porous`, `trap`, `plan` and `audit` estimate the absorption of a porous panel, size a membrane or
  Helmholtz bass trap, compare the Sabine and Eyring RT60 of a room before and after, and check a plan
  ([treatment planner](docs/treatment-planner.md)). Agents have the harness operations `treatment.porous`, `treatment.plan` and
  `treatment.audit`.
- A plan that states that something blocks an exit, a vent or electrical equipment always fails, and so does material near a heat
  source without a known fire rating.
- Read-only: every report is marked `applied: false`. Tested with synthetic data only (PR #92).

### Changed: stricter limiter, placement and measurement audits

- **Limiter audit:** a plan that states a safety margin of 3.01 dB or more fails if a clamped square wave could still exceed the
  rated power of the driver. With a smaller margin, such as the default of 2 dB, it gets a warning instead. High-pass and low-pass
  filters in the preview may not have a Q above 0.7072, so they cannot boost at the corner. Designed ceilings are unchanged.
- **Placement:** sources that are 0.3 m apart or less are refused. The audit also refuses unknown fields, `subwoofer` together with
  `subwoofers`, and positive values under names that end in `db` or `dbfs`.
- **Measurement QA:** calibration rows with a decimal comma are malformed, an incomplete or contradictory calibration report is not
  ready for PEQ, and the broadband peak of repeated sweeps is always compared.
- The dashboard panels for the limiter and the microphone check follow the same rules. The measurement QA and placement tools of
  the ops MCP server are on the list of tools whose results the on-platform agent would get marked as untrusted text.
- Tested with synthetic data only (PR #91).

### Changed: agent integration guide and a complete documentation index

- [Connect an AI agent to Garage Audio](docs/guides/agent-integration.md) has client entries for Claude Desktop, Cursor and
  custom MCP or JSON-RPC clients, explains how tools, operations and the fixed limits fit together, and follows four requests from
  the prompt to the report.
- The [documentation index](docs/README.md) links every document under `docs/`, including the recipes. The loudness, zone sync and
  gain staging pages describe the stricter audits of PR #81.
- Documentation only (PR #93).

### Added: speaker protection and limiter calibration in the dashboard

- **Speaker protection & limiter calibration** on **Measure** works out a limiter ceiling and the high-pass filters for a driver,
  shows heat and excursion risk at one level, and audits an edited plan
  ([dashboard](docs/dashboard.md#speaker-protection-and-limiter-calibration)). It calculates in the browser with the rules of
  `garage-audio limiter`; tests compare the two.
- The panel is read-only: it plays, saves and applies nothing. What the audit cannot read is a violation.
- Tested with synthetic data only (PR #90).

### Added: amplifier matching and cable loss tools in the ops MCP server

- `amp_match_evaluate`, `amp_match_cable_loss` and `amp_match_audit` give agents the read-only amplifier matching advisor
  ([ops MCP](docs/guides/mcp.md#amplifier-matching-and-cable-loss)). The server now has 145 tools.
- They compute from their arguments only, store nothing and always return `applied: false`. An overload is a normal result with
  `safe: false`. Tested with synthetic data only (PR #89).

### Changed: troubleshooting for the planners, and two more use cases

- [Troubleshooting](docs/guides/troubleshooting.md#planning-and-tuning-symptoms-offline-tools) has a playbook by symptom for the
  offline planners: DAC channels, limiter and excursion, rejected sweeps, several subs, echo between zones, loudness and quiet hours.
- The [use-case cookbook](docs/guides/use-cases.md) has two new recipes: protecting vintage or DIY speakers, and checking a budget
  USB microphone before auto-PEQ.
- This changelog has entries for PRs #77 to #87. Documentation only (PR #88).

### Added: limiter advisor tools in the ops MCP server

- `limiter_design`, `limiter_simulate` and `limiter_audit` give agents the read-only speaker protection and limiter
  calibration advisor ([ops MCP](docs/guides/mcp.md#speaker-protection-and-limiter-calibration)). They compute from their
  arguments only, store nothing, and check again that no result is marked as applied and that every designed plan passes the
  audit. Tested with synthetic data only (PR #87).

### Added: amplifier matching and cable loss advisor for agents

- Three read-only agent harness operations in `garage_audio/amp_matching.py` check whether one amplifier channel suits its
  speakers and speaker cable: the load against the amplifier's minimum impedance, too much or too little power, the level, and
  the loss in the cable ([amplifier matching](docs/amp-matching.md)).
- A load whose minimum impedance is below the amplifier's minimum always fails. They calculate from data sheet values, apply
  nothing and always return `applied: false`. Tested with synthetic data only (PR #86).

### Fixed: stricter loudness, zone sync and gain staging audits

- After a safety review, the audits of the loudness planner, the zone sync planner and the gain staging planner refuse more
  unsafe or malformed plans: shelf overshoot and shelf Q, a budget without inputs, linear gain scales, stray DSP or player
  settings, a tweeter high-pass outside 800 to 20000 Hz, DAC levels in dBu, unknown channel roles without a topology, and mono
  sums above full scale.
- Audit messages no longer repeat unsafe caller keys, and the number of findings is capped. The dashboard copy of the zone sync
  and gain staging audits follows the same rules (PR #81).

### Added: speaker and listening seat placement advisor

- `garage_audio/placement_advisor.py` judges the stereo triangle, boundary and stacked nulls and room modes at the seat, scores
  a placement from 0 to 100, searches for better symmetric placements, and audits a plan
  ([placement advisor](docs/placement-advisor.md)).
- Three read-only Ops MCP tools, `placement_evaluate`, `placement_optimize` and `placement_audit`, expose it. A null is never
  boosted; it is fixed by moving a speaker, a subwoofer or the seat. They always return `applied: false`. Tested with synthetic
  data only (PR #84).

### Changed: hardware blueprints, an adoption guide and a longer CONTRIBUTING

- [Hardware blueprints](docs/guides/hardware-setups.md) describe four example systems, from a stereo pair to a garage and a
  patio in step, with parts, signal flow, safety notes and offline checks. The numbers are synthetic examples, not measured
  results.
- [Adopt or integrate Garage Audio](docs/guides/open-source-adoption.md) covers a sandbox without hardware, connecting an MCP
  client, and the safety guarantees.
- [CONTRIBUTING](CONTRIBUTING.md) says where things live, which checks to run before a push, and what a new advisor, tool,
  operation or dashboard panel has to touch.
- Documentation only (PR #85).

### Added: speaker protection and limiter advisor

- `garage-audio limiter design` works out a limiter ceiling and the high-pass filters for a driver, `simulate` shows heat, peaks
  and excursion risk at one level, and `audit` checks a plan against fixed limits. There are six driver presets
  ([limiter advisor](docs/limiter-advisor.md)).
- The ceiling is at most 0 dBFS, a ported box always needs a subsonic high-pass, and a tweeter one of at least 800 Hz. No gain is
  above 0 dB.
- It is read-only and applies nothing. A plan is a calculation from data sheets: excursion is not calculated. Tested with
  synthetic data only (PR #83).

### Added: microphone and sweep checks in the dashboard

- **Mic calibration & sweep QA** on **Measure** checks a calibration file, one sweep, and how well 2 to 16 sweeps agree
  ([dashboard](docs/dashboard.md#microphone-calibration-check-sweep-quality-and-session-repeatability)). It calculates in the
  browser with the rules of `garage-audio mic-check`; tests compare the two.
- A sweep played above -12 dBFS always fails. The panel plays, records, saves and applies nothing.
- Tested with synthetic data only (PR #82).

### Added: gain staging and microphone check operations for agents

- Six read-only operations: `gain_staging.analyze`, `gain_staging.matrix`, `gain_staging.audit`, `mic_check.calibration`,
  `mic_check.sweep` and `mic_check.session` ([contract](API_CONTRACT.md#gain-staging-operations)). MCP clients reach them through
  `garage_operation`.
- They only calculate, read no files and always return `applied: false`. Calibration data is passed as text or points. Tested with
  synthetic data only (PR #80).

### Changed: guides cover the newer planners, with a use-case cookbook

- The [use-case cookbook](docs/guides/use-cases.md) is new, with six worked recipes at first. The README, the command reference
  and the agent guides now cover zone sync, gain staging and measurement QA.
- Documentation only (PR #79).

### Added: measurement quality tools in the ops MCP server

- `mic_calibration_audit`, `sweep_quality_audit` and `measurement_session_audit` check a microphone calibration, a sweep and the
  agreement of 2 to 16 sweeps ([measurement quality](docs/guides/mcp.md#measurement-quality)).
- They are read-only, take their data inline and open no file. A failed check is a result with `safe: false`, not an error. Tested
  with synthetic data only (PR #78).

### Added: zone sync, gain staging and DAC channels in the dashboard

- **Zone sync & gain staging** on **Measure** plans the alignment of 2 to 16 zones, matches a DAC to its amplifier, lays out 2 to
  18 DAC channels, and audits edited plans
  ([dashboard](docs/dashboard.md#multi-zone-sync-alignment-hardware-gain-staging-and-dac-channel-matrix)).
- It calculates in the browser with the rules of the Python planners; tests compare the two. Nothing is measured, saved or
  applied. The mixer preview has no tweeter high-pass: set it yourself before you play anything.
- Tested with synthetic data only (PR #77).

### Fixed: sound stopped as soon as playback had started

- The audio worker started its capture and CamillaDSP processes from the thread that answered the
  Play request. They are set to die with their parent, and Linux applies that to the parent
  *thread*, so they were killed when the request was answered: Spotify showed playing, without
  sound, and `audio.status` said `owned_child_exited`. Worker-run measurements had the same fault.
- One thread that lives as long as the worker now starts them. They still die at once if the
  worker process dies.
- **The boot input manifest changed** (`config/audio-boot-inputs.json`). If you pin its digest,
  update the pin when you deploy this release.
- Tested with synthetic child processes; not run on real hardware.

### Fixed: exported room-correction filters can be imported again

- `python3 -m garage_audio.measurement_diagnostics --format rew` could write numbers with more digits
  than the stricter REW filter import accepts. It now rounds to six decimals. Proposed filters have
  three, so they still come back exactly.
- The export stops with an error if the import could not read every filter back: more than 10
  filters, or a gain that is 0 dB after rounding. A 0 dB filter does nothing and the import skips it,
  so the export refuses it, even if it was exactly 0, instead of letting the filter count change unnoticed.
- The rules of the REW import are unchanged.

### Changed: measurement-job and architecture docs match the code; links are tested

- [Measurement jobs](docs/measurement-jobs.md) no longer says that hardware jobs are always
  rejected. It describes the attended hardware adapter and its refusal codes, and points agents to
  the direct measurement tools. Neither path has been verified acoustically.
- [Architecture](docs/design/architecture.md) now covers USB-port binding for a DAC without a
  serial, cut-only shelves, the `waiting_for_device` state, and who plays a sweep in worker mode.
- A new test, `tests/docs_links.py`, fails on a broken relative link or heading anchor in any
  Markdown file.

### Added: specific stop reasons and a stricter worker guard

- `reason` in `audio.status` now says why playback stopped. `playback_cap_reached`,
  `pause_expired` and `observation_watchdog` replace `watchdog_or_deadline`. `device_missing`,
  `device_changed`, `device_permission`, `dsp_unreachable`, `output_clipped` and
  `dsp_volume_violation` replace most uses of `device_identity_or_dsp_guard_lost`, which stays as
  the fallback. **If you match on the old codes, update your scripts.** The dashboard explains each
  one, and [troubleshooting](docs/guides/troubleshooting.md#playback-fault-codes) lists them. The
  limits themselves are unchanged.
- `audio.status` has a new `signal` field while playing or measuring: peak and RMS in dBFS for each
  routed output, and samples clipped since Play. It is `null` without a reading from the last
  2 seconds. The dashboard shows the peak level. A failed level reading never affects playback.
- An unexpected error in the thread that enforces the play cap and the watchdog now stops the audio
  and ends the worker (`guardian_fault`). `audio.status` reports `guardian_alive`.
- A refused audio request now says when it was `interrupted` (for example by Stop), when the audio
  device is missing (`device_unavailable`) or different (`device_changed`), and when a measurement
  could not start (`measurement_start_failed`, `measurement_unavailable`). A malformed worker reply
  is reported as `audio_unavailable`.
- An audio process that does not exit when killed is reported as `child_unreaped` and stays in
  `owned_children`. Play and measurements are refused until it exits.
- Changing the device policy under a running worker stops playback and refuses Play and
  measurements (`device_policy_changed`) until the service restarts. The device bootstrap refuses to
  change the outputs, layout, format or device while the service is, or may be, active. See
  [changing the speaker layout](docs/hardware-profiles.md#changing-the-speaker-layout).
- **The boot input manifest changed** (`config/audio-boot-inputs.json`). If you pin its digest,
  update the pin when you deploy this release.
- Tested with fakes, and the level reading also with CamillaDSP writing to a file; not run on real
  hardware.

### Changed: snapshot names without invisible or control characters

- Saving a DSP snapshot now refuses a name or note that contains a control character (such as a tab
  or an escape code), an invisible format character (such as a zero-width space, a soft hyphen or
  a text-direction override) or a Unicode line or paragraph separator. The error gives the code
  point. The two joiners that emoji and some scripts need are allowed, but flag emoji built from tag
  characters (such as the flags of England, Scotland and Wales) are refused.
- Notes may still contain newlines (LF). A note with Windows line endings (CR LF) is refused; use LF.
- A name must have at least one visible character.
- A name counts as taken if it matches an existing one after Unicode compatibility normalisation
  (NFKC), without regard to case, and with each run of spaces treated as one. "Movie night" and
  "movie  NIGHT" are the same name. Joiners and invisible fillers are ignored in this comparison,
  but the saved name keeps them.
- A newline or tab at the start or end of a name is now refused; before, it was stripped. Ordinary
  spaces there are still stripped.
- Existing snapshots are unaffected, whatever their names: they are still listed, restored and
  deleted as before.

### Added: cut-only shelves and joint PEQ refinement

- A correction filter may have a `type`: `Peaking` (the default), `Lowshelf` or `Highshelf`. Each speaker
  takes at most one of each shelf, inside the six-filter limit; a sub takes only a low shelf. Shelf
  gain is -12 to 0 dB and Q at most 0.7071, so a shelf never raises the level. See
  [audio configuration](docs/audio-configuration.md#runtime-correction-contract).
- **The compiler is now `layout-cut-peq-v4`. Rebuild the dashboard and worker images together.**
  Configurations without `type` compile to the same graph as before.
- New listening preset **Soft Treble** (`builtin:soft-treble`): a -3 dB high shelf at 4 kHz. The preset
  list names shelf filters. `dsp_eq_set` and `dsp_filters_apply` take shelves too; see "shelves for
  agents" below.
- `calibration.propose` now tunes the frequency, Q and gain of its cuts together after the first fit.
  A step is kept only if the overall fit improves and no measured position gets worse. The number of
  filters and the cut-only limits are unchanged. See
  [how the dashboard fits the cuts](docs/guides/measure-improve-verify.md#how-the-dashboard-fits-the-cuts).
- Tested with synthetic data only; not run on real hardware.

### Added: static carrier address, stable DHCP name and recovery notifications

- The audio stack now asks your router for an address under the fixed name `garage-audio`. The
  optional boot key `carrier_network` changes that name, or sets a static address without DHCP. See
  [carrier address](docs/operations/porting.md#carrier-address-carrier_network).
- A DHCP server that offers no router no longer stops the start. The stack then works on its own
  subnet only, without internet access.
- Stopping the stack on a busy host retries slow container stops, within a time limit, before it
  reports a failure.
- The optional boot key `notify_hook` runs one program of yours when the recovery state changes, with
  two fixed words: the state and the failure kind. The program must belong to root and is pinned by
  sha256. It never delays or changes recovery. See
  [notification hook](docs/audio-recovery.md#notification-hook-optional).
- Both keys are optional; existing boot configurations stay valid.
- **The boot input manifest changed** (`config/audio-boot-inputs.json`) and now also pins
  `garage_audio/audio_config.py` (50 files). If you pin its digest, update the pin when you deploy
  this release.
- Tested with fakes only; not verified on real hardware or with a real router.

### Added: four-output device policies (2.2 and bi-amp)

- A version 2 device policy may list four outputs. It must then declare
  `"layout": "2.2"` or `"layout": "bi-amp"` (`--layout` in the device bootstrap), because the
  output list alone does not say which sockets drive tweeters. Version 1 policies and
  two- and three-output policies are unchanged, and so are the graphs they produce.
- A configuration with a layout other than the declared one is refused
  (`layout_differs_from_policy`), and a saved one is set aside at start.
- With a `bi-amp` policy, Play is refused (`speaker_layout_unconfigured`) until a configuration
  with an explicit tweeter high-pass is applied. The finished graph is checked again: without a
  high-pass at 800 Hz or above first on both tweeter outputs it is refused.
- `audio.config.get` and `dsp_status` report `policy_layout` and `configuration_required`.
- **The boot input manifest changed** (`config/audio-boot-inputs.json`). If you pin its digest,
  update the pin when you deploy this release.
- Tested with fakes only; not run on real hardware.

### Fixed: measurement job admission and an unreadable job record

- If the microphone or audio device is missing, or a check fails or times out, while a hardware
  measurement job is prepared, the request is refused with `hardware_prerequisites_required` and leaves
  nothing behind. An approved job that fails the same check expires. Before, some of these failures
  came out as an internal error.
- A job record with damaged content no longer stops the service from starting or hides the other jobs.
  Reading, approving, running or cancelling the damaged job answers `storage_invalid`, and the job list
  leaves it out. Nothing is deleted or changed: inspect or archive the job directory yourself. Until
  then it still counts toward the limit of 24 jobs.
- Human approval of hardware measurement jobs is unchanged.
- This is tested with fakes only, never on a real microphone or device.

### Added: measured room correction on every speaker layout

- `room_correction_apply`, `calibration_apply` and `listening_profile_activate` now work on role-based
  2.0, 2.2 and bi-amp configurations, not only on 2.1. A channel's cuts go to every speaker it
  drives. The crossover, tweeter high-pass, alignment and limiter are not changed.
- Cuts for a channel without a speaker are refused (`channel_not_routed`), not dropped.
- Listening profiles take an optional `channels` list, so a system without a sub can complete a
  profile with left and right only. The default is still all three.
- After `dsp_revert`, the calibration transaction reads `rolled_back` and the correction can be applied
  again. Before, it stayed active and blocked the next one. If another configuration was applied, it
  reads `superseded`.
- A room correction no longer gets stuck when the device worker refuses it, an answer is lost or the worker
  is reset to its default configuration. The calibration transaction returns to `prepared`, `rolled_back` or
  `superseded`, and a new correction can be applied. A rollback with nothing to undo says so
  (`correction_not_applied`), and one is no longer reported as done after `dsp_revert` brought the
  correction back. Tested with fakes only; not run on real hardware.
- The attended microphone job refuses a channel that drives two speakers, with a clear message.
- Tested with fakes only; not run on real hardware.

### Fixed: `diagnose` no longer reports faults as healthy

- `diagnose` returns two new lists: `faults` (evidence of a problem) and `unverified` (what could not be
  checked). `healthy` is true only when the owner is `ready` and both lists are empty.
- Unit, heartbeat, container and Music Assistant problems now count as faults, each with a next step.
- In worker mode the readiness of the device worker is judged. File mode is reported as silent, not as a fault.
- Without a worker the CamillaDSP state is judged: `Inactive` is a fault, `Stalled` is unverified, and `Paused`
  is normal when nothing plays.
- One failing probe no longer stops `get_status` or `diagnose`; it is reported in its own place.

### Added: bi-amp and 2.2 bring-up tools and per-driver speaker identification

- `audio_layout_apply` makes the speaker layout of the owner's device policy active. Layout and outputs
  cannot be given. `bi-amp` needs an explicit tweeter high-pass; there is no default.
- `audio_biamp_crossover_set` changes the crossover of an active bi-amp layout. Neither tool goes below the
  tweeter floor of the tuning policy (800 Hz if not set).
- `speaker_identify` plays three short tones on one driver, at -20 dBFS or lower. The device worker picks the
  frequency: no bi-amp driver gets a tone below 800 Hz or the tweeter floor.
- See [first-time layout setup](docs/agent-tools.md#first-time-layout-setup). Tested with fakes only; not run
  on real hardware.

### Added: shelves for agents, conversation delete and budget settings in Docker

- `dsp_eq_set` and `dsp_filters_apply` now also take cut-only shelves: a filter may have the `type`
  `Lowshelf` or `Highshelf`, and is `Peaking` without one. Each speaker takes at most one of each shelf,
  and a sub only a low shelf. See [shelves](docs/agent-tools.md#shelves).
- New operation `agent.session.delete` removes one conversation for good. It needs an operator session
  and is refused while a run is active in that conversation.
- `agent_ask` no longer leaves an empty conversation behind when it is refused, for example with
  `agent_budget_exhausted` or `agent_busy`.
- `compose.dashboard.yaml` now passes `GARAGE_AGENT_RUNS_PER_HOUR`, `GARAGE_AGENT_RUNS_PER_DAY` and
  `GARAGE_AGENT_TOKENS_PER_DAY` to the container, so you can set these limits in `.env`. An empty value
  gives the default. **If a Compose override file sets them, it still wins.** See
  [Budget](docs/agent-sdk.md#budget).
- Tested with synthetic data only; not run on real hardware or with a real model.

### Added: tuning, multi-room and activity tools for agents

- `audio_speaker_align_set` sets the delay (0 to 20 ms) and cut-only trim (-24 to 0 dB) of single
  speakers. Polarity, outputs, layout and a bi-amp tweeter high-pass are never changed.
- `dsp_snapshot_save`, `dsp_snapshot_list`, `dsp_snapshot_restore` and `dsp_snapshot_delete` keep up to 32
  named DSP configurations. A restore passes the same checks as any other change.
- `playback_players_list` and `playback_group_set` join other Music Assistant players to the garage
  player, which always leads the group. Grouping does not start playback, and is refused
  (`garage_player_grouped`) while the garage player follows another one.
- `playback_sleep_timer_set` and `playback_sleep_timer_get` stop playback after up to 240 minutes. The timer
  never extends the 4-hour play cap, and a dashboard restart drops it. A failed stop is tried again
  three times within a minute.
- `activity_list` shows what the tools changed, from the audit log: tools, numbers and flags, no
  text or lists. The log now also has numbers inside objects, such as `speakers.left.delay_ms`.
- See [agent tools](docs/agent-tools.md). Tested with fakes only; not run on real hardware or
  against a real Music Assistant server.

### Added: hardware compatibility, speaker recipes and sound troubleshooting

- [Hardware compatibility](docs/hardware-compatibility.md): a table of all built-in DAC profiles with their
  status, USB ids, formats and possible layouts, and advice on what to buy. The table is generated from the
  profiles by `scripts/gen-hardware-compat.py`; a test fails when it is out of date.
- [Recipes](docs/recipes/README.md): one page each for stereo, 2.1, 2.2 and bi-amp, from parts and wiring to
  a safe first power-on and the way back. A test compiles every example configuration and checks that the
  limiter comes last, that nothing adds gain, and that bi-amp tweeters have their high-pass.
- [Sound troubleshooting](docs/guides/sound-troubleshooting.md): starts from what you hear, such as a silent
  subwoofer, hum or thin bass. Every step says whether it is read-only or makes sound.
- Documentation, one script and tests only; nothing changes in how the system behaves. Only stereo playback on
  the reference installation has been used on real hardware.

### Added: listening presets, A/B compare and measurement reports

- Four built-in, cut-only listening presets: Reference / Flat, Warm Garage, Late Night (Reduced
  Bass) and Vocal Clarity. They replace the correction EQ only; layout, levels, delays, crossover
  and headroom stay. Use the **Sound** card on the Listen page, or `audio_preset_list` and
  `audio_preset_apply`, which also cover saved profiles.
- The Sound card reads the active sound again after a failed read. Before, one failure left every preset
  disabled until the configuration changed or the page was reloaded. On the Listen page an older status answer
  can no longer replace the result of Stop, and a state that has had no answer for 10 seconds is shown as
  not answering. Tested with fakes only.
- One-click A/B compare: **Switch** on the same card, or `audio_ab_compare`, goes back to the previous
  sound, and again to return. Levels are not loudness-matched. The dashboard asks before a preset
  replaces your own correction.
- As with every DSP change, applying a preset or switching stops playback until the next Play.
- The measurement job form keeps the chosen position, channel and adapter when the page is redrawn. Before, any
  other dashboard action reset it to the first position and channel, and the job was requested for those.
  Tested with fakes only.
- A measurement report viewer on the Measure page: frequency response with the target curve, decay
  times and distortion, from a `measure_get` or `room_compare_to_target` result or a
  `measurement.json` file. The file stays in the browser.
- Tested with fakes and synthetic data only; not run on real hardware.

### Added: target curves and room-measurement diagnostics

- `calibration.propose` takes an optional `target_curve`: a frequency band and a tilt, instead of
  always aiming at flat. The filters still only cut, by at most 6 dB, with at most four per channel.
  Without the argument the proposals are the same as before.
- `python3 -m garage_audio.measurement_diagnostics FILE` describes a saved measurement: which peaks
  are stable enough to cut, which dips are nulls that must not be equalised, where the positions
  disagree, and where the low end rolls off. It also exports the curves as CSV and the proposed
  filters as REW text. It reads one file and writes nothing.
- See [targets and diagnostics](docs/measurement-workflow.md#targets-and-diagnostics). Tested with
  synthetic data only; not acoustic proof.

### Added: decay and distortion metrics

- Built-in sweeps store decay times (EDT, T20, T30 per octave band) and second and third harmonic
  distortion. `measure_get` returns them, and warns (`high_distortion`) when the median of the two
  harmonics combined is above 5 % for fundamentals from 100 to 1000 Hz, if enough of that band could
  be measured.
- `room_compare_to_target` returns the target and measured curves with their smoothing and grid.
  See [measurement](docs/ops-mcp-measurement.md#decay-times-decay).

### Changed: REW filter import accepts real export files

- The import of REW filter text (a text file of `Filter N: ...` lines) now accepts a full export with
  unused slots. It skips filters that are switched off, empty slots (`ON None`) and filters with a gain
  of exactly 0 dB. Header and comment lines are ignored. A frequency such as `1,250` is read as 1250 Hz
  when the same line shows a decimal point in the gain or Q.
- A line that starts with `Filter` but not with `Filter N:` refuses the whole file if it contains a digit
  or the word `ON` or `OFF`, for example `Filter 5 ON PK ...` without the colon. This way no filter is
  dropped silently. A header such as `Filter Settings file` is ignored.
- A file whose slots are all 0 dB, switched off or empty is refused with "no enabled filters".
- Numbers may have at most six digits before and six after the decimal point and must use the plain
  digits 0 to 9. Only spaces or tabs may separate the parts of a filter line. A few unusual forms that
  were accepted before are therefore refused now.
- A byte order mark at the start of the file no longer hides a filter on the first line.
- The whole file is refused if an enabled filter is a boost, is not a peaking (PK) filter, cuts by more
  than 20 dB, or has a frequency outside 20 to 20000 Hz or a Q outside 0.1 to 20. It is also refused for
  an unclear comma, an unknown layout, more than ten filters to import, no filters to import, or a size
  above 262144 bytes. If one line is the cause, the reason names the filter and the line.
- Shelves are not imported on this path: an enabled shelf refuses the file.
- `python3 -m garage_audio.rew --check FILE` shows what would be imported, what is skipped and why a file
  is refused. It writes nothing. The exit status is 0 if the file can be imported, 1 if not, and 2 if
  the command is wrong or the file cannot be read.
- The dashboard still shows only a general message when it refuses a file; use `--check` for the reason.
- Tested with synthetic text only, not with a file exported by REW.

### Added: 2.2 and bi-amp in the dashboard's Tune form

- The form on the Tune page now covers all four speaker layouts: stereo, 2.1, 2.2 and bi-amp. A layout
  declared by the device policy cannot be changed there.
- Bi-amp requires a tweeter high-pass of at least 800 Hz, or the tuning policy's higher floor. It has
  no default, and nothing is sent without it. A banner says when Play is refused because the layout is
  not configured yet.
- **Apply now** proposes, validates and applies in one step, and stops playback. It is hidden when the
  owner's policy does not allow it. The form says which accepted correction and alignment settings a
  new layout or output removes.
- Outputs up to 32 can be entered for every layout; stereo and 2.1 used to stop at 12.
- The Tuning panel shows the approval command only when the tuning policy allows that path.
- The Tuning panel no longer says that every change needs a human approval, or that a missing policy
  file switches changes off.
- Tested with fakes only, not on real hardware. See
  [speaker layout and crossover](docs/dashboard.md#speaker-layout-and-crossover).

### Changed: dashboard wording for direct apply, refusal texts and chat upkeep

- The dashboard no longer says that a hardware correction needs an approval on the audio host. It is
  applied from Tune with **Apply now**, or by a connected agent, inside the unchanged protection limits,
  unless the owner's tuning policy forbids it.
- Every refusal code of the audio worker now has a plain explanation that says what to do, for example
  for a tweeter high-pass below the protection floor or a measurement while music plays.
- Chat shows how many agent runs and tokens are left. When a limit is used up, it says until when the
  agent is paused. See [Chat](docs/dashboard.md#chat).
- Chat has a **Delete conversation** button. It needs a server that offers `agent.session.delete`;
  an older server answers with an error, and the conversation stays.
- Tested with fakes only.

### Changed: dashboard home page, view-only sessions and login limits

- **Listen** is the start page. It shows the reported outputs and explains why there is no sound.
  Stop is on every page.
- **A trusted-LAN session without the token is now view-only.** It can read, stop, pause and
  connect Music Assistant; any other change needs the token. See
  [view-only and operator sessions](docs/dashboard.md#view-only-and-operator-sessions).
- The comparison panel no longer shows a comparison of the previous listening profile when the profile is changed
  during a read, and a new comparison no longer reuses sessions made for another profile. The Setup page ignores
  answers that arrive after locking, clears its forms, reads again after a quick unlock, and keeps what you
  are typing when it rereads. Tested with fakes only.
- Repeated wrong tokens are slowed down (`429 login_throttled`), and the number of sessions is
  limited.
- `/healthz` answers without a session. Tailscale addresses, DNS names and HTTPS origins behind a
  proxy can be allowed ([how](docs/dashboard.md#tailscale-hostnames-and-https)).

### Added: agent safety tests and an evaluation guide

- `tests/agent_safety_scenarios.py` sends unsafe requests through the real agent loop with a scripted
  model: a missing or too low tweeter high-pass, test signals above their ceilings, a sleep timer past
  4 hours, boosts and hostile names. Each refusal has a stable code and changes nothing.
- `tests/tool_surface_contract.py` checks every registry tool schema: cut-only gains, signal ceilings, the
  tweeter floor, bounds on every number, and no argument for an approval or a longer play time.
- [Evaluating an agent](docs/guides/agent-evaluation.md) says what these tests prove and what they do not,
  how to add one, and how to try a real model on your own system.
- [Agent access](docs/agents.md) no longer presents old approval rules as current. They apply only to the
  attended measurement jobs and the older approval-gated operations; earlier notes are under
  "Historical baseline".
- Known defect, recorded as a skipped test: `dsp_snapshot_list` returns snapshot names without the
  `untrusted_text` note that other tools with outside text add.
- No product code changed. Tested with fakes only; not run on real hardware or with a real model.

### Added: shared agent tools with direct control

- One tool registry (`garage_audio/capability_registry.py`) generates the MCP tools, the
  OpenAI and Anthropic function schemas, the system prompt summary and the dashboard
  operations, so they cannot drift apart. See [agent tools](docs/agent-tools.md).
- The tools control playback through Music Assistant, and volume, EQ, crossover, sub trim,
  presets, measurement and room correction through the device worker.
- **Direct apply without an approval record.** The new worker operations
  `audio.config.apply_direct` and `audio.measure.start_direct` need no root-written record
  and no confirmation. With no tuning policy file they are allowed. A policy file that says
  `hardware_apply: false` or `measurement: false`, or that is unusable, still refuses them.
  The cut-only limits, the limiter, the -12 dBFS measurement ceiling and the 4-hour play cap
  are unchanged. The older approval-gated operations are unchanged too.
- Tested with fakes only; not run on real hardware.

### Fixed: stricter checking of tool arguments

- A huge integer (such as `10**400`) is now refused as `invalid_argument`; it used to crash the check.
  Every integer outside ±2**53 is refused, because a JSON reader may round it. So is text with a lone
  surrogate, which cannot be encoded as UTF-8.
- `enum` and `uniqueItems` compare values as JSON does: `true` is not `1`, `1` equals `1.0`, and the
  order of an object's keys does not matter.
- Tool schemas may use `const`, `anyOf`, `oneOf`, `allOf`, `maxProperties`, `exclusiveMinimum`,
  `exclusiveMaximum`, `null` and a list of types. A schema with any other keyword now refuses every
  value; the keyword used to be ignored.
- The new `check_schema` finds a tool schema that could not be fully enforced. The tests run it on
  every schema of the tool registry, the ops MCP tools and the agent operations.
- CI compares the validator with the `jsonschema` package: a value accepted here must also be valid
  under JSON Schema Draft 2020-12. The few rules that are stricter on purpose are listed in
  `tests/schema_validator_reference.py`.
- The checks ran with synthetic values only; nothing was run on real hardware.

### Changed: one MCP server with direct control

- **`python -m garage_audio.mcp_server` is the single MCP server.** It offers every registry
  tool, including `agent_ask`. It speaks stdio (`scripts/dashboard-mcp`, unchanged) and now also
  Streamable HTTP: `--transport http`, `http://127.0.0.1:8770/mcp`, bearer token required. See
  [connecting MCP clients](docs/guides/mcp.md).
- The earlier dashboard tool names still work and are listed as "Legacy" after the registry
  tools. A failed call now also sets the MCP `isError` flag. `playback_play` without `player_id`
  now plays; it used to be locked.
- The ops MCP server writes one bounded line for a rejected request whatever its path holds, hides
  raw error text when a resource fails, replaces undecodable characters in results, and passes on
  the real refusal of `agent_ask`.
- **Breaking: the ops MCP server applies changes directly by default.** `allow_write`,
  `allow_playback` and `allow_measure` now default to `true`, and no approval record is needed.
  **A configuration file that leaves these keys out becomes writable on upgrade**: set them to
  `false` for a read-only server. `require_approval: true` brings back the approval records and
  the automatic revert.
- Ops MCP measurements: a recording that ends before the sweep does is graded `redo`. Playback stops
  when the recorder dies, and a worker start with a lost or unusable reply is aborted once. A level
  check that never heard the tone confirms nothing (`no_signal`, or `max_duration` when the time budget
  ran out first). Tested with fakes only.
- Ops MCP limits: without `require_approval`, EQ and channel gain are cut-only. A write that would
  remove or weaken the limiter is refused. The hard cap for measurement signals is now −12 dBFS
  (was −6); a configuration with a higher `sweep_level_max_dbfs` no longer starts. The 4-hour
  play cap is unchanged.
- The remote connector offers the registry tools too. Tokens with only `garage:read` stay
  read-only; changes need `garage:control` as well. `GARAGE_REMOTE_READ_ONLY=true` offers reads
  only.
- Tested with fakes and synthetic services only; not run on real hardware.

### Added: a test inventory, and a repaired trusted-LAN test

- `tests/trusted_lan.py` passes again. Its hand-kept list of operator operations had gone stale. It
  now pins the operations that a view-only LAN session may call, and treats every other operation as
  operator-only. Giving that session more access therefore needs a deliberate edit of the test. What
  a session may do has not changed.
- New `tests/test_inventory.py`, in the standard-library runner: every `tests/*.py` file must be in a
  known group, so a new test cannot be forgotten. Files that nobody has promoted yet are listed as
  `UNREVIEWED`, and that list may only shrink.
- Five more files now run in the standard-library runner, and so in CI: `tests/trusted_lan.py`,
  `tests/dashboard_sessions.py`, `tests/private_records.py`, `tests/webserver_lifecycle.py` and
  `tests/measurement_signal.py`. The first four use the existing stand-in for `jsonschema` when that
  package is missing.
- `tests/private_records.py` and `tests/room_profiles_domain.py` no longer need a hard-coded macOS
  temporary directory. The second still needs `PIL`, so it is not in the runner.
- [CONTRIBUTING](CONTRIBUTING.md#where-a-new-test-file-goes) explains where a new test file goes.
  [SECURITY](SECURITY.md#the-dashboard-on-your-lan-is-plain-http) names the tests that guard view-only
  access, login throttling and DNS rebinding. CI now runs them, except two listener tests that need
  a non-loopback address.

### Added: now playing, transport and source volume on the Listen page

- The Listen page has a **Now playing** card with the Music Assistant track and state, Previous,
  Play, Pause, Next, source volume, Mute and Up next. It says that the speakers play only when the
  audio worker reports it.
- One action raises the source volume by at most 5 points; lowering is not limited. The number
  shown is the value read back from the server.
- The card needs an unlocked session. The Stop buttons are unchanged and do not depend on it.
- Tested with fakes only; not run on real hardware.

### Fixed: stored names and notes are marked as untrusted for the agent

- Names and notes that someone saved earlier, or that Music Assistant or a device reports, could reach
  the model of the on-platform agent without a label. A DSP snapshot named like an instruction was one
  case. These results and refusals now lose control and invisible characters and are marked as
  untrusted, as titles, room lists and log lines already were:
  - snapshots and presets: `dsp_snapshot_list`, `dsp_snapshot_save`, `dsp_snapshot_restore`,
    `dsp_snapshot_delete`, `audio_preset_list`
  - calibration: `calibration_status`, `room_correction_propose`
  - rooms and listening profiles: `room_update`, `room_archive`, `room_annotate`, `room_confirm`,
    `listening_profile_update`, `listening_profile_guide`, `listening_profile_activate`
  - Music Assistant: `playback_source_switch`, `playback_group_set`, `ma_enrollment_status`
  - system: `alsa_status`, `hardware_inspect`, `system_status`, `setup_status`
- `health_check` is not yet marked, although it can repeat Music Assistant player names.
- The label only informs the model. No tool, limit or approval changed, and MCP clients that call the
  tools directly get the same results as before.
- A new test fails when an agent tool is added without deciding whether its results need the label.
- Tested with fakes only; not run with a real model or real hardware.

### Added: limits on how much the on-platform agent runs

- The agent accepts 30 runs per hour, 200 runs per day and 2,000,000 provider tokens per day. A
  message over a limit is refused with `agent_budget_exhausted`, which names the limit and when it
  resets, and is not saved. A model server on a private address has no token limit.
- `GARAGE_AGENT_RUNS_PER_HOUR`, `GARAGE_AGENT_RUNS_PER_DAY` and `GARAGE_AGENT_TOKENS_PER_DAY` change
  the limits. `compose.dashboard.yaml` does not pass them to the container yet. `agent.status`
  shows what is left under `budget`.
- One run can call each of volume, mute, next, previous, play and measurement start 6 times. A
  further call answers `tool_repeat_limit` and does not run.
- There is still no approval step, and tools that an MCP client calls directly are not limited.
- Credentials in tool results (provider keys, bearer tokens, JSON web tokens, passwords in URLs, values
  of keys such as `password`) are replaced with `[redacted]` before the result is saved or sent to the
  provider. Ids, player ids and IP addresses stay. A result that cannot be checked is withheld.
  Conversations saved earlier are not changed.
- Results with outside text, such as titles, room names and log lines, lose control and invisible
  characters and are marked as untrusted for the model.
- New end-to-end tests (`tests/agent_scenarios.py`) run whole conversations with a scripted model,
  including refusals, cancel, a hostile track title and a used-up budget.
- See [the on-platform agent](docs/agent-sdk.md). Tested with scripted models and fakes only, not with a
  real model or real hardware.

### Changed: stricter handling of Music Assistant replies

- A Music Assistant reply that contains NaN, Infinity or a number too large to be finite, or that is
  nested too deeply, is refused as invalid JSON. A truncated or malformed HTTP response is refused
  with `ma_error`.
- `error_code` is passed on only if it is a small whole number or a short identifier. The version
  fields from `/info` are left out if their type is wrong or a schema version is out of range.
- Player, queue and search results are checked field by field. A value of the wrong type becomes
  `null`, and so does a volume outside 0 to 100, a negative duration or a number of 2^53 or more.
  Invalid entries in group member and artist lists are dropped.
- Display text loses control characters, text-direction overrides and line separators, and is cut to
  200 characters. Ids and URIs are never altered: one that contains such characters, or is too long
  (over 1024 characters for a media URI, 200 for other ids), becomes `null`.
- `ma_get_queue` asks for a queue's items by the id in the reply only if that id is valid, and
  otherwise by the player id it was given. An album sent as an object is reduced to its name.
- Results are limited to 256 players, 64 group members, 5 artists per item, and the requested number
  of queue items and search results. Search returns only the known result lists: artists, albums,
  tracks, playlists, radio, audiobooks and podcasts.
- The volume that the shared bridge reads back after a volume change gets the same check. The room list
  that the bridge builds itself (`playback_players_list`, including its volumes) and the list of
  sources are not type-checked yet.
- Tested with fakes only; not run with a real Music Assistant server.

### Added: a working on-platform agent

- The Chat page now runs an agent that controls the system with the shared tools and applies
  changes directly. It works with Anthropic, OpenAI, or a local OpenAI-compatible server, and
  is off until one is configured. See [the on-platform agent](docs/agent-sdk.md).
- Replies stream with live tool activity (`POST /api/chat/stream`), conversations keep their
  history across turns and restarts, and a run can be cancelled. `agent_ask` runs the same agent.
- The disabled OpenAI Agents SDK scaffold is gone, and the unused `openai-agents` dependency was
  removed from the requirements (PR #24).
- `agent.session.list` no longer includes the messages; read one with `agent.session.get`.
- Tested with scripted loopback providers only, not with a real model.
- `garage-audio doctor` checks the agent provider configuration. It never reads a key file and
  does not contact the provider.

### Added: always-on status page, uninstall and everyday operations guides

- `garage-audio status-page` serves a small read-only page with the audio service's last recorded
  state and what to do about it. It works while the dashboard is down. It listens on loopback by
  default and accepts only loopback and private addresses; it has no login. The unit
  `config/system/garage-audio-status.service.example` keeps it running; nothing installs it. See
  [the command](docs/guides/cli.md#status-page).
- [Everyday operations](docs/guides/everyday-operations.md): what to do after a router restart or a
  power cut, with the DAC off or a full disk, and how to reserve an address for the audio system.
- [Uninstall](docs/operations/uninstall.md): removing the Docker stack by hand, and what to keep for
  a reinstall. Written from the installers and not run on a real host.
- The quickstart lists every standard-library test file again.

### Added: backup, restore and support bundle

- `garage-audio backup` saves the dashboard records and the root-owned policies into one private
  archive with a SHA-256 manifest, and `garage-audio backup verify` checks it. Credentials are
  left out by name. Music Assistant's own data is not included. See
  [backup and restore](docs/operations/backup-restore.md).
- `garage-audio backup verify` and `restore` refuse names that `backup` leaves out (credentials,
  approvals, lock and temporary files) and archives without files; `restore` warns about unknown
  host files; `backup` also leaves out `.env`, private key, `netrc` and cookie files.
- `garage-audio restore` verifies an archive, unpacks it into a new directory and prints the
  remaining steps. It never writes into a live system, which it also recognises without
  `GARAGE_DASHBOARD_DATA_DIR`, and does not copy a DSP configuration into the worker.
- `garage-audio support-bundle` writes redacted diagnostics to attach to an issue, and refuses to
  write if its own check still finds something to mask. Journal lines are included only with
  `--logs`; credentials in URLs, common token formats and e-mail addresses are masked in them.
- None of these commands controls a service, contacts Docker or the network, or makes sound.
  Tested with synthetic data only.

### Fixed: agent conversations survive malformed tool calls

- Every tool call of the on-platform agent now gets exactly one result, also when the model sends an
  unusable tool name or id, when a tool returns something unreadable, or when the run fails midway.
  Before, such a conversation could stay unusable: the provider refused each later message.
- A tool call whose id the conversation already holds is stored with a new unique id. Some local
  servers use the same ids in every reply.
- Conversations that were already damaged work again. The request to the provider is repaired: an
  interrupted call is reported as failed with an unknown outcome, a result without a call is left
  out, and unusable names, ids and arguments are replaced. Ids that an older conversation repeats
  are also replaced in the request. The stored conversation is not changed, and the request for a
  conversation without such problems is the same as before.
- Tested with scripted providers only.

### Agent tools and speaker topologies

- `audio_preset_apply` and the EQ tools use the shared converter (`garage_audio/dsp_model.py`).
  Presets with a different level or delay per main speaker now apply. A preset keeps the active
  headroom and sets levels with per-speaker trims.
- The EQ, sub trim and crossover tools also edit role-based configurations. They do not change the
  layout or the outputs. Agents can now make the owner's policy layout active with
  `audio_layout_apply`, and change a bi-amp tweeter high-pass with `audio_biamp_crossover_set` or
  the ops MCP tool `dsp_set_crossover`; see "bi-amp and 2.2 bring-up tools" above.
- `dsp_status` reports `reset_reason`. `recovery_status` counts `waiting_for_device` as a state
  that recovers by itself.
- The converter accepts output numbers above 12, for the wider devices a version 2 policy allows.

### Fixed: microphone calibration download and import with damaged input

- A damaged zip archive is refused with `calibration_invalid`, for downloads and for imports. Only
  stored and deflated zip members are accepted.
- Malformed links, redirects and form addresses from the vendor's site give a reason and the manual
  steps. One malformed link no longer discards the good ones.
- A refused address or model no longer uses up the interval between two downloads.
- File names from a server, a link or a zip are decoded and cleaned before they are stored.
- A missing or unreadable import directory is reported as `import_dir_unavailable`.

### Speaker topologies

- Role-based configurations (`2.0`, `2.1`, `2.2`, `bi-amp`) next to the existing form, which
  compiles exactly as before. On hardware, `2.2` and `bi-amp` need a four-output device
  policy (above). `bi-amp` needs an explicit tweeter high-pass at or above the policy floor.
- `mains_alignment`: trim and delay per main speaker.
- Room alignment in worker mode sets every speaker on its own instead of averaging the mains,
  works without a sub, and cuts the mains when the sub is the quietest speaker. PEQ and alignment
  proposals accept speaker roles.
- Room proposals show the quality of the measurement they rest on (`basis_quality`, `warnings`), and
  the apply result repeats the warnings. The next step in worker mode matches `require_approval`. If
  the reply to an apply is lost, the worker configuration is read back once: the result says applied,
  or that the outcome is unknown, with the id to revert. In legacy mode the apply result names the
  `ops_rc_*` filters it replaced. Damaged measurement and proposal records are refused by name
  instead of as `internal`. Tested with fakes only.
- `profile.to_worker_spec` converts a saved profile to a worker configuration with a diff. What the
  worker cannot express is listed by field, never clamped or dropped. Shared with the ops MCP
  server through `garage_audio/dsp_model.py`.
- A saved configuration that is unusable or no longer matches the policy outputs is set aside
  at start instead of stopping the worker; `audio.config.get` reports `reset_reason`. The
  policy default then applies, at −6 dB headroom and without the old correction. This includes a
  saved trial with no previous configuration, which used to stop the worker at every start.
- Integers beyond the floating-point range are refused like any other out-of-range value.

### Fixed: ops MCP audit bounds resonant pass filters

- The configuration audit now reports a second-order `Highpass` or `Lowpass` whose `q` is missing,
  not a positive finite number, or gives a resonance above 6 dB (`q` above about 1.9). Before, any
  `q` passed. `dsp_get_config` lists such a filter when it is already live.
- `dsp_restore_backup` can no longer restore a backup with such a filter, even when the same filter
  is already live. Build steeper crossovers as a `BiquadCombo`.
- Changes to other filters still work beside one that is already live. Tested with fakes only.

### Breaking: ops MCP consent and the websocket path

The approval records and trials below now apply only with `require_approval: true`; see "one MCP
server with direct control" above.

- **The `user_confirmed` argument is removed** from every ops MCP tool that had it
  (measurement and room-correction apply). Passing it is now a schema error. It was a
  boolean the agent supplied itself, so it was never consent. Consent is now a
  short-lived record a human writes as root with `scripts/approve-audio-change`
  (`apply <proposal id>`, `measure`, `dsp`). Clients and prompts that send
  `user_confirmed` must drop it and ask the human to run the command instead. See
  [ops MCP: human approval](docs/ops-mcp.md#human-approval).
- With `worker.url` set (the Docker stack), the ops MCP tools `dsp_set_main_volume`,
  `dsp_set_mute`, `dsp_confirm_change` and `dsp_restore_backup` are refused with
  `not_available_worker_mode`. `dsp_update_peq`, `dsp_set_channel_delay` and
  `dsp_set_channel_gain` are no longer refused: they go through the device worker (PR #34, above).
  For a room correction use `room_apply_correction`, `room_confirm_correction` and
  `room_revert_correction`. In worker mode `measurement.play_argv` is unused and
  `measurement.loopback` must be null.
- In legacy mode (no `worker.url`) every CamillaDSP configuration write, unmute and
  volume increase now needs a `dsp` approval record, and each write is a trial that is
  restored unless `dsp_confirm_change` arrives within `limits.confirm_seconds`.
- **Fixed:** in legacy mode an unconfirmed DSP change is now always rolled back. Volume and mute
  writes no longer prune the backup it returns to, a failed restore is retried without using up
  the other backups, a server restart inside the window resumes the countdown, and a clock step
  or a damaged deadline cannot extend it beyond one more window. The trial is recorded before the
  change is sent. Tested with fakes only, not on a live CamillaDSP.
- **Fixed:** in legacy mode a server-owned (`ops_*`) filter that sat in a bypassed pipeline step
  or in a step for another channel was reported as applied but did nothing on the requested
  channel. It is now moved to an active step for exactly that channel. `dsp_list_backups` shows a
  damaged backup as one error row instead of failing. Tested with fakes only.
- No boost on the worker path: correction gain is −12 to 0 dB, at most six filters per
  channel.
- Every compiled graph now ends in a protection limiter (default −1 dBFS) on every routed
  output, and a 2.1 graph has a 20 Hz sub high-pass by default. A saved configuration
  keeps loading; the graph it compiles to changes. A tuning policy file that exists but
  is unusable refuses playback with `tuning_policy_invalid`.
- The audio image has new modules and `compose.audio-hardware.yaml` has two new
  read-only mounts, so the image ids, the frozen input hashes and the
  `config/audio-boot-inputs.json` digest all change on redeploy. See
  [host configuration migration](docs/operations/host-config-migration.md#agent-tuning-what-an-existing-host-needs).

### Fixed: doctor and status with interfaces other than the UMC1820

- `garage-audio doctor` and `status` compare the attached USB DAC with the installed device
  policy. Any interface that a valid version 2 policy names is accepted, and `status` can
  report `ready` for it. An attached interface that the policy does not name is now a warning.
- Without a usable policy, a DAC that matches a shipped hardware profile passes, and the
  result names the profile. Other DACs get a pointer to the generic profiles.
- The device policy check accepts identities with a `binding` (serial or USB port), and the
  Music Assistant check uses the address in the ops MCP configuration. Both ended as "this
  check could not finish" before.

### Breaking: redeploying an existing host

- `/etc/garage-audio/audio-boot.json` now has eleven required keys. Four are new:
  `install_root`, `parent_interface`, `carrier_mac` and `carrier_image`; `ma_settings` must
  equal `install_root` + `/state/ma/settings.json`. The new code refuses a seven-key file and
  the old code refuses the new one. A running host is unaffected until it is redeployed.
  Follow the ordered sequence in
  [host configuration migration](docs/operations/host-config-migration.md): stop the
  owner, install the new release (and the network helper, if you refresh it), install the
  new file, run `check-host-config --installed`, then start. Keep the seven-key file
  and the previous helper for rollback. Leave the installed enrollment bootstrap and unit
  alone; replacing them is optional and documented separately. Rebuild the audio image.
- `scripts/bootstrap-container-audio.py` requires `--serial SERIAL` or `--policy PATH`.
- The enrollment daemon (`garage_audio.ma_enrollment_installer`) requires `--root` if you
  later replace the installed unit. Do not swap the module under an existing unit.

### Changed: measurement and microphone-calibration text import

- Text imports also accept semicolon-separated rows, decimal commas, quoted or unit header
  rows, `!` comment lines and one trailing separator per row.
- Numbers must be plain ASCII. Values such as `2_0` or full-width digits, which used to be
  read as numbers, are refused. A refused row is named by its line number.
- `python3 -m garage_audio.calibration --check FILE` reports whether a file would be
  accepted, and why not, without writing anything.
- Tested with synthetic files only.

### Added

- `garage-audio` command with `doctor` (read-only host checks with a fix for each finding,
  `--json`, `--phase`), `status`, `version` and `init`.
- `garage-audio init` hides credentials in every common spelling when it shows how an
  existing file differs (inline JSON, `*_AUTH`, `*_KEY`, `Bearer`, URL passwords, private
  key blocks), and reports deeply nested JSON as bad input.
- `garage-audio init` writes configuration candidates from the examples into a directory
  for review. It needs no root and no DAC, installs nothing, and never replaces a file
  without `--force`. `--dashboard-only` writes a dashboard environment file and prints the
  commands that start the dashboard alone. `scripts/install.sh` runs `init` and then the
  preinstall checks from a checkout.
- `garage-audio status` and `doctor` report a setup mode: `setup_required`,
  `config_invalid`, `dac_missing`, `configured`, `ready` or `unknown`.
- Documentation: [the `garage-audio` command](docs/guides/cli.md), a first-run path in the
  quickstart that starts with the dashboard when there is no DAC, and "Start with
  `garage-audio doctor`" in the troubleshooting guide.
- Agent tuning on the worker path
  ([README](README.md#agent-tuning), [ops-mcp.md](docs/ops-mcp.md)):
  - A root-owned tuning policy, `/etc/garage-audio/tuning/tuning.json`
    (`config/audio-tuning.example.json`; `scripts/check-host-config --tuning`), with the
    switches `hardware_apply` and `measurement` (default `false`), `confirm_seconds`,
    `measurement_max_dbfs` and `protection`. The `false` defaults block only the approval-gated
    operations: with no policy file, direct apply and direct measurement are allowed
    ("shared agent tools with direct control" above). An explicit `false` blocks both kinds.
  - `scripts/approve-audio-change`: root-only CLI that writes one-use `apply` and
    time-limited `measure` and `dsp` approval records to
    `/var/lib/garage-audio/approvals`. It refuses to run from files a non-root user can
    change.
  - Worker hardware apply, which used to be blocked outright. The approval-gated apply is
    allowed only when the policy has `hardware_apply: true` and an approval record for exactly
    that proposal exists. Direct apply, now the default, needs no approval record and no policy
    file, but `hardware_apply: false` or an unusable file refuses it. The approval-gated
    apply comes with a dead-man: `audio.config.confirm` and
    `audio.config.revert`; an unconfirmed trial reverts after `confirm_seconds`
    (`configuration_trial_expired`). Apply, revert and expiry stop playback.
  - Worker-run measurement signal: `audio.measure.start`, `.status`, `.abort`. The
    worker renders an approved sweep or tone program into a copy of the production graph.
    It never interrupts music; a fresh Play ends a measurement
    (`measurement_preempted_by_play`).
  - Ops MCP worker mode (`worker.url`, `worker.token_file`) and the tools
    `room_confirm_correction`, `room_revert_correction`, `tuning_status` and
    `dsp_confirm_change` (64 tools in total).
  - Graph compiler: `powered-sub-2.1` with the sub on output 5, optional `crossover`,
    `sub_alignment` and `mains_delay_ms`, protective high-pass filters and the protection
    limiter (a clipper, not a look-ahead limiter).
  - USB calibrated measurement microphone support: UMIK-style calibration files for 0°
    and 90°, the `measurement.mic` configuration section, a calibration-required gate, an
    SPL estimate marked unverified, and recorder templates for an interface input.
  - Dashboard **Tuning** panel: policy status, pending proposals with the diff and the
    approval command to copy, trial countdown with Confirm and Revert, active protection.
    It has no approve button.
  - The 4-hour playback cap is unchanged and now has a test.
- **Ordinary USB DACs (device policy version 2).** The root-owned policy can now describe any
  USB DAC with 2 to 32 channels, including playback-only devices, devices with several
  alternate settings and, by opt-in USB port binding, devices without a serial.
  `scripts/bootstrap-container-audio.py` gains `--inspect` and the options that describe a
  device. Version 1 (UMC1820) policies and their DSP graphs are unchanged. Tested with
  synthetic devices only.
- **Hardware profiles.** Six built-in USB DAC descriptions in `config/hardware-profiles/` supply
  defaults when you write that policy: Behringer UMC1820, Focusrite Scarlett 2i2, miniDSP Flex,
  MOTU UltraLite-mk5 and two generic ones. Only the UMC1820 is verified on real hardware. See
  [hardware profiles](docs/hardware-profiles.md).
- **`waiting_for_device`.** A device that is absent or powered off when a generation starts is
  waited for without a retry limit instead of ending the owner as `terminal`.
- **DHCP lease loss recovery.** A lost carrier lease (`deconfig`, `leasefail`, `nak` or
  `lease_expired`) is recorded write-once as guard kind `dhcp_lease_lost`, classified
  `lease_outage` and retried by the Supervisor in a persistent `waiting_for_dhcp` mode: 5,
  30, 60, 120, then every 300 s with no count limit, including while a new generation cannot
  get a lease (`DhcpUnavailable`). The mode ends on `ready`, operator stop or any other
  result. A changed address (`dhcp_address_changed`) uses the existing bounded 5/30/120 s
  retries. Retry only after `verify_closed` proves the stop. `address_lost` and every
  security, ownership, identity, DAC, policy and operator stop stay terminal.
  `audio_recovery status` reports `dhcp outage attempts`.

- **Driver timeout recovery.** A `subprocess.TimeoutExpired` raised by the lifecycle driver
  after dependents were registered (typically host memory or I/O pressure) is no longer
  always terminal. With the guard alive, nothing classified or revoked and no
  permission/OS/value error in the chain, it is recorded write-once as `guard-failure.json`
  kind `driver_timeout` before teardown and retried by the existing bounded Supervisor (5,
  30, 120 s; same caps). The retry is refused unless `verify_closed` proves the stop,
  including that the guard ended by the owner's own stop and every revocation was
  `operator_stop`. Every other timeout and every permission, identity, lease, device and
  policy failure stays terminal; pre-admission handling is unchanged; exhaustion still exits
  1 and needs an explicit owner start (systemd restarts only exit 75).
- **The gap between recovery actions survives a damaged record.** The minimum gap
  (`min_action_interval_seconds`) of the ops MCP recovery tools now also holds when
  `recovery-actions.json` is damaged, unreadable or dated in the future. The first request then
  replaces the record and is refused, so the wait is one interval; `force` does not bypass it.
  Plan and result also say when `start` changes nothing because the unit is already active, and
  the plan says when the unit state could not be read. Tested with fakes only, not on an audio
  host.
- **OOM protection for containers.** Every long-running container of a generation is now
  created with `oom_score_adj` -800: the Compose key in `compose.audio-network.yaml` (Music
  Assistant, transport, device worker, dashboard) and `compose.audio-boot.yaml` (observer),
  and `--oom-score-adj -800` on the carrier's `docker create`. No capability, user, network
  or privilege setting changed. **This takes effect only at the next owner start after the
  new release is deployed** (the Compose digests in `/etc/garage-audio/audio-boot.json` and
  the host copy of `audio_network.py` change with it); running containers are not altered
  and Docker must not be restarted for it. Needs a rootful Docker daemon.
- The example resource-protection drop-in gained `OOMScoreAdjust=-900` (strong protection,
  deliberately not -1000) and `ManagedOOMPreference=avoid`, clearer sizing guidance, and a
  statement of what it does not cover: the unit's OOM score does not reach containers (they
  run in Docker's own scopes) and the Docker daemon's score is not inherited by them. It
  remains an example that nothing installs.
- Documentation: "Driver timeout recovery", "Why systemd `Restart=` is not the safety net"
  and "Resource protection and its limits" in [audio-recovery](docs/audio-recovery.md); a new
  [Out of memory](docs/guides/troubleshooting.md#out-of-memory-all-containers-exited-137)
  troubleshooting section (symptom, confirmation, the one safe `systemctl start`, prevention).
- Adopter documentation: a rewritten [README](README.md), a
  [documentation index](docs/README.md) that classifies every existing document, a
  [quickstart](docs/guides/quickstart.md) with three honest paths, an
  [architecture](docs/design/architecture.md) description with code citations and a
  glossary, [troubleshooting](docs/guides/troubleshooting.md),
  [connecting MCP clients](docs/guides/mcp.md), a
  [porting guide](docs/operations/porting.md) and a best-effort
  [install procedure](docs/operations/install.md) that marks what is broken or unverified.
- Background guides moved out of the README:
  [why not an AVR](docs/guides/why-not-an-avr.md),
  [building your own system](docs/guides/building-your-own-system.md),
  [agent workflows](docs/guides/agent-workflows.md),
  [measure, improve, verify](docs/guides/measure-improve-verify.md).
- Community files: [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md),
  [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), this changelog, issue templates and a pull
  request template.
- Example files that no code loads: `config/audio-boot.example.json`,
  `config/audio-device-policy.example.json`, `config/mcp-client.example.json`.
- `scripts/check-no-host-values.py`, a CI gate that rejects the author's user name, home
  paths, LAN prefix and host name in tracked files, with a line-scoped allowlist for the
  literals that are still compiled in.
- `scripts/run-synthetic-tests`, a standard-library helper that runs the tests needing no
  hardware, each in a network namespace without connectivity when `unshare` allows it. CI
  runs it, and a further list of tests that need the pinned dependencies.
- Package metadata: project URLs, keywords and classifiers in `pyproject.toml`.
- `garage_audio/host_config.py`: one standard-library validator module for the
  per-install values, imported by the boot owner, the device worker, the guard, the
  enrollment installer and the checker. Errors name the key and never echo the value.
- `scripts/check-host-config`: read-only pre-deploy check of a boot configuration, device
  policy and `.env` (`--installed` adds the root ownership and mode checks). Prints key
  names and verdicts, never values.
- `scripts/gen-audio-boot-inputs.py`: deterministic `--write` and `--check` of the
  installer manifest `config/audio-boot-inputs.json`. CI now runs `--check`.
- [Host configuration migration](docs/operations/host-config-migration.md) guide.
- `tests/host_config_pins.py`: synthetic tests for the validators, the boot schema, the
  device policy, the manifest generator, the checker and the enrollment endpoint check.
- `config/system/garage-ma-enrollment-admission.service`: the enrollment admission unit the
  owner starts is now in the repository. It must be rendered and installed by hand
  ([install, step 8](docs/operations/install.md#8-owner-unit-and-drop-ins)).
- `garage-audio mcp-config` (also `garage-audio mcp config`) prints the MCP client entry for
  Claude Code, Claude Desktop or Cursor, over stdio or HTTP. It writes no file and never takes
  a token. See [connecting MCP clients](docs/guides/mcp.md#generating-a-client-entry).
- `system_status`, the ops MCP status and the MCP servers now report the Garage Audio version.

### Fixed: Ops MCP configuration is refused, not guessed

- **A configuration file with a repeated key or an impossible port no longer loads.** Before, the
  last of two `allow_write` or `require_approval` keys silently won, and a URL such as
  `http://host:99999` was accepted. Repeated `_comment` keys are still allowed.
- Every malformed value now gives one configuration error that names the problem. Some wrong
  types, broken URLs, files that are not UTF-8 and very deep nesting used to end in a traceback.
- `NaN`, `Infinity`, numbers too large to represent and files over 1 MiB are refused.
- The configuration file must be a regular file or a symlink to one. A named pipe, including shell
  process substitution, is refused. A token file that is a named pipe is refused instead of
  blocking the server forever.
- `GARAGE_OPS_MCP_PORT` and `GARAGE_OPS_MCP_CAMILLA_PORT` accept only 1 to 5 ASCII digits.
- This also applies to `garage-audio-mcp --host-config`. Defaults and safety limits are unchanged.

### Changed

- **The owner's base unit has `Restart=no`** instead of `Restart=on-failure`, so systemd
  retries only exit status 75, through the recovery drop-in. A host with the earlier
  `garage-audio-network.service` keeps the old behaviour until the new file is installed.
  The documentation now says so.
- **Compose files no longer default to the author's paths and address.**
  `GARAGE_MA_STATE_DIR`, `GARAGE_MUSIC_DIR`, `GARAGE_DASHBOARD_DATA_DIR`,
  `GARAGE_DASHBOARD_AUTH_DIR`, `GARAGE_LAN_IP`, `GARAGE_APP_AUTHORITIES` and, for the
  enrollment overlay, `GARAGE_MA_ENROLLMENT_DIR` are required. `docker compose` stops with
  a message naming the variable until each is set. `GARAGE_TRUSTED_LAN_AUTHORITY` must be
  set but may be empty, which disables token-less LAN access as before. A frozen release
  that already exists is not affected; a new frozen environment file needs these
  variables.
- **Operator scripts no longer default to the author's host.** `scripts/dashboard-mcp` and
  `scripts/dashboard-status` require `GARAGE_HOST` (the latter also `GARAGE_REMOTE_ROOT`);
  `scripts/stage` requires `GARAGE_HOST`, `GARAGE_EXPECTED_HOSTNAME` and
  `GARAGE_REMOTE_ROOT`; `scripts/dashboard-stage` takes `--host`, `--remote-root` and
  `--compose-env-file` (or `GARAGE_HOST`, `GARAGE_REMOTE_ROOT`, `GARAGE_REMOTE_ENV_FILE`);
  `scripts/deploy-connect-muted.py` and `scripts/freeze-connect-scoped.py` read
  `GARAGE_INSTALL_ROOT`; `scripts/prepare-spotify-connect.py` reads `GARAGE_MA_STATE_DIR`;
  `scripts/provision.py` requires `--admin-user`; `scripts/admin-prerequisites` uses
  `GARAGE_ADMIN_USER` or the invoking `sudo` user.
- Live tests that contact a real audio host now print `SKIP:` and exit 0 unless their
  environment variables are set. Test fixtures use generic private addresses.
- The dashboard's "copy MCP configuration" text shows the placeholder
  `<user>@<audio-host>` instead of a real SSH target.
- **Per-install pins moved from source into root-owned configuration.** The USB serial is
  read from `identity.serial` in `/etc/garage-audio/docker-device.json`; the hardware
  model (`MODEL`, `CAPABILITIES`) stays in `garage_audio/audio_device.py`. The macvlan
  parent interface, the carrier MAC and the install root are read from
  `/etc/garage-audio/audio-boot.json`; the Music Assistant settings path and the
  enrollment root are derived from the install root. Nothing has a default; placeholders
  are refused.
- `scripts/bootstrap-container-audio.py` builds its udev rule and the device policy from
  the validated serial given with `--serial` or read with `--policy`.
- `scripts/install-ma-enrollment.py` renders `@ENROLLMENT_ROOT@` into the unit's
  `ExecStart` and `ReadWritePaths` from the boot configuration's `install_root`.
- `scripts/install-audio-network.py` also copies `audio_device.py`, `audio_recovery.py`
  and `host_config.py`, which the installed modules import.
- `config/audio-boot-inputs.json` regenerated; it now matches the tree.
- Safety-review follow-ups for the pins (all fail closed; nothing loosened):
  - `audio_boot.load_config` validates the device policy, when the file exists, before
    any carrier side effect (namespace, macvlan link, DHCP lease). The hardware path still
    re-checks it before mapping devices.
  - `scripts/install-ma-enrollment.py` renders and validates the unit before its first
    write, so a bad template leaves nothing behind; it also refuses to run unless its own
    `host_config.py` matches the inventoried digest.
  - `scripts/dashboard-cached-context` lists `host_config.py` in the enrollment
    bootstrap inventory, matching the installer (it was refused before).
  - `install_root` may not lie beneath `/proc`, `/sys`, `/dev`, `/run`, `/tmp`, `/boot`,
    `/etc`, `/bin`, `/sbin`, `/lib`, `/lib64` or `/usr`.
  - Strict JSON also refuses overflowing numbers such as `1e999`.
  - `scripts/dashboard-stage` requires `garage_audio/host_config.py`;
    `tests/compose.audio-source.yaml` mounts it beside `audio_device.py`.
  - The host-configuration migration guide now has an ordered
    stop / install release / install new boot config / verify / start sequence, a
    matching rollback, and a separate optional procedure for replacing the enrollment
    bootstrap (not part of the supported redeploy).
- The Music Assistant endpoint accepted by the enrollment installer and admission builder
  is `http://music-assistant:8095` or `http://<RFC1918 IPv4>:8095`
  (`host_config.validate_ma_endpoint`), instead of one subnet of the author's LAN.
  Loopback, link-local, public addresses, other host names, paths and userinfo are
  refused.
- `scripts/check-no-host-values.py` also matches the author's serial, interface and MAC
  prefix, and the LAN prefix in regex-escaped form. Its allowlist covers only the
  copyright holder's name on the lines that state it.
- **REW replies are checked.** Non-finite or out-of-range numbers, unusable frequency axes
  and phase data of the wrong length or range are refused with `rew_error` instead of
  stored, and the phase unwrap is bounded. An unusable impulse response keeps the
  frequency response, with a note.
- **Docker is the supported stack.** The native generation A (systemd user units,
  `config/system/garage-audio-dsp.service`, `config/system/garage-speakers.service`,
  `ma_provider/`, `scripts/provision.py`, `scripts/install-native` and their helpers) is
  legacy: kept for reference, unsupported, and not on the adopter path.
- License holder: `LICENSE`, `pyproject.toml` (`authors`, `maintainers`) and the
  policies name Zach Blankenship. The MIT text is unchanged.
- Existing documents: host-specific values replaced with placeholders (`192.0.2.10`,
  `<user>@<audio-host>`, `<install-root>`, `<SERIAL>`). `docs/publication.md` now states
  the current dashboard MCP surface (40 tools, 5 resources, 1 prompt).
- `.env.example` documents every variable above, plus the commented variables of the boot
  and enrollment overlays.
- `scripts/publication-check.py` and `MANIFEST.in` include the four new root-level
  community files and Markdown under `.github/`.
- **The carrier image is `carrier_image` in the boot configuration**, no longer a literal in
  the source: a local image id or a registry reference pinned by digest. The owner refuses to
  start if the image is absent and never pulls it.
- **Enrollment is opt-in.** The owner starts the enrollment units only when the boot
  configuration has `"ma_enrollment": "enabled"`; it used to do so in every generation. A host
  that uses enrollment must add the key.
- The owner's count of three retries resets after a generation has stayed ready for 6 hours.
  It used to last for the whole owner invocation.
- The version is defined once, in `garage_audio/_version.py`; `pyproject.toml` reads it.
- The sdist now includes `skills/`, and there are issue forms for feature requests and for
  install or hardware reports (PR #24).

### Fixed: support bundle masks tailnet names and account identifiers

- `garage-audio support-bundle` now masks tailnet names (`*.ts.net`), Tailscale keys and macOS
  home paths.
- It masks Spotify user URIs and session cookies (`sp_dc`, `sp_key`, `sp_t`), and values labelled
  as a user, login or account name.
- Serial numbers written as `S/N:` or `serial#` are masked too.

### Known issues

Documented in the [install procedure](docs/operations/install.md#known-gaps):

- How `garage_audio` becomes importable for the guard (`python -m
  garage_audio.audio_network`) and for `audio-lifecycle.py` in a release directory is
  not settled: neither unit sets `WorkingDirectory` or `PYTHONPATH`.
- No images are published. CI builds all three images but never opens an audio device.

### Fixed: the measurement plan stays inside the room

- `measure_plan` marks positions that would be outside the room (`outside_room`) and names
  the wall. `measure_session_start` repeats the plan warnings, and the guided session tells
  the agent to skip such a position instead of asking for the mic to be placed there.
- A listening position other than `main` that is not stored is refused with the stored
  names, and an ear height at or above the ceiling is refused. A refused start leaves the
  active session as it was.
- A damaged room profile no longer breaks the tools: malformed parts are left out and listed
  in `ignored`.
- `room_profile_update` lists `remove` paths that do not exist in `not_removed`, and seating
  width and depth must be 0.3-10 m.

## [0.1.0] - 2026-11-25

First tagged release: the state of the author's installation, published as source under
the MIT license.

### Added

- **Docker "network owner" stack.** A root service (`garage-audio-network.service`,
  `scripts/audio-lifecycle.py`) creates a private network namespace with its own DHCP
  lease and a default-drop firewall, and starts Music Assistant 2.10.5 (with a patch for
  Spotify-authoritative volume), a transport container (PipeWire, WirePlumber,
  Squeezelite), an observer, a network-less device worker (CamillaDSP 4.1.3 on a
  Behringer UMC1820, outputs 3 and 4) and the dashboard as one *generation*. A guard
  process re-verifies the generation continuously and revokes it on any change.
- **Fail-closed device admission**: exact USB identity and descriptor, device node
  ownership, an exclusive lock, a muted start at -90 dB, and playback only after a fresh
  "playing" transition observed from Spotify Connect.
- **Powered sub on output 5** through an exact device policy (`[3, 4, 5]`), with a
  fourth-order Linkwitz-Riley crossover in the declarative DSP configuration. Level and
  phase are not verified on hardware.
- **Bounded recovery.** Failures are classified `recoverable`, `preadmission` or
  `terminal`; the owner retries at most three times per invocation after 5, 30 and 120
  seconds, and a read-only status command reports the state:
  `python3 -m garage_audio.audio_recovery status [--root PATH] [--json]`.
- **Guard heartbeat tolerance** (pull request #1). A guard that is alive but slow under
  host memory, CPU or I/O pressure is tolerated for a configurable time
  (`GARAGE_AUDIO_GUARD_HEARTBEAT_TOLERANCE`, 10 to 300 s, default 12) and then treated as
  a recoverable stall instead of a terminal failure. An example resource-protection
  drop-in is included.
- **Operator MCP server** `garage_audio.ops_mcp` (pull request #2): 60 tools over stdio or
  token-protected loopback HTTP for health, recovery, Music Assistant, CamillaDSP, room
  correction and measurement. Read-only by default; `allow_write`, `allow_playback` and
  `allow_measure` gate everything else. Includes a room model, cut-biased PEQ and
  alignment proposals, DSP backups and rollback, a built-in sweep engine with guided
  microphone placement, and microphone calibration detection, download and import.
  Tested against fakes and a simulated room, not against hardware.
- **Dashboard**: a standard-library web server and plain-JavaScript UI on port 8098 with
  token login, exact Host and Origin checks, an optional trusted-LAN mode, room and
  listening-profile records, offline REW import and analysis, measurement jobs, and a
  correction lifecycle.
- **Dashboard MCP server** (`garage_audio.mcp_server`, reached with
  `scripts/dashboard-mcp` over SSH): the dashboard's operations as MCP tools, with
  playback locked.
- **Remote read-only MCP connector** with OAuth 2.1 resource-server validation. Source
  only; not deployed.
- **Agent skill** (`skills/garage-audio/SKILL.md`) and `scripts/install-agent-skill`.
- **Packaging and CI**: a reproducible sdist and wheel check, an import and asset smoke
  check, web tests, and a dashboard image build.
- The earlier **native generation** (systemd user units, a custom Music Assistant
  provider, `scripts/provision.py`) remains in the tree as legacy.

### Fixed

- **Spotify Connect visible and "playing" but silent** (pull request #3). PipeWire
  creates its socket with mode 0755; a stale socket on the persistent volume could
  satisfy the transport's readiness wait, after which PipeWire recreated the socket with
  a mode the device worker could not use. `scripts/container-transport` now removes a
  stale socket and lock before starting PipeWire (never one whose lock a live PipeWire
  holds), sets group and mode, and verifies the result or exits. The device worker now
  halts with reason `capture_connect_failed` when its capture process exits within half a
  second of starting, instead of reporting "playing".
- **Owner going terminal on a name-resolution error at boot** (pull request #3).
  Transient resolver and connection failures while Music Assistant or the resolver is
  still starting (`EAI_AGAIN`, `EAI_NONAME`, `EAI_NODATA`, connection refused or reset,
  including wrapped and stringified forms and the aiohttp class names reported by the
  policy script) are classified `preadmission` and retried within the bounded budget.
  When the budget is spent the owner exits with status 75, which the recovery drop-in
  lets systemd retry under a start limit. A `PermissionError` anywhere in the chain is
  still terminal.
- UMC1820 udev ownership now survives reboots: the rule's owner uid resolves through a
  `garage-dac` system account created by the bootstrap.
- The owner recovers after restarts instead of going terminal, and a guard-failure of a
  non-recoverable kind keeps precedence over network-looking errors.
- The observer container has a `/tmp` tmpfs so its decision trace can be written.
- Receiver ownership scans stay valid during unrelated file-descriptor churn; a fresh
  Spotify Play is preserved through pending device activation.

### Known limitations at release

- One installation. Host-specific values were committed in source, tests and documents
  (addressed under "Unreleased").
- Microphone capture, sweeps, applying DSP configuration to hardware from the dashboard,
  and room-correction results are implemented but unverified on real hardware.
- amd64 only. No DAC other than the author's UMC1820 without source edits.

[Unreleased]: https://github.com/blankenshipz/garage-audio/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/blankenshipz/garage-audio/releases/tag/v0.1.0
