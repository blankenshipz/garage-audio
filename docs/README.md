# Documentation index

Garage Audio's documentation grew alongside one installation. Some files are guides you can
follow, some are design contracts, and many are **dated operator records** of what was done
or decided on the reference host. This index says which is which.

How to read the classes:

| Class | Meaning |
|---|---|
| **Guide** | Written for someone using or adopting the project. Follow it. |
| **Reference** | Describes how a component of the reference installation works or is operated. Accurate about the design, but written for the author's host: expect to adapt, and do not replay its commands against your system. |
| **Design** | A contract, proposal or roadmap. May describe things that are not deployed. |
| **Record** | A historical journal or evidence note from the reference installation. **Not instructions.** Kept for provenance. Statements in these files were true on their date and may contradict newer files. |
| **Research** | Exploratory work with no connection to the running system. |

## Start here

| Document | Class | What it is |
|---|---|---|
| [../README.md](../README.md) | Guide | Overview, status, requirements, configuration, MCP servers |
| [guides/quickstart.md](guides/quickstart.md) | Guide | Three honest paths: run the tests, use the ops MCP server, port the full stack |
| [guides/cli.md](guides/cli.md) | Guide | The `garage-audio` command: check a host, see its setup mode, write configuration candidates, start with the dashboard alone, back up, collect a support bundle |
| [guides/architecture-and-safety.md](guides/architecture-and-safety.md) | Guide | The stack on one page: its parts, how a request becomes sound, and every speaker-safety limit with where it is enforced |
| [guides/troubleshooting.md](guides/troubleshooting.md) | Guide | Symptoms, causes, checks and fixes, and what to put in a bug report |
| [design/architecture.md](design/architecture.md) | Design | How the system is built, with code citations, and a glossary |

## Guides

