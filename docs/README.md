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
| [TRY_WITHOUT_HARDWARE.md](TRY_WITHOUT_HARDWARE.md) | Guide | The page's own five-minute path with no hardware: three synthetic rooms run through the real planners and safety checks |
| [GARAGE_AUDIO_SHOWCASE_AND_DEMOS.md](GARAGE_AUDIO_SHOWCASE_AND_DEMOS.md) | Guide | Showcase tour: one command runs five of the real engines on example garages, without hardware |
| [ADOPTION_PLAYBOOK.md](ADOPTION_PLAYBOOK.md) | Guide | Five steps from a fresh checkout to tuned music; the first needs no hardware |
| [FAQ_AND_DECISION_GUIDE.md](FAQ_AND_DECISION_GUIDE.md) | Guide | Short answers to the questions asked before installing, with links to the details |
| [guides/quickstart.md](guides/quickstart.md) | Guide | Three honest paths: run the tests, use the ops MCP server, port the full stack |
| [AGENT_AND_MCP_INTEGRATION_GUIDE.md](AGENT_AND_MCP_INTEGRATION_GUIDE.md) | Guide | Connecting Claude Desktop, Cursor or OpenCode to the ops MCP server, read-only first, with templates to copy and four workflows |
| [guides/cli.md](guides/cli.md) | Guide | The `garage-audio` command: check a host, see its setup mode, write configuration candidates, start with the dashboard alone, back up, collect a support bundle |
| [guides/architecture-and-safety.md](guides/architecture-and-safety.md) | Guide | The stack on one page: its parts, how a request becomes sound, and every speaker-safety limit with where it is enforced |
| [ARCHITECTURE_AND_SAFETY_MODEL.md](ARCHITECTURE_AND_SAFETY_MODEL.md) | Guide | For contributors: why there is no confirmation step, the invariants and the code that enforces each, and how to add an engine, with a preflight script ([`verify_engine_pr.py`](../examples/contributor-kit/verify_engine_pr.py)) that checks the test lists and the three repository checks before a pull request |
| [design/architecture.md](design/architecture.md) | Design | How the system is built, with code citations, and a glossary |

