# Changelog

Notable changes to Garage Audio. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions are the ones in
`pyproject.toml` and the Git tags.

This file was first written after 0.1.0 was tagged. The 0.1.0 entry is reconstructed from
the Git history and the three merged pull requests; it summarises rather than lists every
commit.

"Works" in this file means what the code and its synthetic tests do. Only Spotify Connect
stereo playback has been reported working on real hardware, and only on the author's
installation. See the status table in the [README](README.md#status).

## [Unreleased]

Documentation, examples and removal of host-specific values. **No change to the behaviour
of the audio path.** Some scripts and Compose files now require variables that used to
have the author's values as defaults; see "Changed".

### Added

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
  hardware, each in a network namespace without connectivity when `unshare` allows it. Not
  run by CI.
- Package metadata: project URLs, keywords and classifiers in `pyproject.toml`.

### Changed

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
- `scripts/bootstrap-container-audio.py` builds its udev rule from
  `audio_device.IDENTITY`, so the serial number lives in one place. The generated rule is
  byte-identical to the previous one.
- Existing documents: host-specific values replaced with placeholders (`192.0.2.10`,
  `<user>@<audio-host>`, `<install-root>`, `<SERIAL>`). `docs/publication.md` now states
  the current dashboard MCP surface (40 tools, 5 resources, 1 prompt).
- `.env.example` documents every variable above, plus the commented variables of the boot
  and enrollment overlays.
- `scripts/publication-check.py` and `MANIFEST.in` include the four new root-level
  community files and Markdown under `.github/`.

### Known issues

Unchanged from 0.1.0 and now documented in the
[install procedure](docs/operations/install.md#known-gaps):

- The full stack cannot be installed on another machine without source edits: the USB
  serial, the macvlan parent interface, the carrier image id and the required
  `ma_settings` path are literals in the source.
- `config/audio-boot-inputs.json` is stale (8 of 43 hashes), so
  `scripts/install-audio-network.py` refuses the tree, and that installer does not copy
  every module the current code imports.
- `scripts/audio-lifecycle.py` starts a systemd unit,
  `garage-ma-enrollment-admission.service`, that is not in the repository.
- No images are published. CI does not run the Python tests and does not build
  `Dockerfile.audio` or `Dockerfile.ma`.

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