| Document | What it is |
|---|---|
| [guides/open-source-adoption.md](guides/open-source-adoption.md) | Adopting or integrating the project: who it suits, a five-minute sandbox without hardware, connecting an MCP client, the safety guarantees, and how to take part |
| [guides/contributing-advisors.md](guides/contributing-advisors.md) | Contributing an advisor: a complete small example with its test, the input and speaker-safety rules, parity between Python and the dashboard, the ops MCP tool, and the checks before a pull request |
| [guides/agent-integration.md](guides/agent-integration.md) | Connecting an AI agent: client entries for both MCP servers, raw JSON-RPC, how tools, operations and fixed limits fit together, and four walkthroughs from prompt to report |
| [guides/use-cases.md](guides/use-cases.md) | Cookbook: eighteen tasks with commands to copy, what the agent does and what stays with you |
| [guides/hardware-setups.md](guides/hardware-setups.md) | Four example systems, from a stereo pair to a garage and a patio in step, with parts, signal flow and checks. Example numbers, not measured results |
| [guides/hardware-wiring-and-safety.md](guides/hardware-wiring-and-safety.md) | Wiring a 2.0, 2.1 or bi-amp system: topologies, cables, grounding, tweeter protection, and a checklist before an amplifier is switched on |
| [guides/building-your-own-system.md](guides/building-your-own-system.md) | Planning hardware, sources and the path from wiring to DSP |
| [guides/everyday-operations.md](guides/everyday-operations.md) | What to do after a router restart, a power cut or with the DAC off; reading the status page, disk space, and a DHCP reservation |
| [hardware-profiles.md](hardware-profiles.md) | Using your own USB DAC: built-in hardware profiles, inspecting a device, the version 2 device policy, adding a profile |
| [hardware-compatibility.md](hardware-compatibility.md) | What is known about each USB DAC with a built-in profile, and what to check before you buy one |
| [guides/sound-troubleshooting.md](guides/sound-troubleshooting.md) | For the person in front of the speakers: start from what you hear and follow the steps |
| [guides/why-not-an-avr.md](guides/why-not-an-avr.md) | Motivation and the tradeoff against a conventional receiver |
| [guides/agent-workflows.md](guides/agent-workflows.md) | What to ask an MCP-connected agent, and what stays with you |
| [guides/agent-evaluation.md](guides/agent-evaluation.md) | How the fixed limits are tested against an agent, how to add a scenario, and a checklist for trying a real model |
| [guides/measure-improve-verify.md](guides/measure-improve-verify.md) | The intended measurement and correction workflow, with its limits |
| [guides/dsp-workflow-end-to-end.md](guides/dsp-workflow-end-to-end.md) | One tuning job from start to finish: placement, microphone check, cut-only EQ, lint, limiter, drift and backup, with commands and output. Synthetic numbers, not measured results |
| [agent-tools.md](agent-tools.md) | The shared agent tools: limits, listening presets and A/B compare, speaker alignment, snapshots, other rooms, sleep timer, activity log, speaker layouts |
| [listening-scenes.md](listening-scenes.md) | Listening scenes: the built-in ones, your own, preview, one-call revert, and the limits |
| [playback-schedules.md](playback-schedules.md) | Quiet hours and the stored sleep timer: rules, the six tools, what applies when, and the limits |
| [smart-diagnostics.md](smart-diagnostics.md) | Finding the cause of "no sound" in one call, and the fixes that may run by themselves |
| [guided-room-tuning.md](guided-room-tuning.md) | Guided room tuning: a session that can be resumed, from measurement to a saved cut-only correction, for people and agents |
| [profile-bundles.md](profile-bundles.md) | Profile bundles: moving scenes, DSP snapshots, room profiles and guided-tuning profiles between systems, with validation, dry run, backup and rollback |
| [source-routing.md](source-routing.md) | Source-aware routing rules: which scene, volume limits, play time and cut suit a source at a time of the week, with templates, conflict checks and a dry run |
| [fleet-profiles.md](fleet-profiles.md) | Fleet profiles: a list of several systems, a dry run of which ones a bundle suits, and a log of what was rolled out |
| [audit-report.md](audit-report.md) | Audit report: whether the stored settings respect the safety limits, with private values masked for sharing |
| [target-curves.md](target-curves.md) | Target curves: the built-in ones, your own, and a cut-only EQ plan worked out from a measurement |
| [room-acoustics.md](room-acoustics.md) | Room modes, boundary nulls (SBIR) and placement: predictions from the room size, and what the peaks and dips of a measurement probably are |
| [placement-advisor.md](placement-advisor.md) | Placement advisor: a score for a placement of two speakers and the seat, a search for better ones, and an audit of a plan |
| [coverage-advisor.md](coverage-advisor.md) | Coverage advisor: where aimed speakers can be heard clearly, treble lost off the axis, dead spots, how to turn, tilt, move or delay a speaker, and an audit of a plan |
| [phase-advisor.md](phase-advisor.md) | Phase advisor: whether two channels add up or cancel, polarity, group delay and excess delay through a crossover, and an audit of a plan. `garage-audio phase`, the ops MCP server, Python, and a read-only [dashboard panel](dashboard.md#phase-polarity--crossover-group-delay) |
| [imaging-advisor.md](imaging-advisor.md) | Imaging advisor: early reflections and comb filtering at the seat, how alike the two channels are, and whether a stereo report can be trusted. `garage-audio imaging`, the ops MCP server, or Python |
| [profile-diff-advisor.md](profile-diff-advisor.md) | Profile diff advisor: what is different between two audio profiles, whether the new one protects the speakers less, and in which order a person should make the change. `garage-audio profile-diff` or Python |
| [bom-advisor.md](bom-advisor.md) | BOM advisor: whether the DAC, amplifiers, speakers and cables of a parts list fit together, and whether the list fits the budget with nothing essential left out. Read-only, from Python, from `garage-audio bom`, through the ops MCP tools `bom_check_compatibility`, `bom_budget_plan` and `bom_audit`, or in the [dashboard panel](dashboard.md#hardware-bom-budget--signal-chain-compatibility) |
| [maintenance-advisor.md](maintenance-advisor.md) | Maintenance advisor: whether the sound drifted away from a baseline checkup, with likely causes and an inspection checklist, which maintenance task is due, and an audit of a result. Read-only, Python only |
| [cabling-advisor.md](cabling-advisor.md) | Cabling advisor: whether speaker wire is thick enough and its jacket allowed where it runs, what a long signal cable loses in treble, its hum risk near AC wiring, and an audit of a result. Read-only, Python only |
| [acoustic-history.md](acoustic-history.md) | Acoustic history: keeping measurements, comparing two of them, and reporting drift from a reference |
| [room-decay.md](room-decay.md) | Room decay (RT60, EDT), clarity and echoes: targets per room type, treatment advice with estimated effect, and before/after comparison |
| [treatment-planner.md](treatment-planner.md) | Treatment planner: how much acoustic panels absorb, the size of a bass trap, the RT60 before and after, and an audit of a plan for exits, vents, heat and fire |
| [crossover-advisor.md](crossover-advisor.md) | Crossover advisor: crossover frequencies, polarity and subwoofer delay for the drivers you describe, and a safety audit of a plan |
| [multisub-optimizer.md](multisub-optimizer.md) | Multi-subwoofer optimizer: delay, polarity and cut-only trim for 2 to 4 subs so that the bass is alike at every seat, simulation, and a safety audit of a plan |
| [loudness-planner.md](loudness-planner.md) | Loudness planner: cut-only ISO 226 compensation for quiet listening, an SPL and headroom budget for amplifier and speakers, presets, and a safety audit |
| [zone-sync.md](zone-sync.md) | Zone sync planner: the delay that lines 2 to 16 zones up with the slowest one, from settings or measured offsets, sound through open doorways, and a safety audit of a plan |
| [gain-staging.md](gain-staging.md) | Gain staging planner: whether a DAC overdrives the amplifier, its hiss at the seat, a DAC channel for every speaker driver with tweeter protection, and a safety audit of a plan |
| [amp-matching.md](amp-matching.md) | Amplifier matching: whether an amplifier channel suits the impedance and power of its speakers, the level it reaches, and what the cable loses |
| [dsp-linter.md](dsp-linter.md) | DSP linter: checks a CamillaDSP configuration for boosts, unstable filters and a missing limiter or high-pass, shows the response of every output, and compares two configurations |
| [limiter-advisor.md](limiter-advisor.md) | Limiter advisor: the limiter ceiling and the high-pass filters that protect a speaker driver from heat and excursion, a simulation of one level, and a safety audit of a plan |
| [enclosure-advisor.md](enclosure-advisor.md) | Enclosure advisor: a sealed or ported cabinet from the data sheet of its driver, with port tuning, air velocity, cone excursion and the subsonic filter, a comparison, and a safety audit of a plan. `garage-audio enclosure`, the ops MCP server, or Python |
| [power-grounding-advisor.md](power-grounding-advisor.md) | Power and grounding advisor: whether the gear fits on one mains circuit, the order to switch it on and off, and safe cures for hum. Never lift the safety earth. `garage-audio power`, the ops MCP server, or Python |
| [environment-advisor.md](environment-advisor.md) | Environment advisor: what heat, cold, humidity and dust do to the sound and the equipment, when condensation means "leave it off", and winter against summer. From Python or the ops MCP server |
| [noise-floor-advisor.md](noise-floor-advisor.md) | Noise floor advisor: how loud the shop is, what of the music it masks, and the daily noise dose by the NIOSH limit, with and without hearing protection. `garage-audio noise-floor`, the ops MCP server, or Python |
| [measurement-qa.md](measurement-qa.md) | Measurement QA: whether a microphone calibration file is usable, a sweep is clean and played at or below -12 dBFS, and repeated sweeps agree well enough for PEQ |
| [listening-test-advisor.md](listening-test-advisor.md) | Listening test advisor: match levels by cuts only, plan a blind test (ABX, preference or ABC/HR), and see whether the answers beat chance. From Python or the ops MCP server |
| [guides/mcp.md](guides/mcp.md) | The canonical MCP server and its endpoints, client entries, tokens, every tool, and the two special-case servers |
| [spotify-only-quickstart.md](spotify-only-quickstart.md) | Everyday Spotify listening once an installation is running |
| [agents.md](agents.md) | Agent rules for the MCP server, then the older contract of the dashboard operations |
| [ops-mcp.md](ops-mcp.md) | The host-side ops MCP server: running, configuration, security model, tools |
| [ops-mcp-room-correction.md](ops-mcp-room-correction.md) | Ops MCP: from measurements to bounded corrections |
| [ops-mcp-measurement.md](ops-mcp-measurement.md) | Ops MCP: built-in sweeps, decay and distortion, guided microphone placement, calibration files. The dashboard's [report viewer](dashboard.md#measurement-report-viewer) shows the results |
| [audio-configuration.md](audio-configuration.md) | The declarative DSP configuration: speaker layouts 2.0, 2.1, 2.2 and bi-amp, crossovers, correction limits, protection, and the powered sub on OUT5 |
| [measurement-workflow.md](measurement-workflow.md) | The offline measurement workflow in the dashboard application. Opens with a dated "source update" preamble |

## Recipes

One page per speaker layout, all with the same sections, from the parts to the way back.

| Document | What it is |
|---|---|
| [recipes/README.md](recipes/README.md) | Which recipe fits your speakers, and what to check before the first Play |
| [recipes/stereo-2.0.md](recipes/stereo-2.0.md) | Two full-range speakers. The simplest layout and the best place to start |
| [recipes/sub-2.1.md](recipes/sub-2.1.md) | Two speakers and one powered subwoofer. Not tested on real hardware |
| [recipes/dual-sub-2.2.md](recipes/dual-sub-2.2.md) | Two speakers and two powered subwoofers. Not tested on real hardware |
| [recipes/bi-amp.md](recipes/bi-amp.md) | Two two-way speakers with an amplifier channel per driver. Not tested on real hardware; a mistake can destroy a tweeter |

## Operations

| Document | Class | What it is |
|---|---|---|
| [operations/install.md](operations/install.md) | Guide | Best-effort install procedure for the Docker stack, the only supported deployment. Not verified end to end; marks what is broken or unverified and lists the known gaps |
| [operations/porting.md](operations/porting.md) | Guide | Every host-bound value: the per-install configuration keys with their formats, validators and error messages, and the few values that are fixed in the code |
| [operations/host-config-migration.md](operations/host-config-migration.md) | Guide | For a host that ran the earlier, compiled-in version: the new required boot-configuration keys and what to do **before the next redeploy**, verification and rollback |
| [operations/backup-restore.md](operations/backup-restore.md) | Guide | Backing up rooms, measurements, profiles and host policies, what is not included, and restoring by hand |
| [operations/uninstall.md](operations/uninstall.md) | Guide | Removing the Docker stack by hand, and what to keep for a reinstall. Written from the installers, not run on a real host |
| [audio-recovery.md](audio-recovery.md) | Reference | The lifecycle owner, what recovers, heartbeat tolerance, startup sound risk. The first half is reference; from "Frozen deployment and rollback" onward it is a record of the reference host |
| [audio-boot.md](audio-boot.md) | Reference | The root-owned boot configuration schema and the frozen boot transaction |
| [container-audio.md](container-audio.md) | Reference | Container topology, sockets and volumes. Its opening status lines predate the hardware implementation |
| [dashboard.md](dashboard.md) | Reference | [Using the dashboard](dashboard.md#using-the-dashboard): Now playing, listening presets, A/B compare, measurement report viewer, and the read-only planner panels such as `#placement`, `#treatment`, `#imaging` and `#bom`. Then deployment, access, trusted-LAN mode, rollback |
| [docker-install.md](docker-install.md) | Reference | Packaging and installation gates. Mostly gates and decisions for the reference host, not a step list |
| [docker-rollback.md](docker-rollback.md) | Reference | Rollback contract. Headed "procedure not yet release-verified" |
| [dac-isolation.md](dac-isolation.md) | Reference | Device policy boundary for the legacy, unsupported native generation A. Headed "staged, not installed" |
| [commissioning.md](commissioning.md) | Reference | Attended commissioning steps. Headed "pending real hardware" |
| [spotify.md](spotify.md) | Reference | Notes on Spotify account, consent and upstream documentation |
| [ma-enrollment.md](ma-enrollment.md) | Reference | The human-only Music Assistant enrollment flow in the dashboard |
| [ma-enrollment-deploy.md](ma-enrollment-deploy.md) | Reference | Deploying that enrollment flow on its own |

Three of these files (`audio-boot.md`, `container-audio.md`, `audio-scalar-qualification.md`)
are listed with their sha256 in `config/audio-boot-inputs.json`. Editing or moving them
changes a pinned installer input: regenerate the manifest with
`python3 scripts/gen-audio-boot-inputs.py --write` (CI runs `--check`).

**Docker is the supported stack.** Documents about the native generation A (systemd user
units, `ma_provider/`, `scripts/provision.py`) describe legacy code that is kept for
reference and is not supported; see
[architecture](design/architecture.md#1-two-generations-in-one-tree).

## Tools for operators and contributors

| Script | What it does |
|---|---|
| `scripts/check-host-config` | Read-only check of a boot configuration, device policy and `.env` with the same validators the runtime uses (`garage_audio/host_config.py`). Prints key names and verdicts, never values. `--installed` adds the root ownership and mode checks. See [porting](operations/porting.md#checking-the-configuration) |
| `scripts/gen-audio-boot-inputs.py` | `--check` or `--write` the hash-pinned installer manifest `config/audio-boot-inputs.json`. Deterministic; CI runs `--check` |
| `scripts/check-no-host-values.py` | Rejects the author's host-specific values in tracked files; run `git add -N .` first so new files are scanned |
| `scripts/check-mcp-docs.py` | Checks that [guides/mcp.md](guides/mcp.md) lists every MCP tool in its tool tables and names no unknown one; CI runs it |
| `scripts/run-synthetic-tests` | Runs the standard-library test files, each without network access where possible; `--web` adds the web tests |

## Design and contracts

| Document | What it is |
|---|---|
| [design/architecture.md](design/architecture.md) | Architecture as implemented, and the glossary |
| [../API_CONTRACT.md](../API_CONTRACT.md) | The typed operation contract of the dashboard application |
| [../API_CONTRACT_ROOM.md](../API_CONTRACT_ROOM.md) | Room and listening-profile operations |
| [measurement-jobs.md](measurement-jobs.md) | Executable measurement jobs. Titled "file/null only" |
| [agent-sdk.md](agent-sdk.md) | The on-platform agent: providers, limits, operations and streaming |
| [remote-mcp.md](remote-mcp.md) | Remote MCP connector. Headed "source only, unactivated"; its authentication sections are superseded by the next file |
| [remote-oauth.md](remote-oauth.md) | OAuth resource-server design for the remote connector. Headed "source only, unactivated" |
| [architecture-roadmap.md](architecture-roadmap.md) | Dated review and roadmap for the Docker-first design (October 2026) |
| [publication.md](publication.md) | What the sdist and wheel contain, and capability boundaries |

## Records of the reference installation (historical)

**These are not instructions.** They are dated notes and evidence from the author's host,
kept so that decisions can be traced. Paths, versions and states in them may no longer be
true. Host-specific values in them have been replaced with placeholders.

| Document | What it records |
|---|---|
| [evidence.md](evidence.md) | Phased, self-reported evidence from October 2026 |
| [native-tests.md](native-tests.md) | An isolated native runtime test (legacy generation A) using downloaded distribution packages |
| [umc1820-silent-preparation.md](umc1820-silent-preparation.md) | Staging the UMC1820 without playing anything (2026-10-09) |
| [basic-stereo-readiness.md](basic-stereo-readiness.md) | Preparation for basic stereo listening |
| [audio-scalar-qualification.md](audio-scalar-qualification.md) | A silent real-source qualification run. Hash-pinned, see above |
| [ma-attended-check.md](ma-attended-check.md) | An attended first speaker check through Music Assistant (candidate) |
| [normal-listening.md](normal-listening.md) | The earlier manual-listening design. Its own first line calls it historical |
| [phone-speaker-controls.md](phone-speaker-controls.md) | An earlier dashboard and transport candidate |
| [calibration-video.md](calibration-video.md) | Notes on calibration and local video. Headed "not commissioned" |

## Research

| Document | What it is |
|---|---|
| [active-control-research.md](active-control-research.md) | Synthetic numerical research on multi-channel room control. No measurements, no sound, no integration. Code in `research/` |

## Other documentation in the repository

| Document | What it is |
|---|---|
| [../skills/garage-audio/SKILL.md](../skills/garage-audio/SKILL.md) | Instructions for an agent using the MCP server, including a "missing from Spotify" runbook |
| [../web/README.md](../web/README.md) | Frontend notes |
| [../THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) | Licenses and provenance of bundled components |
| [../vendor/dsp/PROVENANCE.md](../vendor/dsp/PROVENANCE.md) | Provenance of the vendored CamillaDSP binary and sources |
| [../vendor/squeezelite-gain/README.md](../vendor/squeezelite-gain/README.md) | A Squeezelite patch that is not deployed |
| [../CONTRIBUTING.md](../CONTRIBUTING.md), [../SECURITY.md](../SECURITY.md), [../CHANGELOG.md](../CHANGELOG.md), [../CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md) | Project policies |

Example files (placeholders only; no code loads them):

| File | What it is |
|---|---|
| [../.env.example](../.env.example) | Compose and helper-script variables |
| [../config/ops-mcp.example.json](../config/ops-mcp.example.json) | Ops MCP server configuration |
| [../config/mcp-client.example.json](../config/mcp-client.example.json) | MCP client entries for the Garage Audio and ops servers |
| [../config/audio-boot.example.json](../config/audio-boot.example.json) | The root-owned boot configuration, `/etc/garage-audio/audio-boot.json` |
| [../config/audio-device-policy.example.json](../config/audio-device-policy.example.json) | The device policy structure with `<SERIAL>` in place of a serial number |
| `config/system/*.example` | Example systemd units and drop-ins |

## Open questions

These affect how the documentation should be read. They are waiting for the project owner.

1. **How does `garage_audio` become importable in a release?** The base unit runs
   `network-entry.py`; the recovery drop-in replaces that with `audio-lifecycle.py` from a
   release directory whose layout is not documented, and the guard is started as
   `python -m garage_audio.audio_network` with no `WorkingDirectory` or `PYTHONPATH` in
   either unit.
2. **Will images be published?** Three image variables are required and nothing is
   published.
3. **Where does the Soloist receiver binary come from**, at which version and under which
   license?
4. **Minimum Docker and Compose versions**, tested distribution and kernel.
5. **Are the fixed uids and gids 1000 to 1003 negotiable?**
6. **How are the Music Assistant tokens bootstrapped on a fresh host?** Only the
   enrollment flow creates the two token files; the policy-admission script reads its
   token from `/auth-ma`, which only `compose.dashboard-enrollment.yaml` mounts, and
   `audio-boot.md` does not list that overlay. How Music Assistant is onboarded on a fresh
   state directory is not documented either.

These are explained where they bite, in the
[install procedure](operations/install.md#known-gaps).

Resolved: Docker is the supported stack and the native generation A is legacy; the USB
serial, parent interface, carrier MAC, carrier image and install root are configuration
([porting](operations/porting.md), [migration](operations/host-config-migration.md));
`config/audio-boot-inputs.json` is generated by `scripts/gen-audio-boot-inputs.py` and
checked in CI; the owner's base unit has `Restart=no`, so systemd retries only exit 75;
`garage-ma-enrollment-admission.service` is in `config/system/` and is started only when the
boot configuration enables enrollment
([install, step 8](operations/install.md#8-owner-unit-and-drop-ins)).

A planned reorganisation would move the existing flat files into `guides/`, `operations/`,
`design/` and `journal/` directories. It has not been done yet. Moving a hash-pinned file
means updating `FILES` in `scripts/gen-audio-boot-inputs.py` and regenerating
`config/audio-boot-inputs.json` in the same change.