Something is wrong? See [Operate, maintain and troubleshoot](#operate-maintain-and-troubleshoot).

## Guides

Grouped by what you want to do. The advisors named here calculate and report; they do not
change what is playing.

- [Decide whether it fits, and get ideas](#decide-whether-it-fits-and-get-ideas)
- [Choose and buy hardware](#choose-and-buy-hardware)
- [Set up and commission](#set-up-and-commission)
- [Wire, power and protect](#wire-power-and-protect)
- [Measure and tune the room](#measure-and-tune-the-room)
- [Place speakers and treat the room](#place-speakers-and-treat-the-room)
- [Subwoofers, crossovers and enclosures](#subwoofers-crossovers-and-enclosures)
- [Levels, loudness and hearing](#levels-loudness-and-hearing)
- [Zones, outdoors and neighbors](#zones-outdoors-and-neighbors)
- [Sources, streaming and everyday listening](#sources-streaming-and-everyday-listening)
- [Use an AI agent and automate](#use-an-ai-agent-and-automate)
- [Operate, maintain and troubleshoot](#operate-maintain-and-troubleshoot)
- [Extend and contribute](#extend-and-contribute)

### Decide whether it fits, and get ideas

| Document | What it is |
|---|---|
| [guides/open-source-adoption.md](guides/open-source-adoption.md) | Adopting or integrating the project: who it suits, a five-minute sandbox without hardware, connecting an MCP client, the safety guarantees, and how to take part |
| [guides/comparing-garage-audio.md](guides/comparing-garage-audio.md) | Where the project fits next to bare CamillaDSP, REW with a miniDSP, an AVR, a smart speaker or Music Assistant alone |
| [MIGRATION_AND_COMPARISON.md](MIGRATION_AND_COMPARISON.md) | Whether to switch, and how to move from five common setups without buying or rewiring first |
| [MIGRATING_FROM_REW_AND_MINIDSP.md](MIGRATING_FROM_REW_AND_MINIDSP.md) | Taking REW filters or miniDSP 2x4 HD settings along as a cut-only CamillaDSP configuration |
| [MIGRATION_AND_15_MIN_QUICKSTART.md](MIGRATION_AND_15_MIN_QUICKSTART.md) | A 15-minute quickstart, and playbooks for bringing tuning from a miniDSP, REW, AutoEQ or an AVR, with a converter that only cuts. Not played on speakers |
| [guides/why-not-an-avr.md](guides/why-not-an-avr.md) | Motivation and the tradeoff against a conventional receiver |
| [USE_CASES.md](USE_CASES.md) | Stories: real-world garage builds and what each one uses. For copyable task recipes, open the next file |
| [REAL_WORLD_GARAGE_RECIPES.md](REAL_WORLD_GARAGE_RECIPES.md) | Five personas, from weekend woodworker to driveway cookout, each with a CamillaDSP starting point to copy and check |
| [guides/use-cases.md](guides/use-cases.md) | Cookbook: eighteen tasks with commands to copy, what the agent does and what stays with you |
| [REAL_WORLD_CALIBRATION_CASE_STUDIES.md](REAL_WORLD_CALIBRATION_CASE_STUDIES.md) | Four garages and workshops with four typical problems, from diagnosis to a checked plan |
| [CASE_STUDIES_AND_ROOM_BLUEPRINTS.md](CASE_STUDIES_AND_ROOM_BLUEPRINTS.md) | Five example garages, from a townhouse workshop to a $350 retrofit, each with a complete CamillaDSP configuration, prompts for an agent and a [validator](../examples/room-blueprints/validate_blueprints.py). Scenarios, not measured rooms |
| [MULTI_ZONE_WORKSHOP_ARCHITECTURES.md](MULTI_ZONE_WORKSHOP_ARCHITECTURES.md) | Four multi-zone blueprints with signal flow, DAC channel map and budget tiers |
| [COMMUNITY_SHOWCASE_TEMPLATE.md](COMMUNITY_SHOWCASE_TEMPLATE.md) | Share your rig: a template, offline commands to fill it in, a redaction checklist and where to post |

### Choose and buy hardware

| Document | What it is |
|---|---|
| [HARDWARE_BUYERS_GUIDE.md](HARDWARE_BUYERS_GUIDE.md) | Front door for buyers: one compatibility matrix each for computer, USB DAC, microphone and amplifiers |
| [HARDWARE_COMPATIBILITY_AND_BUILDS.md](HARDWARE_COMPATIBILITY_AND_BUILDS.md) | Choosing parts, then four complete DIY builds that the guide itself estimates at about $250 to $2,000 |
| [hardware-compatibility.md](hardware-compatibility.md) | Narrower: what is known about each USB DAC with a built-in profile, and what to check before you buy one |
| [BENCHMARKS_AND_SYSTEM_SIZING.md](BENCHMARKS_AND_SYSTEM_SIZING.md) | Which computer you need: sizing tables, which are mostly estimates, and a benchmark to run on your own |
| [PERFORMANCE_AND_HARDWARE_SIZING.md](PERFORMANCE_AND_HARDWARE_SIZING.md) | Pick a computer class, set its buffers, and see why a Raspberry Pi cannot run the full stack. Estimates, not measurements, with a [sizing kit](../examples/hardware-sizing-kit/README.md) that needs only Python 3.9 |
| [guides/hardware-buying-guide.md](guides/hardware-buying-guide.md) | What to look for and avoid in each class of part, and which check to run before you pay |
| [guides/dac-and-mic-compatibility.md](guides/dac-and-mic-compatibility.md) | Whether an interface works, which microphone you need, and how that becomes a device policy |
| [hardware-profiles.md](hardware-profiles.md) | Using your own USB DAC: built-in hardware profiles, inspecting a device, the version 2 device policy, adding a profile |
| [bom-advisor.md](bom-advisor.md) | BOM advisor: whether the DAC, amplifiers, speakers and cables of a parts list fit together, and whether the list fits the budget with nothing essential left out. Read-only, from Python, from `garage-audio bom`, through the ops MCP tools `bom_check_compatibility`, `bom_budget_plan` and `bom_audit`, or in the [dashboard panel](dashboard.md#hardware-bom-budget--signal-chain-compatibility) |
| [FIRST_WEEKEND_BLUEPRINTS.md](FIRST_WEEKEND_BLUEPRINTS.md) | Five weekend build tiers, each with a parts and safety pre-flight that needs no audio hardware |
| [guides/garage-build-blueprints.md](guides/garage-build-blueprints.md) | Five systems to copy, with safety and thermal headroom checks before buying or wiring |
| [guides/hardware-setups.md](guides/hardware-setups.md) | Four example systems, from a stereo pair to a garage and a patio in step, with parts, signal flow and checks. Example numbers, not measured results |
| [guides/building-your-own-system.md](guides/building-your-own-system.md) | Planning hardware, sources and the path from wiring to DSP |
| [guides/maintenance-and-bom-planning-guide.md](guides/maintenance-and-bom-planning-guide.md) | What a system costs to build and then to keep up, season by season |

### Set up and commission

| Document | What it is |
|---|---|
| [ZERO_TO_CALIBRATED_WALKTHROUGH.md](ZERO_TO_CALIBRATED_WALKTHROUGH.md) | End-to-end first run in seven steps to a calibrated rig with speaker protection; the walkthrough's title puts it at 45 minutes |
| [CALIBRATION_WORKFLOW_PLAYBOOK.md](CALIBRATION_WORKFLOW_PLAYBOOK.md) | From an unopened measurement microphone and USB DAC to a tuned system checked with a blind test, with a dry run on synthetic garages |
| [guides/first-time-setup-checklist.md](guides/first-time-setup-checklist.md) | Tick list from an empty garage to a quiet test tone and a first read-only agent audit |
| [guides/commissioning-runbook.md](guides/commissioning-runbook.md) | Day 0: from wiring with everything off to first sound, first sweep and first week; stop at any failed step |
| [commissioning-suite.md](commissioning-suite.md) | Commissioning suite: judges the evidence you collected through seven gates and prints one certificate, before the first loud playback and after a hardware swap |
| [guides/hardware-wiring-and-safety.md](guides/hardware-wiring-and-safety.md) | Wiring a 2.0, 2.1 or bi-amp system: topologies, cables, grounding, tweeter protection, and a checklist before an amplifier is switched on |
| [guides/dac-channel-mapping-and-routing-guide.md](guides/dac-channel-mapping-and-routing-guide.md) | Writing down which DAC output feeds which amplifier, so a tweeter never gets a woofer signal |
| [audio-configuration.md](audio-configuration.md) | The declarative DSP configuration: speaker layouts 2.0, 2.1, 2.2 and bi-amp, crossovers, correction limits, protection, and the powered sub on OUT5 |
| [guides/starter-dsp-profiles.md](guides/starter-dsp-profiles.md) | Three complete cut-only CamillaDSP configurations with high-pass filters and limiters to copy and adapt |
| [STARTER_KITS_GUIDE.md](STARTER_KITS_GUIDE.md) | Four complete CamillaDSP configurations for typical garage systems, and how to pick, check and adapt one |

### Wire, power and protect

| Document | What it is |
|---|---|
| [SPEAKER_SAFETY_ARCHITECTURE.md](SPEAKER_SAFETY_ARCHITECTURE.md) | Whether to let an agent, a family member or an automation control your amplifiers: the safety design |
| [guides/safety-invariants.md](guides/safety-invariants.md) | The hard limits on one page: the number, the code that enforces it and what happens on a violation |
| [limiter-advisor.md](limiter-advisor.md) | Limiter advisor: the limiter ceiling and the high-pass filters that protect a speaker driver from heat and excursion, a simulation of one level, and a safety audit of a plan |
| [dsp-linter.md](dsp-linter.md) | DSP linter: checks a CamillaDSP configuration for boosts, unstable filters and a missing limiter or high-pass, shows the response of every output, and compares two configurations |
| [guides/camilladsp-safety-linting-guide.md](guides/camilladsp-safety-linting-guide.md) | Walkthrough for catching a sign or zero mistake that CamillaDSP would play without complaint |
| [profile-diff-advisor.md](profile-diff-advisor.md) | Profile diff advisor: what is different between two audio profiles, whether the new one protects the speakers less, and in which order a person should make the change. From Python, `garage-audio profile-diff` or the ops MCP server |
| [guides/dsp-profile-diff-and-change-review-guide.md](guides/dsp-profile-diff-and-change-review-guide.md) | Reviewing a new DSP profile before it replaces the old one |
| [amp-matching.md](amp-matching.md) | Amplifier matching: whether an amplifier channel suits the impedance and power of its speakers, the level it reaches, and what the cable loses |
| [amp-headroom-engine.md](amp-headroom-engine.md) | Amplifier headroom engine: whether an amplifier plays loud enough without clipping, with a cut-only trim and a limiter to review |
| [guides/amp-matching-and-speaker-load.md](guides/amp-matching-and-speaker-load.md) | Choosing an amplifier for passive speakers and keeping voice coils from burning |
| [guides/speaker-impedance-and-amp-load-guide.md](guides/speaker-impedance-and-amp-load-guide.md) | Series and parallel wiring: what load several speakers put on one amplifier channel |
| [cabling-advisor.md](cabling-advisor.md) | Cabling advisor: speaker wire gauge and jacket, treble loss and hum risk of long signal cables, and an audit of a result. Read-only, from Python, `garage-audio cabling`, the ops MCP server or the dashboard |
| [speaker-wire-damping-engine.md](speaker-wire-damping-engine.md) | Speaker wire and damping engine: whether a run is thick enough, and the thinnest gauge that is |
| [passive-crossover-advisor.md](passive-crossover-advisor.md) | Passive crossover advisor: the tweeter protection capacitor and the parts of a passive two-way crossover |
| [passive-crossover-network-engine.md](passive-crossover-network-engine.md) | Passive crossover network engine: a two-way crossover with Zobel network and L-pad, simulated before you buy or solder |
| [guides/passive-crossover-and-cabling-guide.md](guides/passive-crossover-and-cabling-guide.md) | Choosing speaker wire and working out a passive crossover, with a script |
| [guides/constant-voltage-70v-vs-low-impedance-guide.md](guides/constant-voltage-70v-vs-low-impedance-guide.md) | 70 V or ordinary 4 to 16 ohm wiring when one amplifier feeds many speakers over long cable |
| [power-grounding-advisor.md](power-grounding-advisor.md) | Power and grounding advisor: whether the gear fits on one mains circuit, the order to switch it on and off, and safe cures for hum. Never lift the safety earth. `garage-audio power`, the ops MCP server, or Python |
| [guides/power-and-rack-safety.md](guides/power-and-rack-safety.md) | Circuit, grounding, cooling and wiring of a rack in an unconditioned garage |
| [guides/amp-sequencing-and-thump-prevention-guide.md](guides/amp-sequencing-and-thump-prevention-guide.md) | The order to switch gear on and off so that speakers do not thump |
| [rack-thermal-advisor.md](rack-thermal-advisor.md) | Rack thermal advisor: how much heat the devices give off and whether the cabinet gets rid of it |
| [guides/amp-rack-thermal-and-power-guide.md](guides/amp-rack-thermal-and-power-guide.md) | Building an amplifier rack for a dusty garage: heat, filters, fans and breakers |
| [mounting-advisor.md](mounting-advisor.md) | Mounting advisor: loads on wall brackets and ceiling points, and how easily a stand tips over |
| [guides/speaker-mounting-and-vibration-isolation-guide.md](guides/speaker-mounting-and-vibration-isolation-guide.md) | Load and safety factors behind a mount, why drywall anchors fail, and what isolation feet do |
| [guides/speaker-mounting-and-vibration-safety.md](guides/speaker-mounting-and-vibration-safety.md) | How to hang speakers from studs, block or joists and put a subwoofer on pads |

### Measure and tune the room

| Document | What it is |
|---|---|
| [DIY_ACOUSTIC_MEASUREMENT_GUIDE.md](DIY_ACOUSTIC_MEASUREMENT_GUIDE.md) | Beginner's first measurement: why tone controls cannot fix a room, and what a microphone shows |
| [guides/measurement-walkthrough.md](guides/measurement-walkthrough.md) | The whole path from microphone calibration to a cut-only correction with example data, before buying hardware |
| [guides/measure-improve-verify.md](guides/measure-improve-verify.md) | The intended measurement and correction workflow, with its limits |
| [guides/dsp-workflow-end-to-end.md](guides/dsp-workflow-end-to-end.md) | One tuning job from start to finish: placement, microphone check, cut-only EQ, lint, limiter, drift and backup, with commands and output. Synthetic numbers, not measured results |
| [guides/measurement-mic-and-sweep-qa.md](guides/measurement-mic-and-sweep-qa.md) | Trusting a measurement: microphone, calibration file, position, noise, sweep length and when to discard |
| [guides/measurement-mic-calibration-and-sweep-guide.md](guides/measurement-mic-calibration-and-sweep-guide.md) | Commissioning the first sweep through newly wired speakers: calibration file, noise and levels |
| [measurement-qa.md](measurement-qa.md) | Measurement QA: whether a microphone calibration file is usable, a sweep is clean and played at or below -12 dBFS, and repeated sweeps agree well enough for PEQ |
| [sweep-advisor.md](sweep-advisor.md) | Sweep advisor: preparing a measurement so the sweep is loud enough but not harmful |
| [mic-calibration-engine.md](mic-calibration-engine.md) | Microphone calibration engine: whether the calibration file, the SPL reference and the levels of a loopback chain can be trusted |
| [measurement-workflow.md](measurement-workflow.md) | The offline measurement workflow in the dashboard application. Opens with a dated "source update" preamble |
| [ops-mcp-measurement.md](ops-mcp-measurement.md) | Ops MCP: built-in sweeps, decay and distortion, guided microphone placement, calibration files. The dashboard's [report viewer](dashboard.md#measurement-report-viewer) draws a result that you load into it |
| [ops-mcp-room-correction.md](ops-mcp-room-correction.md) | Ops MCP: from measurements to bounded corrections |
| [guided-room-tuning.md](guided-room-tuning.md) | Guided room tuning: a session that can be resumed, from measurement to a saved cut-only correction, for people and agents |
| [target-curves.md](target-curves.md) | Target curves: the built-in ones, your own, and a cut-only EQ plan worked out from a measurement |
| [multi-seat-eq-consensus-engine.md](multi-seat-eq-consensus-engine.md) | Multi-seat EQ consensus engine: one set of cuts for 2 to 8 weighted seats, and what one EQ cannot fix |
| [multi-mic-spatial-averaging-engine.md](multi-mic-spatial-averaging-engine.md) | Multi-mic spatial averaging engine: averages 2 to 12 microphone positions, tells shared room modes from local interference, and cuts only the shared peaks |
| [guides/rew-and-autoeq-interop.md](guides/rew-and-autoeq-interop.md) | Bringing REW or AutoEQ parametric EQ into CamillaDSP without its boosts |
| [acoustic-history.md](acoustic-history.md) | Acoustic history: keeping measurements, comparing two of them, and reporting drift from a reference |
| [guides/abx-listening-tests-and-loudness-matching.md](guides/abx-listening-tests-and-loudness-matching.md) | Blind comparison of two configurations at matched loudness, and how to read the result |
| [BLIND_ABX_CALIBRATION_VERIFICATION.md](BLIND_ABX_CALIBRATION_VERIFICATION.md) | The short path from a finished tweak to a verdict: a blind test with a helper, 16 clips and a scoring script |
| [listening-test-advisor.md](listening-test-advisor.md) | Listening test advisor: match levels by cuts only, plan a blind test (ABX, preference or ABC/HR), and see whether the answers beat chance. From Python, `garage-audio listening-test` or the ops MCP server |

### Place speakers and treat the room

| Document | What it is |
|---|---|
| [room-acoustics.md](room-acoustics.md) | Room modes, boundary nulls (SBIR) and placement: predictions from the room size, and what the peaks and dips of a measurement probably are |
| [guides/room-modes-and-standing-waves-guide.md](guides/room-modes-and-standing-waves-guide.md) | Why one bass note booms and another vanishes, and what to do about it |
| [placement-advisor.md](placement-advisor.md) | Placement advisor: a score for a placement of two speakers and the seat, a search for better ones, and an audit of a plan |
| [guides/speaker-placement-and-imaging-guide.md](guides/speaker-placement-and-imaging-guide.md) | Where to put speakers, subwoofer and seat in a one- or two-car garage |
| [imaging-advisor.md](imaging-advisor.md) | Imaging advisor: early reflections and comb filtering at the seat, how alike the two channels are, and whether a stereo report can be trusted. `garage-audio imaging`, the ops MCP server, or Python |
| [coverage-advisor.md](coverage-advisor.md) | Coverage advisor: where aimed speakers can be heard clearly, treble lost off the axis, dead spots, how to turn, tilt, move or delay a speaker, and an audit of a plan |
| [guides/room-coverage-and-directivity-guide.md](guides/room-coverage-and-directivity-guide.md) | When a dull spot is a speaker pointing the wrong way, not an EQ problem |
| [speaker-directivity-toe-in-engine.md](speaker-directivity-toe-in-engine.md) | Speaker directivity and toe-in engine: beaming, woofer and tweeter crossover match, sidewall and ceiling comb-filter notches, a toe-in recommendation and a cut-only Highshelf for glare. Read-only, from `python3 -m garage_audio.speaker_directivity_toe_in_engine`; an estimate, not a measurement |
| [sbir-reflection-advisor.md](sbir-reflection-advisor.md) | SBIR and reflection advisor: cancellations from the wall behind a speaker, the floor or a workbench |
| [early-reflection-comb-filter-engine.md](early-reflection-comb-filter-engine.md) | Early reflection engine: which surfaces cause comb filtering at your seat, where a panel goes and what to move |
| [baffle-step-boundary-engine.md](baffle-step-boundary-engine.md) | Baffle step and boundary engine: what a nearby wall does to the bass, where to move the speaker, and a cut-only configuration. Its shelf mode works from the cabinet width, the built-in compensation and the placement, and offers at most one cut-only shelf |
| [guides/sbir-and-workbench-reflection-guide.md](guides/sbir-and-workbench-reflection-guide.md) | Fixing a weak kick drum or hollow voices caused by boundary reflections |
| [room-decay.md](room-decay.md) | Room decay (RT60, EDT), clarity and echoes: targets per room type, treatment advice with estimated effect, and before/after comparison |
| [treatment-planner.md](treatment-planner.md) | Treatment planner: how much acoustic panels absorb, the size of a bass trap, the RT60 before and after, and an audit of a plan for exits, vents, heat and fire |
| [bass-trap-advisor.md](bass-trap-advisor.md) | Bass trap advisor: porous corner traps and tuned membrane or slat traps, how low they work, and their fire, fiber, moisture and weight checks. Python only |
| [diffuser-advisor.md](diffuser-advisor.md) | Diffuser advisor: dimensions of homemade diffusers that spread a wall echo |
| [guides/room-treatment-and-diffuser-guide.md](guides/room-treatment-and-diffuser-guide.md) | Where panels and diffusers go in a bare garage, and how many |
| [guides/diy-acoustic-panels.md](guides/diy-acoustic-panels.md) | Building mineral-wool panels, corner bass traps and a wooden diffuser |
| [DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md](DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md) | Four weekend treatment builds as checked plans, with estimated effect and cost |
| [DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md](DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md) | What about $60, $220 or $480 of treatment does for a garage, what EQ can and cannot fix, and a planner script. Estimates, not measurements |
| [speech-clarity-advisor.md](speech-clarity-advisor.md) | Speech clarity advisor: how well speech can be followed in a reverberant, noisy garage |
| [speech-intelligibility-sti-engine.md](speech-intelligibility-sti-engine.md) | Speech intelligibility engine: STI and SII per octave band, whether noise or reverberation is to blame, and a cut-only voice EQ |
| [guides/speech-clarity-and-workshop-pa-guide.md](guides/speech-clarity-and-workshop-pa-guide.md) | Following a podcast, a call or talk radio at the workbench |
| [feedback-margin-advisor.md](feedback-margin-advisor.md) | Feedback margin advisor: how close a microphone and loudspeaker layout is to howling |
| [acoustic-feedback-howl-guard.md](acoustic-feedback-howl-guard.md) | Acoustic feedback and howl guard: gain before feedback, frequencies that may ring, and a protective configuration |
| [guides/workshop-pa-feedback-margin-guide.md](guides/workshop-pa-feedback-margin-guide.md) | Checking that a workshop PA can be loud enough before it howls |

### Subwoofers, crossovers and enclosures

| Document | What it is |
|---|---|
| [crossover-advisor.md](crossover-advisor.md) | Crossover advisor: crossover frequencies, polarity and subwoofer delay for the drivers you describe, and a safety audit of a plan |
| [crossover-designer-engine.md](crossover-designer-engine.md) | Crossover designer engine: from speaker data to a linted CamillaDSP configuration for an active multi-way speaker |
| [guides/active-biamp-guide.md](guides/active-biamp-guide.md) | Open first to **plan** an active two-way speaker: crossover, trims, tweeter capacitor, limiters, channel order, first power-on |
| [guides/active-biamp-crossover-guide.md](guides/active-biamp-crossover-guide.md) | Open next to **check** the CamillaDSP crossover you wrote, before a bare tweeter is connected |
| [active-speaker-biamp-alignment-engine.md](active-speaker-biamp-alignment-engine.md) | Active speaker alignment engine: delays, level pads and polarity for bi-amp and tri-amp from a tape measure and data sheets |
| [biamp-crossover-alignment-engine.md](biamp-crossover-alignment-engine.md) | Bi-amp crossover alignment engine: crossover, delay, level match and vertical lobing for an active two-way speaker, with a mandatory tweeter high-pass and a linted configuration. [Source](../garage_audio/biamp_crossover_alignment_engine.py) |
| [phase-advisor.md](phase-advisor.md) | Phase advisor: whether two channels add up or cancel, polarity, group delay and excess delay through a crossover, and an audit of a plan. `garage-audio phase`, the ops MCP server, Python, and a read-only [dashboard panel](dashboard.md#phase-polarity--crossover-group-delay) |
| [guides/phase-and-crossover-alignment-guide.md](guides/phase-and-crossover-alignment-guide.md) | Why adding a subwoofer can leave less bass, and how to align it |
| [group-delay-advisor.md](group-delay-advisor.md) | Group delay advisor: why a subwoofer can sound slow, and which part of the chain adds the delay |
| [multisub-optimizer.md](multisub-optimizer.md) | The `garage-audio multisub` optimizer: delay, polarity and cut-only trim for 2 to 4 subs, simulation and safety audit. Start with this one |
| [multisub-optimizer-engine.md](multisub-optimizer-engine.md) | Separate engine that models an ideal room from its size and sub positions, and prints a CamillaDSP configuration. Its own command; applies nothing |
| [guides/multi-sub-walkthrough.md](guides/multi-sub-walkthrough.md) | Step by step from one subwoofer to two: place, measure, calculate, protect |
| [guides/multi-sub-array-and-bass-uniformity-guide.md](guides/multi-sub-array-and-bass-uniformity-guide.md) | Where to put two or four subs so that the bass is even across the garage |
| [subwoofer-array-cardioid-engine.md](subwoofer-array-cardioid-engine.md) | Subwoofer array engine: cardioid and end-fire arrays that send less bass backwards, their costs, and a configuration |
| [enclosure-advisor.md](enclosure-advisor.md) | Enclosure advisor: a sealed or ported cabinet from the data sheet of its driver, with port tuning, air velocity, cone excursion and the subsonic filter, a comparison, and a safety audit of a plan. `garage-audio enclosure`, the ops MCP server, or Python |
| [guides/subwoofer-enclosure-and-subsonic-protection.md](guides/subwoofer-enclosure-and-subsonic-protection.md) | Sealed or ported, how to tune the box, and how to keep the cone alive |
| [driver-excursion-advisor.md](driver-excursion-advisor.md) | Driver excursion advisor: cone travel, port noise and voice-coil heat for one driver in one cabinet |
| [subwoofer-excursion-protection-engine.md](subwoofer-excursion-protection-engine.md) | Subwoofer excursion protection engine: cone travel, port air speed and safe power, with a protective configuration |
| [guides/driver-excursion-and-port-chuffing-guide.md](guides/driver-excursion-and-port-chuffing-guide.md) | Finding what gives up first at high level and low frequency, and setting high-pass and limiter |
| [port-velocity-advisor.md](port-velocity-advisor.md) | Port velocity advisor: whether the air speed in a port makes it chuff |
| [thermal-compression-advisor.md](thermal-compression-advisor.md) | Thermal compression advisor: level lost as a voice coil heats up |
| [vibration-advisor.md](vibration-advisor.md) | Vibration advisor: whether isolation mounts under a subwoofer help or make things worse |

### Levels, loudness and hearing

| Document | What it is |
|---|---|
| [gain-staging.md](gain-staging.md) | Gain staging planner: whether a DAC overdrives the amplifier, its hiss at the seat, a DAC channel for every speaker driver with tweeter protection, and a safety audit of a plan |
| [speaker-sensitivity-spl-planner.md](speaker-sensitivity-spl-planner.md) | Speaker sensitivity and SPL planner: how loud a speaker is where you stand, and how much amplifier that takes |
| [guides/gain-staging-and-limiter-guide.md](guides/gain-staging-and-limiter-guide.md) | Setting DAC level, amplifier knob and limiter so nothing clips, hisses or burns |
| [noise-floor-advisor.md](noise-floor-advisor.md) | Noise floor advisor: how loud the shop is, what of the music it masks, and the daily noise dose by the NIOSH limit, with and without hearing protection. `garage-audio noise-floor`, the ops MCP server, or Python |
| [ambient-noise-floor-engine.md](ambient-noise-floor-engine.md) | Ambient noise floor engine: rates background noise and says which parts of the music it masks |
| [guides/noise-floor-and-gain-structure-guide.md](guides/noise-floor-and-gain-structure-guide.md) | Hiss in a silent garage and quiet passages lost to street noise |
| [loudness-planner.md](loudness-planner.md) | Loudness planner: cut-only ISO 226 compensation for quiet listening, an SPL and headroom budget for amplifier and speakers, presets, and a safety audit |
| [loudness-contour-advisor.md](loudness-contour-advisor.md) | Loudness contour advisor: how much bass and treble the ear loses at low volume |
| [equal-loudness-contour-engine.md](equal-loudness-contour-engine.md) | Equal-loudness contour engine: cut-only compensation for quiet listening. The volume ladder follows ISO 226:2023; a separate low-volume mode follows ISO 226:2003, with adjustable strength and deepest cut. Use one, never both |
| [dynamic-range-compressor-engine.md](dynamic-range-compressor-engine.md) | Late-night compressor engine: judges a compressor setting for your program and room, and writes one that only turns down |
| [guides/low-volume-loudness-compensation-guide.md](guides/low-volume-loudness-compensation-guide.md) | Keeping music full late in the evening |
| [hearing-safety-advisor.md](hearing-safety-advisor.md) | Hearing safety advisor: a day of tools and music against NIOSH and OSHA limits |
| [guides/hearing-safety-and-noise-dose-guide.md](guides/hearing-safety-and-noise-dose-guide.md) | Working out your daily dose and what hearing protection changes |
| [listening-fatigue-hearing-engine.md](listening-fatigue-hearing-engine.md) | Python engine: dose budget, causes of listening fatigue, and a protective CamillaDSP configuration it can print |
| [headphone-monitor-advisor.md](headphone-monitor-advisor.md) | Headphone and monitor advisor: output impedance, level and dose for quiet-hours listening |
| [guides/headphone-and-workbench-monitoring.md](guides/headphone-and-workbench-monitoring.md) | Late listening on headphones or workbench monitors within a hearing budget |
| [guides/headphone-monitoring-and-amp-matching-guide.md](guides/headphone-monitoring-and-amp-matching-guide.md) | Whether a headphone socket can drive your headphones, and matching amplifiers |

### Zones, outdoors and neighbors

| Document | What it is |
|---|---|
| [zone-sync.md](zone-sync.md) | Zone sync planner: the delay that lines 2 to 16 zones up with the slowest one, from settings or measured offsets, sound through open doorways, and a safety audit of a plan |
| [MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md](MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md) | Garage, workbench and patio from one multi-channel DAC: three channel maps and a kit that writes checked configurations for a CamillaDSP you run yourself. Designs, not test results |
| [guides/zone-sync-and-garage-climate-guide.md](guides/zone-sync-and-garage-climate-guide.md) | Lining up garage, bench and driveway zones, and allowing for an open door and the seasons |
| [outdoor-zone-advisor.md](outdoor-zone-advisor.md) | Outdoor zone advisor: speakers, long cable and 70 V or 100 V lines for a patio or driveway |
| [guides/outdoor-and-driveway-audio-guide.md](guides/outdoor-and-driveway-audio-guide.md) | Why sound goes thin in the open, and what to do about level and distance on the driveway |
| [guides/outdoor-patio-and-70v-guide.md](guides/outdoor-patio-and-70v-guide.md) | Installing a patio or deck line: 8 ohm or 70 V, taps, protection from bass, water and sun |
| [open-door-advisor.md](open-door-advisor.md) | Open door advisor: level on the driveway and at the neighbors, and amplifier headroom, with the bay door open |
| [isolation-advisor.md](isolation-advisor.md) | Isolation advisor: what the building stops, where it leaks and how loud it may be inside |
| [acoustic-leakage-neighbor-engine.md](acoustic-leakage-neighbor-engine.md) | Acoustic leakage and neighbor engine: predicts the level next door in dBA and dBC, names the weakest part of the building, and prints a cut-only night mode |
| [guides/neighbor-noise-and-open-door.md](guides/neighbor-noise-and-open-door.md) | Turning a property-line limit into an indoor level and trims |

### Sources, streaming and everyday listening

| Document | What it is |
|---|---|
| [spotify-only-quickstart.md](spotify-only-quickstart.md) | Everyday Spotify listening once an installation is running |
| [STREAMING_AND_SOURCE_INTEGRATION.md](STREAMING_AND_SOURCE_INTEGRATION.md) | Every source into the garage: how to connect it, what the project does today, and silent-room checks |
| [guides/source-switching-and-sample-rate-guide.md](guides/source-switching-and-sample-rate-guide.md) | What happens when the source changes: works, silent, clicks or too loud |
| [source-routing.md](source-routing.md) | Source-aware routing rules: which scene, volume limits, play time and cut suit a source at a time of the week, with templates, conflict checks and a dry run |
| [network-audio-advisor.md](network-audio-advisor.md) | Network audio advisor: estimates link speed, Wi-Fi obstacles and buffer size behind stutter |
| [guides/network-audio-and-streaming-guide.md](guides/network-audio-and-streaming-guide.md) | How AirPlay, Spotify Connect, Snapcast and Dante work and how to lay out the network |
| [guides/network-audio-and-wifi-tuning.md](guides/network-audio-and-wifi-tuning.md) | Stopping dropouts in a detached or metal garage: wire, Wi-Fi signal and jitter buffer |
| [guides/bluetooth-airplay-and-latency-guide.md](guides/bluetooth-airplay-and-latency-guide.md) | Latency and codecs: why video lags and instruments are unplayable over wireless |
| [latency-codec-advisor.md](latency-codec-advisor.md) | Latency and codec advisor: the delay from player to ear |
| [guides/av-lipsync-and-codec-latency.md](guides/av-lipsync-and-codec-latency.md) | Lip-sync on a garage TV, and live monitoring through CamillaDSP |
| [sample-rate-advisor.md](sample-rate-advisor.md) | Sample rate advisor: resampling, clock drift, USB bandwidth and word length |
| [dsp-pipeline-budget-engine.md](dsp-pipeline-budget-engine.md) | DSP pipeline budget engine: estimated latency, CPU load and memory of a CamillaDSP configuration, and a safety check |
| [guides/sample-rate-and-clock-sync-guide.md](guides/sample-rate-and-clock-sync-guide.md) | Choosing one sample rate and keeping digital clocks from clicking |
| [analog-input-advisor.md](analog-input-advisor.md) | Analog input advisor: turntable, tape or aux through a USB interface |
| [phono-cartridge-advisor.md](phono-cartridge-advisor.md) | Phono cartridge advisor: load, capacitance, gain and arm match for a cartridge |
| [guides/analog-and-vinyl-setup.md](guides/analog-and-vinyl-setup.md) | Connecting a turntable, tape deck or mixer: preamp, ground, rumble filter, input level |
| [guides/turntable-phono-and-analog-input-guide.md](guides/turntable-phono-and-analog-input-guide.md) | In depth on turntables: millivolt signals, cable capacitance, arm and feedback |
| [listening-scenes.md](listening-scenes.md) | Listening scenes: the built-in ones, your own, preview, one-call revert, and the limits |
| [playback-schedules.md](playback-schedules.md) | Quiet hours and the stored sleep timer: rules, the six tools, what applies when, and the limits |
| [scene-scheduler.md](scene-scheduler.md) | Scene scheduler: one policy file that says which scene and limits apply at a given time. It decides; your bridge acts |

### Use an AI agent and automate

| Document | What it is |
|---|---|
| [AGENT_INTEGRATION_GUIDE.md](AGENT_INTEGRATION_GUIDE.md) | Friendly first connection: pick a route, connect read-only, set up your client |
| [AGENT_AND_MCP_INTEGRATION_GUIDE.md](AGENT_AND_MCP_INTEGRATION_GUIDE.md) | Client templates for Claude Desktop, Cursor and OpenCode, a read-only start, the speaker-safety bounds of each path, and four workflows with prompts to paste. Not tried with the real client applications |
| [AI_AGENT_AND_MCP_QUICKSTART.md](AI_AGENT_AND_MCP_QUICKSTART.md) | About five minutes from an installed host to the first question over the ops MCP server |
| [guides/agent-integration.md](guides/agent-integration.md) | Technical detail: client entries for both MCP servers, raw JSON-RPC, how tools, operations and fixed limits fit together, and four walkthroughs from prompt to report |
| [guides/mcp-client-setup.md](guides/mcp-client-setup.md) | Templates to connect Claude Desktop, Cursor or Claude Code to the ops server, also over SSH |
| [guides/mcp.md](guides/mcp.md) | The canonical MCP server and its endpoints, client entries, tokens, every tool, and the two special-case servers |
| [ops-mcp.md](ops-mcp.md) | The host-side ops MCP server: running, configuration, security model, tools |
| [agents.md](agents.md) | Agent rules for the MCP server, then the older contract of the dashboard operations |
| [agent-tools.md](agent-tools.md) | The shared agent tools: limits, listening presets and A/B compare, speaker alignment, snapshots, other rooms, sleep timer, activity log, speaker layouts |
| [AGENT_MCP_COOKBOOK.md](AGENT_MCP_COOKBOOK.md) | Twelve things people say, the exact tools an agent calls for each, the limits and the outcome |
| [guides/agent-prompt-library.md](guides/agent-prompt-library.md) | Prompts to copy into an MCP-capable agent connected to the ops server |
| [guides/agent-workflows.md](guides/agent-workflows.md) | What to ask an MCP-connected agent, and what stays with you |
| [AGENT_WORKFLOW_EXAMPLES.md](AGENT_WORKFLOW_EXAMPLES.md) | Four complete jobs for an agent as tool-call files that you can check without hardware |
| [AGENT_AUTONOMY_AND_SAFETY_GUIDE.md](AGENT_AUTONOMY_AND_SAFETY_GUIDE.md) | Why safe agent changes apply directly while physical limits (boost, tweeter high-pass, limiter, delay) are blocked or clamped in code, with the [safety kit](../examples/agent-safety-kit/README.md) to check them locally |
| [guides/agent-evaluation.md](guides/agent-evaluation.md) | How the fixed limits are tested against an agent, how to add a scenario, and a checklist for trying a real model |
| [agent-policy-engine.md](agent-policy-engine.md) | Simulator that checks a batch of proposed changes against the hard limits; applies nothing |
| [HOME_AUTOMATION_AND_VOICE_RECIPES.md](HOME_AUTOMATION_AND_VOICE_RECIPES.md) | Scene changes from door, saw, clock or voice assistant |
| [HOME_ASSISTANT_GARAGE_AUTOMATIONS.md](HOME_ASSISTANT_GARAGE_AUTOMATIONS.md) | Four Home Assistant blueprints for the door, a shop tool, quiet hours and an empty room. Not tested in a real Home Assistant |
| [guides/home-assistant-and-webhooks.md](guides/home-assistant-and-webhooks.md) | Home Assistant, REST and MQTT: show state, change scene, stop sound |
| [guides/scenes-and-automation-recipes.md](guides/scenes-and-automation-recipes.md) | Five workshop and listening scenes, quiet-hours rules and ways to automate them |

### Operate, maintain and troubleshoot

Six troubleshooting pages: start with
[the decision tree](TROUBLESHOOTING_DECISION_TREE.md) if you do not know which one you need.

| Document | What it is |
|---|---|
| [TROUBLESHOOTING_DECISION_TREE.md](TROUBLESHOOTING_DECISION_TREE.md) | Pick one of ten symptoms, run read-only checks, apply the first fix that fits |
| [TROUBLESHOOTING_AND_DIAGNOSTICS.md](TROUBLESHOOTING_AND_DIAGNOSTICS.md) | Runbook: find the symptom, run one check, fix the cause; with a diagnostics kit that audits a CamillaDSP configuration without hardware |
| [DIAGNOSTICS_AND_RECOVERY_PLAYBOOK.md](DIAGNOSTICS_AND_RECOVERY_PLAYBOOK.md) | Five failures that garages produce, from symptom to recovery, each with a synthetic example bundle |
| [guides/sound-troubleshooting.md](guides/sound-troubleshooting.md) | For the person in front of the speakers: start from what you hear and follow the steps |
| [guides/troubleshooting.md](guides/troubleshooting.md) | For software problems: symptoms, causes, checks and fixes, and what to put in a bug report |
| [guides/troubleshooting-and-diagnostics.md](guides/troubleshooting-and-diagnostics.md) | For physical garage problems: hum, echo, boom, rattles, hot racks, seasons |
| [smart-diagnostics.md](smart-diagnostics.md) | Two tools for "no sound": one finds the cause and changes nothing, the other applies only known-safe fixes |
| [guides/everyday-operations.md](guides/everyday-operations.md) | What to do after a router restart, a power cut or with the DAC off; reading the status page, disk space, and a DHCP reservation |
| [guides/seasonal-maintenance-and-care.md](guides/seasonal-maintenance-and-care.md) | Care through sawdust, condensation and heat: what to check, how often, when to stay off |
| [maintenance-advisor.md](maintenance-advisor.md) | Maintenance advisor: drift from a baseline checkup, which task is due, and an audit of a result. Read-only, from Python, `garage-audio maintenance` or the ops MCP server |
| [environment-advisor.md](environment-advisor.md) | Environment advisor: what heat, cold, humidity and dust do to the sound and the equipment, when condensation means "leave it off", and winter against summer. From Python, `garage-audio environment` or the ops MCP server |
| [profile-bundles.md](profile-bundles.md) | Profile bundles: moving scenes, DSP snapshots, room profiles and guided-tuning profiles between systems, with validation, dry run, backup and rollback |
| [fleet-profiles.md](fleet-profiles.md) | Fleet profiles: a list of several systems, a dry run of which ones a bundle suits, and a log of what was rolled out |
| [audit-report.md](audit-report.md) | Audit report: whether the stored settings respect the safety limits, with private values masked for sharing |

See also the [operations documents](#operations).

### Extend and contribute

| Document | What it is |
|---|---|
| [CONTRIBUTOR_AND_PLUGIN_GUIDE.md](CONTRIBUTOR_AND_PLUGIN_GUIDE.md) | Where to start contributing without any audio hardware, and how to extend the project |
| [guides/contributing-advisors.md](guides/contributing-advisors.md) | Contributing an advisor: a complete small example with its test, the input and speaker-safety rules, parity between Python and the dashboard, the ops MCP tool, and the checks before a pull request |
| [guides/python-sdk-cookbook.md](guides/python-sdk-cookbook.md) | Calling the planners from your own Python code, with four runnable scripts |
| [guides/architecture-diagrams.md](guides/architecture-diagrams.md) | Four diagrams: sound path, agent access, room correction, failure handling |
| [guides/audio-dsp-glossary.md](guides/audio-dsp-glossary.md) | Plain-language audio and DSP terms, and the numbers the project uses |

## Recipes

One page per speaker layout, all with the same sections, from the parts to the way back.

| Document | What it is |
|---|---|
| [recipes/README.md](recipes/README.md) | Which recipe fits your speakers, and what to check before the first Play |
| [recipes/stereo-2.0.md](recipes/stereo-2.0.md) | Two full-range speakers. The simplest layout and the best place to start |
| [recipes/sub-2.1.md](recipes/sub-2.1.md) | Two speakers and one powered subwoofer. Not tested on real hardware |
| [recipes/dual-sub-2.2.md](recipes/dual-sub-2.2.md) | Two speakers and two powered subwoofers. Not tested on real hardware |
| [recipes/bi-amp.md](recipes/bi-amp.md) | Two two-way speakers with an amplifier channel per driver. Not tested on real hardware; a mistake can destroy a tweeter |

For a CamillaDSP that you run yourself:

| Document | What it is |
|---|---|
| [PRESET_LIBRARY_AND_RECIPES.md](PRESET_LIBRARY_AND_RECIPES.md) | Six CamillaDSP starter presets for 2.0, 2.1 and bi-amp, how to fit one to your DAC, and a [validator](../examples/starter-presets/validate_presets.py) for every edit. Starting points, not tuned systems |

## Example packs

Small scripts, data files and client templates under `examples/`, run or copied from a checkout.
None of them plays a sound of its own; the Home Assistant files can change the scene, lower the
volume, pause and stop playback. Start with [interactive-demos](../examples/interactive-demos/README.md) (a short tour),
[room-calibration-demos](../examples/room-calibration-demos/README.md) (three synthetic rooms)
or [diy-builds](../examples/diy-builds/README.md) (four checked parts lists).

| Topic | Packs |
|---|---|
| Start and try | [quickstart-audit](../examples/quickstart-audit/), [measurements](../examples/measurements/), [python-sdk](../examples/python-sdk/), [commissioning](../examples/commissioning/), [deploy](../examples/deploy/), [interactive-demos](../examples/interactive-demos/README.md), [audio-benchmarks](../examples/audio-benchmarks/README.md), [docker-compose-recipes](../examples/docker-compose-recipes/README.md), [ops-runbook-kit](../examples/ops-runbook-kit/README.md) |
| Hardware and builds | [garage-builds](../examples/garage-builds/), [hardware-profiles](../examples/hardware-profiles/), [maintenance-bom](../examples/maintenance-bom/), [maintenance](../examples/maintenance/), [hardware-bom](../examples/hardware-bom/README.md), [hardware-sizing-kit](../examples/hardware-sizing-kit/README.md) |
| Wiring, power and protection | [amp-matching](../examples/amp-matching/), [impedance-load](../examples/impedance-load/), [cabling-crossover](../examples/cabling-crossover/), [constant-voltage](../examples/constant-voltage/), [dac-routing](../examples/dac-routing/), [rack-power](../examples/rack-power/), [rack-thermal](../examples/rack-thermal/), [amp-sequencing](../examples/amp-sequencing/), [mounting](../examples/mounting/), [mounting-vibration](../examples/mounting-vibration/) |
| DSP configurations | [dsp-profiles](../examples/dsp-profiles/), [dsp-linter](../examples/dsp-linter/), [profile-diff](../examples/profile-diff/), [rew-interop](../examples/rew-interop/), [gain-staging](../examples/gain-staging/), [garage-starter-kits](../examples/garage-starter-kits/README.md), [garage-audio-recipes](../examples/garage-audio-recipes/README.md), [migrating-from-rew-minidsp](../examples/migrating-from-rew-minidsp/README.md), [migration-kit](../examples/migration-kit/README.md), [starter-presets](../examples/starter-presets/README.md), [room-blueprints](../examples/room-blueprints/README.md) |
| Measuring and listening | [mic-calibration](../examples/mic-calibration/), [measurement-qa](../examples/measurement-qa/), [noise-floor](../examples/noise-floor/), [abx-listening](../examples/abx-listening/), [hearing-safety](../examples/hearing-safety/), [loudness-contour](../examples/loudness-contour/), [headphone-monitoring](../examples/headphone-monitoring/), [headphone-workbench](../examples/headphone-workbench/), [calibration-playbooks](../examples/calibration-playbooks/README.md), [abx-listening-tests](../examples/abx-listening-tests/README.md) |
| Room and placement | [room-modes](../examples/room-modes/), [room-treatment](../examples/room-treatment/), [room-coverage](../examples/room-coverage/), [placement-imaging](../examples/placement-imaging/), [sbir-reflections](../examples/sbir-reflections/), [speech-clarity](../examples/speech-clarity/), [feedback-margin](../examples/feedback-margin/), [diy-acoustic-treatments](../examples/diy-acoustic-treatments/README.md), [acoustic-treatment-kit](../examples/acoustic-treatment-kit/README.md) |
| Subwoofers and crossovers | [active-biamp](../examples/active-biamp/), [biamp](../examples/biamp/), [phase-alignment](../examples/phase-alignment/), [multi-sub](../examples/multi-sub/), [subwoofer-box](../examples/subwoofer-box/), [driver-excursion](../examples/driver-excursion/) |
| Zones and neighbors | [outdoor-zone](../examples/outdoor-zone/), [zone-climate](../examples/zone-climate/), [neighbor-noise](../examples/neighbor-noise/), [multi-zone-kit](../examples/multi-zone-kit/README.md) |
| Sources and network | [network-audio](../examples/network-audio/), [latency-codec](../examples/latency-codec/), [sample-rate](../examples/sample-rate/), [source-switching](../examples/source-switching/), [analog-input](../examples/analog-input/), [phono-analog](../examples/phono-analog/) |
| Agents and automation | [mcp-clients](../examples/mcp-clients/), [home-assistant](../examples/home-assistant/), [scenes](../examples/scenes/), [mcp-client-configs](../examples/mcp-client-configs/README.md), [mcp-client-kit](../examples/mcp-client-kit/README.md), [agent-workflows](../examples/agent-workflows/README.md), [home-assistant-automations](../examples/home-assistant-automations/README.md), [agent-safety-kit](../examples/agent-safety-kit/README.md) |
| Troubleshooting | [troubleshooting-bundles](../examples/troubleshooting-bundles/README.md), [diagnostics-kit](../examples/diagnostics-kit/README.md) |

## Operations

| Document | Class | What it is |
|---|---|---|
| [operations/install.md](operations/install.md) | Guide | Best-effort install procedure for the Docker stack, the only supported deployment. Not verified end to end; marks what is broken or unverified and lists the known gaps |
| [SELF_HOSTED_DEPLOYMENT_RECIPES.md](SELF_HOSTED_DEPLOYMENT_RECIPES.md) | Guide | Choosing one of three deployment profiles, checking the host, and upgrading with a way back. No container was started for the recipes |
| [operations/porting.md](operations/porting.md) | Guide | Every host-bound value: the per-install configuration keys with their formats, validators and error messages, and the few values that are fixed in the code |
| [operations/host-config-migration.md](operations/host-config-migration.md) | Guide | For a host that ran the earlier, compiled-in version: the new required boot-configuration keys and what to do **before the next redeploy**, verification and rollback |
| [operations/backup-restore.md](operations/backup-restore.md) | Guide | Backing up rooms, measurements, profiles and host policies, what is not included, and restoring by hand |
| [operations/uninstall.md](operations/uninstall.md) | Guide | Removing the Docker stack by hand, and what to keep for a reinstall. Written from the installers, not run on a real host |
| [DEPLOYMENT_OPERATIONS_RUNBOOK.md](DEPLOYMENT_OPERATIONS_RUNBOOK.md) | Guide | Day-2 checklists for a long-running mini-PC: upgrade with a way back, stopped service, seasons, asking for help |
| [SELF_HOSTING_OPERATIONS_RUNBOOK.md](SELF_HOSTING_OPERATIONS_RUNBOOK.md) | Guide | Release, rollback, security pins and day-2 checks, with a preflight script that audits a deployment bundle. The commands that need root, Docker or a DAC were not run |
| [guides/deployment-and-operations.md](guides/deployment-and-operations.md) | Guide | Running on your own Linux host: pinning the DAC, stop behaviour, upgrades, remote access, quiet checks |
| [LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md) | Guide | Making an Ubuntu or Debian x86_64 audio host, or a Raspberry Pi used as a separate player, quiet, stable and recoverable |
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
