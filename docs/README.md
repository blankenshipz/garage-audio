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

The classification follows the project review and a skim of each file's opening lines. The
files were not all read end to end for this index.

## Start here

| Document | Class | What it is |
|---|---|---|
| [../README.md](../README.md) | Guide | Overview, status, requirements, configuration, MCP servers |
| [guides/quickstart.md](guides/quickstart.md) | Guide | Three honest paths: run the tests, use the ops MCP server read-only, port the full stack |
| [guides/troubleshooting.md](guides/troubleshooting.md) | Guide | Symptoms, causes, checks and fixes, and what to put in a bug report |
| [design/architecture.md](design/architecture.md) | Design | How the system is built, with code citations, and a glossary |

## Guides

| Document | What it is |
|---|---|
| [guides/building-your-own-system.md](guides/building-your-own-system.md) | Planning hardware, sources and the path from wiring to DSP |
| [guides/why-not-an-avr.md](guides/why-not-an-avr.md) | Motivation and the tradeoff against a conventional receiver |
| [guides/agent-workflows.md](guides/agent-workflows.md) | What to ask an MCP-connected agent, and what stays with you |
| [guides/measure-improve-verify.md](guides/measure-improve-verify.md) | The intended measurement and correction workflow, with its limits |
| [guides/mcp.md](guides/mcp.md) | Connecting MCP clients to each of the three servers: client entries, token handling, tool lists, safety modes |
| [spotify-only-quickstart.md](spotify-only-quickstart.md) | Everyday Spotify listening once an installation is running |
| [agents.md](agents.md) | The dashboard MCP server: onboarding, tools, errors, authority boundaries |
| [ops-mcp.md](ops-mcp.md) | The operator MCP server: running, configuration, security model, tools |
| [ops-mcp-room-correction.md](ops-mcp-room-correction.md) | Ops MCP: from measurements to bounded corrections |
| [ops-mcp-measurement.md](ops-mcp-measurement.md) | Ops MCP: built-in sweeps, guided microphone placement, calibration files |
| [audio-configuration.md](audio-configuration.md) | The declarative DSP configuration and the powered sub on OUT5 |
| [measurement-workflow.md](measurement-workflow.md) | The offline measurement workflow in the dashboard application. Opens with a dated "source update" preamble |

## Operations

| Document | Class | What it is |
|---|---|---|
| [operations/install.md](operations/install.md) | Guide | Best-effort install procedure for the Docker stack. Not verified end to end; marks what is broken or unverified and lists the known gaps |
| [operations/porting.md](operations/porting.md) | Guide | Every host-bound literal and assumption, where it lives and how to change it |
| [audio-recovery.md](audio-recovery.md) | Reference | The lifecycle owner, what recovers, heartbeat tolerance, startup sound risk. The first half is reference; from "Frozen deployment and rollback" onward it is a record of the reference host |
| [audio-boot.md](audio-boot.md) | Reference | The root-owned boot configuration schema and the frozen boot transaction |
| [container-audio.md](container-audio.md) | Reference | Container topology, sockets and volumes. Its opening status lines predate the hardware implementation |
| [dashboard.md](dashboard.md) | Reference | Dashboard deployment, access, trusted-LAN mode, rollback |
| [docker-install.md](docker-install.md) | Reference | Packaging and installation gates. Mostly gates and decisions for the reference host, not a step list |
| [docker-rollback.md](docker-rollback.md) | Reference | Rollback contract. Headed "procedure not yet release-verified" |
| [dac-isolation.md](dac-isolation.md) | Reference | Device policy boundary for the native generation. Headed "staged, not installed" |
| [commissioning.md](commissioning.md) | Reference | Attended commissioning steps. Headed "pending real hardware" |
| [spotify.md](spotify.md) | Reference | Notes on Spotify account, consent and upstream documentation |
| [ma-enrollment.md](ma-enrollment.md) | Reference | The human-only Music Assistant enrollment flow in the dashboard |
| [ma-enrollment-deploy.md](ma-enrollment-deploy.md) | Reference | Deploying that enrollment flow on its own |

