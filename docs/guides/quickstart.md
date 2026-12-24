# Quickstart: three honest paths

Garage Audio v0.1.0 is one person's working installation published as source. What you can
do with it depends on what you have:

| Path | You need | You get | Time |
|---|---|---|---|
| [1. Look, don't touch](#path-1-look-dont-touch) | Python 3.13, optionally Node 22 | The synthetic tests running on your machine | Minutes |
| [2. Ops MCP](#path-2-the-ops-mcp-server-against-your-own-music-assistant-or-camilladsp) | Python 3.13, a virtual environment, optionally an existing Music Assistant or CamillaDSP | An MCP server your agent can use to inspect, and to do room-correction math | Under an hour |
| [3. Full audio stack](#path-3-the-full-audio-stack-is-a-porting-job) | A Linux amd64 host with root, a USB DAC that a [device policy](../hardware-profiles.md) can describe (only the Behringer UMC1820 is verified on real hardware), root-owned configuration files | A port of the reference installation | Days, not verified by anyone but the author |

**First 5 minutes?** Take [path 1](#path-1-look-dont-touch): clone the repository, then
[try the offline planners](#try-the-offline-planners). That needs only Python 3.13, with no
installation, no audio hardware and no root.

Nothing on this page plays sound, opens an audio device or connects to another machine,
except where a step says so explicitly.

Placeholders used below: `192.0.2.10` (your audio host's LAN address), `<user>@<audio-host>`
(an SSH target), `/srv/garage-audio` (an install root), `<SERIAL>` (a USB serial number).

## First run on a new host

From a checkout, as an ordinary user, with Python 3.13 or newer:

```sh
scripts/install.sh --dry-run            # 1. see what would be written
scripts/install.sh --venv .venv         # 2. install the command, write candidates, check the host
.venv/bin/garage-audio doctor --phase preinstall   # 3. again, after each fix
.venv/bin/garage-audio status           # how far this host is
```

Step 2 asks for the install root, network interface and LAN address (Enter keeps the
default), writes candidates to `./garage-audio-setup`, and installs nothing in `/etc`. It
exits with status 1 if a check failed, for example because Docker is missing; the candidates
are written anyway. Follow each `fix:` line, then read `garage-audio-setup/NEXT-STEPS.md`.
The rest is [path 3](#path-3-the-full-audio-stack-is-a-porting-job).

**No DAC yet? Start with the dashboard.** It uses no sound device:

```sh
.venv/bin/garage-audio init --dashboard-only --lan-ip 192.0.2.10   # use this host's real address
```

This writes `dashboard.env` and prints the commands that build and start the dashboard. You
run them yourself; they need Docker and have not been tried yet. Attach the DAC when you
want sound.

All commands and options: [the `garage-audio` command](cli.md).

## Path 1: look, don't touch

**Prerequisites:** `git`, Python 3.13 or newer (`requires-python = ">=3.13"` in
`pyproject.toml`). No `pip install` is needed for the commands in this section.

```sh
git clone <repository-url> garage-audio
cd garage-audio
```

### Run a few synthetic tests

There is no pytest configuration. Each test is a file you run directly, with the
repository root on `PYTHONPATH`:

```sh
PYTHONPATH=. python3 -B tests/audio_recovery.py
PYTHONPATH=. python3 -B tests/audio_transport_socket.py
PYTHONPATH=. python3 -B tests/audio_capture_failure.py
PYTHONPATH=. python3 -B tests/audio_guard_heartbeat.py
PYTHONPATH=. python3 -B tests/ops_mcp_tools.py
PYTHONPATH=. python3 -B tests/ops_mcp_config.py
PYTHONPATH=. python3 -B tests/ops_mcp_safety.py
PYTHONPATH=. python3 -B tests/ops_mcp_recovery.py
```

Each prints a standard `unittest` summary ending in `OK`. Some tests may be skipped.

`python3 scripts/run-synthetic-tests` runs these eight and the other standard-library files
(`--list` names them)
in one go, each inside a network namespace with no connectivity when `unshare` allows it
(see [CONTRIBUTING.md](../../CONTRIBUTING.md#running-tests-safely)).

`audio_transport_socket.py` runs
`scripts/container-transport` with fake `pipewire` binaries, so it needs a POSIX shell.

### Run the web tests

**Prerequisite:** Node.js. CI uses Node 22.

```sh
node --test web/tests/*.test.js
```

Expected: `fail 0`. A few browser tests are skipped unless you set them up.
`npm test` inside `web/` runs the same thing.

### Do not run the whole `tests/` directory blindly

`tests/` holds more than 200 Python files and a few Playwright `.cjs` files. They are not one suite:

| Kind | Examples | What it needs |
|---|---|---|
| Standard library only | `python3 scripts/run-synthetic-tests --list` names all of them. Among them: the eight above; `ops_mcp_health.py`, `ops_mcp_dsp.py`, `ops_mcp_music.py`, `ops_mcp_room.py`, `audio_device_identity.py`, `audio_device_policy.py`, `hardware_profiles.py`, `host_config_pins.py`, `audio_tuning.py`, `audio_config_protection.py`, `audio_config_hardware_apply.py`, `dsp_model.py`, `dsp_topologies.py`, `dsp_shelves.py`, `measurement_fit_refine.py`, `listening_presets.py`, `worker_guard_faults.py`, `audio_child_spawner.py`, `ops_mcp_worker.py`, `unified_mcp.py` (its MCP SDK part is skipped without the SDK), `capability_registry.py`, `agent_tuning_tools.py`, `agent_layout_tools.py`, `speaker_identify.py`, `agent_harness.py`, `agent_runtime.py`, `agent_guard.py`, `agent_scenarios.py`, `measurement_stimulus.py`, `audio_measure.py`, `ops_mcp_measure_metrics.py`, `dashboard_packaging.py`, `cli_doctor.py`, `cli_init.py`, `version_consistency.py` (its MCP SDK part is skipped without the SDK), `cli_mcp_config.py`, `cli_backup.py`, `cli_support_bundle.py`, `host_status.py`, `carrier_network.py`, `recovery_notify.py`, `packaging_hygiene.py` | Python 3.13 |
| Needs the pinned dependencies | `application.py`, `remote_mcp.py`, `remote_oauth.py`, `mcp_client.py`, most `measurement_*.py` and `room_*.py` | `pip install -r requirements.lock` (see path 2). Not run while writing this page |
| Needs `numpy` | `ops_mcp_measure_engine.py`, `ops_mcp_measure_metrics.py` (listed above too; most of it is skipped without `numpy`), `ops_mcp_measure_safety.py`, `ops_mcp_measure_session.py`, `ops_mcp_measure_calibration.py`, `test_active_control.py` | The `measurement` extra. These passed here with a newer numpy than the pinned 2.2.6 |
| Needs a CamillaDSP binary, Docker, or root | `measurement_camilla.py`, `audio_config_render.py`, `spotify_socket_guard.py`, `policy_namespace.py`, `run_audio_container_file.py`, `audio_container_journey.py` | Varies. Classified by reading, not by running |
| **Live checks against a real audio host** | `audio_network.py`, `run_spotify_protocol.py`, `audio_receiver_metadata.py`, `connect_installed_readback.py`, `spotify_socket_soloist.py`, the seven `*.cjs` browser tests | See below |

The live checks were written against the author's host. They now print a line starting
with `SKIP:` and exit 0 unless specific environment variables are set
(`GARAGE_TEST_HOST`, `GARAGE_TEST_REMOTE_STATE`, `GARAGE_TEST_LAN_IP`, `GARAGE_MA_STATE_DIR`,
`GARAGE_BROWSER_EXECUTABLE`, `GARAGE_REMOTE_ROOT`). **Leave those variables unset** unless
you have ported the stack and read the test first: with them set, some of these files open
SSH connections and run `sudo` on the target. Other files (`audio_network_live.py`,
`audio_boot_live.py`, `native.py`) have "live" or "native" in their purpose and were not
reviewed for this page; do not run them on a machine you care about without reading them.

`python3 -m unittest discover -s tests -p '*.py'` is therefore **not** recommended.

Of the tests, CI runs only the `scripts/run-synthetic-tests` list, the web tests and, with the pinned
dependencies, `numpy` and the vendored CamillaDSP, the five `ops_mcp_measure_*.py` files,
`ops_mcp_http.py`, `unified_mcp.py`, `capability_registry.py`, `application.py`, `audio_public.py`,
`room_integration.py`, `calibration_lifecycle.py`, `calibration_lifecycle_transport.py`,
`measurement_hardware.py`, `version_consistency.py` and `schema_validator_reference.py`. The `python-dependency-tests` job in
`.github/workflows/ci.yml` has the current list.
Everything else in `tests/` is not run in CI.

CI also runs checks that are not tests, among them `python scripts/check-mcp-docs.py`, which
compares the tool tables in [the MCP guide](mcp.md) with the code. The full list is in
[CONTRIBUTING](../../CONTRIBUTING.md#what-ci-checks).

### Try the offline planners

These commands calculate from numbers you give them. They play nothing, apply nothing and need no
audio hardware:

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli room-modes analyze --length 6 --width 4 --height 3
PYTHONPATH=. python3 -B -m garage_audio.cli decay analyze --length 6 --width 4 --height 3
PYTHONPATH=. python3 -B -m garage_audio.cli target show harman-garage
PYTHONPATH=. python3 -B -m garage_audio.cli multisub optimize --preset garage_dual_corners
PYTHONPATH=. python3 -B -m garage_audio.cli loudness plan --preset late_night
PYTHONPATH=. python3 -B -m garage_audio.cli sync plan --preset-demo
PYTHONPATH=. python3 -B -m garage_audio.cli gain-staging analyze --dac-preset consumer_2vrms
PYTHONPATH=. python3 -B -m garage_audio.cli mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

The four from `multisub` to `gain-staging` align [several subwoofers](../multisub-optimizer.md), work out
[cuts for quiet listening and the headroom](../loudness-planner.md),
[line up zones](../zone-sync.md), and check whether
[a DAC overdrives the amplifier](../gain-staging.md). Here they use built-in example values.
The last one checks the levels and noise of a sweep before you tune from it
([measurement QA](../measurement-qa.md)).

The results are estimates, not measurements. `garage-audio` has 18 such offline commands. The
[CLI guide](cli.md#offline-planners-and-records) describes eleven, also for guided tuning, bundles
and routing rules. The other seven have guides of their own: [`limiter`](../limiter-advisor.md),
[`treatment`](../treatment-planner.md), [`lint-dsp`](../dsp-linter.md),
[`coverage`](../coverage-advisor.md), [`imaging`](../imaging-advisor.md),
[`phase`](../phase-advisor.md) and [`profile-diff`](../profile-diff-advisor.md).

Planning a system from the parts up? [From parts list to maintenance](#from-parts-list-to-maintenance)
puts the advisors in order.

### Read the recovery status command

This command is read-only. On a machine without the stack it reports that nothing is there:

```sh
PYTHONPATH=. python3 -B -m garage_audio.audio_recovery status --root /tmp/no-such-directory
```

Expected output: `status root not found: /tmp/no-such-directory`, with exit status 2.

## Path 2: the ops MCP server against your own Music Assistant or CamillaDSP

The ops MCP server (`garage_audio/ops_mcp`) is the one component built to be configured
rather than edited. Every host value is a key in a JSON file or a `GARAGE_OPS_MCP_*`
environment variable. **By default it applies changes directly**, inside fixed speaker-safety
limits. For a first look, switch it to read-only as shown in step 3.

**Be clear about what this gives you.** The tools were written for this project's stack and
are "tested against fakes for CamillaDSP, Music Assistant, `systemctl`, `docker` and
`journalctl`" ([ops-mcp.md](../ops-mcp.md)). Nobody has reported running them against a
second installation. Tools that inspect the supervisor (`get_supervisor_state`,
`get_heartbeat`, `plan_recovery`) will have nothing to read without the
`garage-audio-network` owner. The Music Assistant tools, the room model and the
room-correction proposal tools do not depend on it.

### Step 1: validate the example configuration (no install needed)

```sh
PYTHONPATH=. python3 -B -m garage_audio.ops_mcp \
  --config config/ops-mcp.example.json --check-config
```

Expected: a JSON document describing the effective configuration, beginning with

```json
{
  "source": "config/ops-mcp.example.json",
  "allow_write": true,
  "allow_playback": true,
```

and exit status 0. A missing or invalid file exits with status 2 and one line, for example
`garage-audio-ops-mcp: configuration file cannot be read`. This check works with the
standard library alone; it was run for this page.

### Step 2: install the dependencies to actually serve MCP

Serving the protocol needs the pinned MCP SDK (`mcp==1.30.0` in `requirements.txt`).

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
```

This downloads packages from PyPI and one source archive from GitHub (`camilladsp`, see
`requirements.txt`). `requirements.lock` pins versions but carries no hashes.
**Not verified for this page:** the install was not run here, because this page was written
without network access.

### Step 3: write your configuration

```sh
mkdir -p ~/.config/garage-audio-ops-mcp
cp config/ops-mcp.example.json ~/.config/garage-audio-ops-mcp/config.json
chmod 600 ~/.config/garage-audio-ops-mcp/config.json
```

Edit the copy. The keys that matter for a first read-only run:

| Key | Set it to |
|---|---|
| `allow_write`, `allow_playback`, `allow_measure` | `false` for all three |
| `state_dir` | A directory your user owns with mode 0700, or delete the key to use `$XDG_STATE_HOME/garage-audio-ops-mcp` |
| `music_assistant.url` | Your MA base URL, for example `http://127.0.0.1:8095` |
| `music_assistant.token_file` | Path to a private file holding an MA long-lived token, or remove the key if you have no MA |
| `camilladsp.host`, `camilladsp.port` | Where your CamillaDSP websocket listens, if it is reachable from this machine |
| `measurement.*` | Leave as is. The `<placeholder>` values are only used when `allow_measure` is on |

All keys are described in [ops-mcp.md](../ops-mcp.md#configuration). Unknown keys, wrong
types and out-of-range values stop startup. Then validate again:

```sh
.venv/bin/python -m garage_audio.ops_mcp \
  --config ~/.config/garage-audio-ops-mcp/config.json --check-config
```

### Step 4: point an MCP client at it

A stdio client entry (the form documented in [ops-mcp.md](../ops-mcp.md#running-it)):

```json
{"mcpServers": {"garage-audio-ops": {
  "command": "/absolute/path/to/garage-audio/.venv/bin/python",
  "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/config.json"],
  "cwd": "/absolute/path/to/garage-audio"}}}
```

The outer `mcpServers` wrapper is the convention used by several MCP clients, not something
this repository defines; adapt it to your client.

All tools are listed to the agent even when disabled, and each description starts with
`[read-only]`, `[local state only]`, `[WRITE]`, `[PLAYBACK]`, `[MEASURE]`, `[DELEGATE]` or `[STOP]`.
Good first calls: `get_ops_config`, `get_status`, `diagnose`, `check_music_assistant`,
`ma_list_players`.

### What you can do in read-only mode

* Inspect: `get_status`, `diagnose`, `get_containers`, `get_recent_logs`, `ma_list_players`,
  `ma_get_queue`, `ma_search`, `dsp_get_config`, `dsp_get_filters`, `dsp_get_levels`.
* Describe your room and get mode and placement advice: `room_profile_update`,
  `room_profile_get`, `room_modes`, `measure_plan`.
* Import a REW text export and get a correction proposal without touching any DSP:
  `room_import_measurement`, `room_compare_to_target`, `room_propose_peq`,
  `room_propose_alignment`, `room_preview_yaml`.
  See [ops MCP room correction](../ops-mcp-room-correction.md).
* Plan without storing anything: `target_peq_synthesize`, `crossover_plan_generate`,
  `room_modes_analyze`, `room_sbir_analyze`, `room_decay_analyze`, `room_decay_treatment`,
  `multisub_optimize`, `safe_listening_plan`, `routing_simulate`, `audit_report_generate`.
  See [the ops tools](mcp.md#ops-tools).

The second and third groups write only to `state_dir`.

### Before you turn on any write flag

Read the [security model](../ops-mcp.md#security-model) and
[speaker-protection limits](../ops-mcp.md#speaker-protection-limits) first. `allow_write`
lets an agent restart the supervisor unit and change CamillaDSP. `allow_playback` lets it
start music and change player volume. `allow_measure` lets it play test signals through
your speakers. The measurement engine has been verified only against a simulated room.

For the HTTP transport, the token file rules and the example systemd unit, see
[ops-mcp.md](../ops-mcp.md) and `config/system/garage-audio-ops-mcp.service.example`.

## Path 3: the full audio stack is a porting job

**You cannot install the full stack from published artifacts, and nobody has done it on a
second machine.** The per-install values (install root, DAC, network interface,
carrier MAC, carrier image) are now configuration in root-owned files, but other blockers remain. These
are the concrete ones, each checked in the code:

| Blocker | Where |
|---|---|
| The carrier image must exist locally. It is a local image id or a digest-pinned reference, and the owner refuses to start without it; it never pulls | `/etc/garage-audio/audio-boot.json`: `carrier_image` |
| No images are published. `DASHBOARD_IMAGE`, `AUDIO_IMAGE` and `MA_PATCHED_IMAGE` are required variables with no default | `compose.dashboard.yaml`, `compose.audio.yaml`, `compose.audio-boot.yaml` |
| The Soloist receiver binary is not in the repository, and the boot configuration requires its sha256 | `garage_audio/audio_boot.py`: `receiver_binary_sha256` |
| How `garage_audio` becomes importable for the owner's guard and `audio-lifecycle.py` in a release directory is not settled | [install, step 8](../operations/install.md#8-owner-unit-and-drop-ins) |
| Only if you enable enrollment (`ma_enrollment`): `garage-ma-enrollment-admission.service` must be rendered and installed by hand | [install, step 8](../operations/install.md#8-owner-unit-and-drop-ins) |
| `Dockerfile.audio.cached` and `Dockerfile.dashboard.cached` build from parent images that exist only on the author's host | the first lines of both files |

The per-install values go into `/etc/garage-audio/audio-boot.json` (`install_root`,
`parent_interface`, `carrier_mac`, `carrier_image`) and `/etc/garage-audio/docker-device.json`
(your DAC, written by the device bootstrap). `python3 scripts/check-host-config` validates them without starting
anything; [porting](../operations/porting.md) lists every key, its format and its error
message.

### Which DAC you can use

The hardware path opens exactly one USB DAC: the one described in the root-owned device policy,
`/etc/garage-audio/docker-device.json`. **Another DAC needs no code change.** Six built-in profiles
supply defaults, and a version 2 policy describes any USB DAC with 2 to 32 output channels and a
supported format. Only the UMC1820 has been used on real hardware; the rest is tested with
synthetic devices.

List what is attached. This changes nothing, plays nothing and needs no root:

```sh
python3 scripts/bootstrap-container-audio.py --inspect
```

Then follow [hardware profiles](../hardware-profiles.md). Nothing is detected and used by itself: a
device that does not match the policy is refused. An arm64 host is still not supported.

What still works without the interface: everything in paths 1 and 2, the dashboard image
build (below), and the worker's `file` mode used by the tests.

### What you can build today without hardware

CI builds the dashboard image with this command, tagged `garage-dashboard:ci`
(`.github/workflows/ci.yml`):

```sh
docker build --platform linux/amd64 -f Dockerfile.dashboard -t garage-dashboard:dev .
```

Not run for this page (no Docker available). The build downloads the Python base image and
packages. `Dockerfile.audio` takes the dashboard image as its `BASE_IMAGE` build argument
and `Dockerfile.ma` patches Music Assistant 2.10.5. CI builds both too, the audio image on top
of the dashboard image it has just built, and checks that the audio image's modules import. It
opens no audio device and does not start the stack.

To run the dashboard you also need a private token file and state directories; see
[dashboard.md](../dashboard.md). `scripts/dashboard-stage --deploy` creates the token on the
remote host if it is missing, but that script is the author's release tool and connects
over SSH. For a dashboard on its own, without a DAC, run:

```sh
scripts/install.sh --dashboard-only --lan-ip 192.0.2.10   # use this host's real address
```

It writes `garage-audio-setup/dashboard.env` and prints the commands that build the image,
create the token and start only the dashboard service. It runs none of them. The printed
Docker commands have not been tried yet.

### Generate configuration candidates

`scripts/install.sh` needs only Python 3.13. It writes candidates for the boot
configuration and the environment file into `./garage-audio-setup`, then checks the host. It
uses no root, installs nothing in `/etc` and starts nothing; no DAC is needed. Try it with
`--dry-run` first, and see `scripts/install.sh --help` for the options. Then follow
`NEXT-STEPS.md` in that directory. `--venv DIR` also installs the `garage-audio` command
there. `garage-audio status` shows how far the host is. See [the `garage-audio` command](cli.md).

### If you intend to port it

Read in this order:

1. [Architecture](../design/architecture.md), especially "What is compiled in" and the
   per-install configuration in the same section.
2. [Porting guide](../operations/porting.md), then the
   [install procedure](../operations/install.md), which is best effort and lists what is
   known to be broken on a fresh host.
3. [container-audio.md](../container-audio.md), [audio-boot.md](../audio-boot.md) and
   [audio-recovery.md](../audio-recovery.md) for the design of the reference host.
4. [docker-install.md](../docker-install.md) and [dac-isolation.md](../dac-isolation.md),
   which are records of gates and decisions on the reference host rather than a procedure.

Host prerequisites you will have to satisfy, from the code:

* Linux x86_64 with systemd and root access.
* Docker Engine with a Compose that supports the `!reset` and `!override` YAML tags. The
  minimum version is not stated anywhere in the repository.
* Host tools `docker`, `ip`, `nsenter`, `nft`, `busybox` (for `udhcpc`), `tcpdump` and
  `/usr/bin/python3` ([audio-boot.md](../audio-boot.md)).
* A wired LAN that will give a second DHCP lease to an additional MAC address on the same
  port. Whether Wi-Fi works is not stated; macvlan on Wi-Fi client interfaces commonly does
  not.
* Free uids and gids: 1000 owns Music Assistant and dashboard state; 1001, 1002 and 1003
  are used inside the audio image (`Dockerfile.audio`) and for the device nodes.
* A Music Assistant that is already set up, with its Spotify Connect plugin bound to the
  player `02:00:00:00:21:01`, and the patched image from `Dockerfile.ma`
  (`scripts/audio-lifecycle-policy.py` requires `volume_mode` `spotify_authoritative`).

**Before the first start on real hardware**, read "Startup sound risk" in
[audio-recovery.md](../audio-recovery.md). Starting the owner is hardware mode, and a
retained Spotify session can resume audibly. Turn the amplifier down first.

## Where to go next

### From parts list to maintenance

These read-only advisors follow a build from start to finish. None of them plays or applies anything:

1. **Before you buy:** the [BOM advisor](../bom-advisor.md), from Python, `garage-audio bom`, the ops MCP tools or in the
   [`#bom` panel](../dashboard.md#hardware-bom-budget--signal-chain-compatibility) of the dashboard, checks
   whether the parts fit together and fit the budget
   ([recipe 18](use-cases.md#18-hardware-bom-signal-chain-compatibility--budget-pre-purchase-check)).
2. **Wiring:** the [cabling advisor](../cabling-advisor.md), from Python only, checks the wire gauge, the
   CL2 or CL3 jacket, and RCA against balanced XLR
   ([recipe 17](use-cases.md#17-long-garage-speaker-wire--interconnect-run-check)). Then follow
   [hardware wiring and safety](hardware-wiring-and-safety.md) **before the first power-on**.
3. **DSP:** the dashboard panels for [stereo imaging](../dashboard.md#stereo-imaging-early-reflections--comb-filtering)
   (`#imaging`) and [phase and polarity](../dashboard.md#phase-polarity--crossover-group-delay) (`#phase`).
4. **Maintenance:** the [maintenance advisor](../maintenance-advisor.md), from Python only, compares a
   checkup with your baseline and says which task is due.

### More pages

* [Troubleshooting](troubleshooting.md)
* [Architecture](../design/architecture.md)
* [MCP servers in the README](../../README.md#mcp-servers)
* [All documentation](../README.md)