Three of these files (`audio-boot.md`, `container-audio.md`, `audio-scalar-qualification.md`)
are listed with their sha256 in `config/audio-boot-inputs.json`. Editing or moving them
changes a pinned installer input, which is why they have not been reorganised or scrubbed
further.

## Design and contracts

| Document | What it is |
|---|---|
| [design/architecture.md](design/architecture.md) | Architecture as implemented, and the glossary |
| [../API_CONTRACT.md](../API_CONTRACT.md) | The typed operation contract of the dashboard application |
| [../API_CONTRACT_ROOM.md](../API_CONTRACT_ROOM.md) | Room and listening-profile operations |
| [measurement-jobs.md](measurement-jobs.md) | Executable measurement jobs. Titled "file/null only" |
| [agent-sdk.md](agent-sdk.md) | The embedded Agents SDK integration. Build-only; inference is disabled |
| [remote-mcp.md](remote-mcp.md) | Remote read-only MCP connector. Headed "source only, unactivated"; its authentication sections are superseded by the next file |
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
| [native-tests.md](native-tests.md) | An isolated native runtime test using downloaded distribution packages |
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
| [../skills/garage-audio/SKILL.md](../skills/garage-audio/SKILL.md) | Instructions for an agent using the dashboard MCP server, including a "missing from Spotify" runbook |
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
| [../config/mcp-client.example.json](../config/mcp-client.example.json) | MCP client entries for the dashboard and ops servers |
| [../config/audio-boot.example.json](../config/audio-boot.example.json) | The root-owned boot configuration, `/etc/garage-audio/audio-boot.json` |
| [../config/audio-device-policy.example.json](../config/audio-device-policy.example.json) | The device policy structure with `<SERIAL>` in place of a serial number |
| `config/system/*.example` | Example systemd units and drop-ins |

## Open questions

These affect how the documentation should be read. They are waiting for the project owner.

1. **Which generation is supported?** The documentation and recovery tooling target the
   Docker stack; the native units are legacy. The owner has not confirmed whether the
   native generation (the systemd user units, `ma_provider/`, `scripts/provision.py`,
   `config/system/garage-speakers.service`) is still supported or can be removed. The old
   README called the custom Music Assistant bridge the "deployed baseline", while the
   recovery code and the agent skill describe the Docker stack.
2. **How is the owner unit actually started?** The base unit runs `network-entry.py`; the
   recovery drop-in replaces that with `audio-lifecycle.py` from a release directory whose
   layout is not documented.
3. **How is `config/audio-boot-inputs.json` generated?** No generator script exists in the
   repository, and 8 of its 43 hashes do not match the current files.
4. **Will images be published?** Three image variables are required and nothing is
   published.
5. **Is the compiled-in USB serial meant to stay in the source?** It is a deliberate safety
   pin, and it is also what prevents anyone else from using the hardware path.
6. **Is the carrier MAC address meant to be the same for every installation?** Two
   installations on one LAN would collide.
7. **Where does the Soloist receiver binary come from**, at which version and under which
   license?
8. **Minimum Docker and Compose versions**, tested distribution and kernel.
9. **Are the fixed uids and gids 1000 to 1003 negotiable?**
10. **Where is `garage-ma-enrollment-admission.service` defined?** `scripts/audio-lifecycle.py`
    starts that unit in every generation, and no unit file of that name is in the
    repository.
11. **Which restart policy is intended for the owner unit?** The shipped base unit has
    `Restart=on-failure`; the recovery drop-in's comment says `Restart=no` is retained but
    does not set it.
12. **Which Compose overlay mounts `/auth-ma` in the owner-managed stack?** The
    policy-admission script reads its Music Assistant token there; only
    `compose.dashboard-enrollment.yaml` mounts it, and `audio-boot.md` does not list that
    overlay.
13. **How is Music Assistant onboarded on a fresh state directory**, and how are its two
    token files created without the enrollment flow?

Questions 2, 3 and 10 to 13 are explained where they bite, in the
[install procedure](operations/install.md#known-gaps).

A planned reorganisation would move the existing flat files into `guides/`, `operations/`,
`design/` and `journal/` directories. It has not been done, because existing files must not
be moved while some are hash-pinned (question 3).
