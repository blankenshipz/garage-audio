# Contributing to Garage Audio

Thank you for looking. Please read this page before opening a pull request: the project
has a few unusual constraints, and following them saves everyone a round trip.

Garage Audio is one person's working installation published as source (v0.1.0). It drives
real amplifiers and speakers, parts of it run as root, and most of it has been run on
exactly one machine. That shapes what a good contribution looks like:

* **Changes you can verify without hardware are the easiest to accept**: documentation,
  the ops MCP server, the dashboard and its web UI, room and measurement math, the
  [offline planner commands](docs/guides/cli.md#offline-planners-and-records), tests.
* **Changes to the hardware path** (`garage_audio/audio_*.py`, `scripts/audio-lifecycle*.py`,
  `scripts/container-transport`, the Compose files, the systemd units) can only be verified
  by the maintainer on the reference host. Expect slower review, and say exactly what you
  could and could not test.
* **Reports from a second installation are valuable contributions in themselves.** If you
  tried the [install procedure](docs/operations/install.md) or the
  [porting guide](docs/operations/porting.md), an issue saying where it stopped helps more
  than most patches.

By participating you agree to the [code of conduct](CODE_OF_CONDUCT.md). Security problems
go through [SECURITY.md](SECURITY.md), not public issues.

**Reviewing instead of coding?** [Safety invariants](docs/guides/safety-invariants.md) lists every hard limit with the code that
enforces it. [SECURITY.md](SECURITY.md#threat-model-in-brief) has the threat model.

## Quick start

With Python 3.13 and nothing installed, from the clone to a checked change:

```sh
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
python3 scripts/run-synthetic-tests rack_thermal_advisor.py     # one test file
python3 scripts/run-synthetic-tests                             # every standard-library test
node --test web/tests/*.test.js                                 # dashboard tests; needs Node.js and python3
```

Then make your change, run [the checks before every push](#checks-to-run-before-every-push), and open a pull request. No audio
hardware is needed, and none of these commands plays a sound. A good first contribution is a
[read-only advisor](#playbook-a-read-only-advisor-step-by-step).

## Development setup

You need Python 3.13 or newer (`requires-python` in `pyproject.toml`) and, for the web
tests, Node.js (CI uses Node 22).

Nothing needs installing to run the standard-library tests. For the parts that need third-party packages (serving MCP, the dashboard application and
its tests):

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
.venv/bin/pip install 'numpy==2.2.6'      # optional: the measurement extra, same pin as pyproject.toml
```

`requirements.lock` pins versions without hashes, and one dependency (`camilladsp`) is a
source archive from GitHub (`requirements.txt`). Installing the package adds one command,
[`garage-audio`](docs/guides/cli.md); everything else is started with `python -m ...`. The frontend in `web/` is plain ES modules with no build
step and no `npm install`.

## Where things live

| Path | What is there |
|---|---|
| `garage_audio/` | The Python package. `audio_*.py` is the hardware path: supervisor, device worker and observer. The planners and advisors are single modules next to it. `cli.py` is the `garage-audio` command |
| `garage_audio/application.py`, `webserver.py` | The dashboard application and its HTTP server. `agent_harness.py` holds the typed operations of the on-platform agent and the planner operations |
| `garage_audio/mcp_server.py` | The Garage Audio MCP server. Its tools come from `capability_registry.py` and run in `control_bridge.py`. The planner operations are reached through its tool `garage_operation` |
| `garage_audio/ops_mcp/` | The ops MCP server, for the audio host. `tools.py` is the one list of its tools; the `*_ops.py` modules hold handlers |
| `web/` | The dashboard frontend, with tests in `web/tests/` |
| `tests/` | Python tests, one runnable file per topic, next to live checks |
| `scripts/` | Installers, owner entry points and the checks below |
| `docs/` | Documentation; [docs/README.md](docs/README.md) indexes it. `API_CONTRACT.md` in the root describes the operations |

An agent's change to the sound goes from an MCP server through the dashboard to the device worker, the only process that opens
the DAC. The worker checks the safety limits again. A planner never takes that path: it only calculates. The details are in
[architecture](docs/design/architecture.md).

## Running tests safely

**Do not run the whole `tests/` directory.** There is no pytest configuration and no
suite-wide runner on purpose. `tests/` contains ordinary unit tests next to *live checks*
that open SSH connections, run `sudo` on a target host, start Docker containers or drive
a browser against a real dashboard. `python3 -m unittest discover -s tests -p '*.py'` and
`for f in tests/*.py` are both wrong.

### The safe set

```sh
python3 scripts/run-synthetic-tests            # the standard-library test files
python3 scripts/run-synthetic-tests --web      # plus node --test web/tests/*.test.js
python3 scripts/run-synthetic-tests --list     # show the list
python3 scripts/run-synthetic-tests ops_mcp_room.py --verbose   # one file
```

`scripts/run-synthetic-tests` is a standard-library helper. It runs an **explicit list** of
files (never a glob), one process per file, with the repository root on `PYTHONPATH`. When
`unshare -rn` works on your system (Linux with unprivileged user namespaces), each file
runs in its own network namespace with only a loopback interface, so nothing can reach
another machine. Otherwise it says so and runs them directly; `--require-isolation` makes
that an error instead. It also removes the environment variables that switch the live
checks on. CI runs it with `--web --require-isolation`.

Every listed file and the web tests should pass on Linux with nothing installed. Some tests
inside them are skipped when an optional dependency is missing.

### Checks to run before every push

Each takes a few seconds, needs nothing installed and must exit 0:

```sh
python3 scripts/check-no-host-values.py             # no host-specific values of the author
python3 scripts/check-mcp-docs.py                   # docs/guides/mcp.md lists every MCP tool
python3 scripts/gen-audio-boot-inputs.py --check    # the installer manifest matches the tree
python3 -m unittest tests/docs_links.py             # relative links and anchors resolve
```

Then run the safe set above. The first check reads only files that Git knows: run `git add -N .` before it if you have new
files.

### One file by hand

```sh
PYTHONPATH=. python3 -B tests/audio_recovery.py
PYTHONPATH=. python3 -m unittest tests/rack_thermal_advisor.py    # the same with unittest; name the file, never use discover
node --test web/tests/power-panel.test.js
```

If your temporary directory is small or not writable, put `TMPDIR=<directory>` in front of a command.

The web tests compare many panels with the Python modules, so they start `python3`. Without it, those tests are skipped and not
failed: read the number of skipped tests. A few browser tests are always skipped unless you set up a browser.

To isolate a single file yourself:

```sh
unshare -rn sh -c 'ip link set lo up; PYTHONPATH=. exec python3 -B tests/audio_recovery.py'
```

### How schemas are checked

CI has no separate schema step. Ordinary tests check the schemas of the tools and operations:

| Test | What it checks | Runs in |
|---|---|---|
| `tests/schema_validator.py` | The project's own validator, `garage_audio/ops_mcp/schema.py`. `check_schema` refuses a schema with a keyword that `validate` would not enforce | Safe set |
| `tests/tool_surface_contract.py` | No schema of the shared tool registry can express an unsafe request, such as a boost | Safe set |
| `tests/agent_harness*.py` | The operations of the agent harness and their arguments, also against `API_CONTRACT.md` | Safe set |
| `tests/schema_validator_reference.py` | The validator against the `jsonschema` package | CI dependency job; skipped without `jsonschema` |

After changing a schema, run:

```sh
python3 scripts/run-synthetic-tests schema_validator.py tool_surface_contract.py agent_harness.py ops_mcp_tools.py
```

### What needs what

| Kind | Examples | Needs |
|---|---|---|
| Standard library only | everything in `scripts/run-synthetic-tests --list` | Python 3.13 |
| Pinned dependencies | `application.py`, `version_consistency.py` (partly), `remote_mcp.py`, `remote_oauth.py`, `mcp_client.py`, `ops_mcp_http.py`, the MCP SDK part of `unified_mcp.py`, most `measurement_*.py` and `room_*.py` | `pip install -r requirements.lock` |
| `numpy` | `ops_mcp_measure_engine.py`, most of `ops_mcp_measure_metrics.py`, `ops_mcp_measure_safety.py`, `ops_mcp_measure_session.py`, `ops_mcp_measure_calibration.py`, `test_active_control.py` | the `measurement` extra |
| A CamillaDSP binary, Docker or root | `measurement_camilla.py`, `audio_config_render.py`, `spotify_socket_guard.py`, `policy_namespace.py`, `run_audio_container_file.py`, `audio_container_journey.py` | varies; read the file first |
| **Live checks against a real audio host** | `audio_network.py`, `run_spotify_protocol.py`, `audio_receiver_metadata.py`, `connect_installed_readback.py`, `spotify_socket_soloist.py`, the seven `tests/*.cjs` browser tests | an installation, and specific environment variables |
| Not reviewed; treat as live | `audio_network_live.py`, `audio_boot_live.py`, `native.py` | read them before running anything |

The live checks print a line starting with `SKIP:` and exit 0 unless their variables are
set: `GARAGE_TEST_HOST`, `GARAGE_TEST_REMOTE_STATE`, `GARAGE_TEST_LAN_IP`,
`GARAGE_MA_STATE_DIR`, `GARAGE_BROWSER_EXECUTABLE`, `GARAGE_REMOTE_ROOT`. **Keep them
unset** unless you have your own installation and have read the test.

The classification of the last three rows comes from reading, not from running them.

### Where a new test file goes

Every `tests/*.py` file belongs to a group. `tests/test_inventory.py` is part of the safe set and
fails if a file is in none.

| Group | Where it is listed | For |
|---|---|---|
| Synthetic runner | `TESTS` in `scripts/run-synthetic-tests` | tests that need only the standard library and this repository |
| CI dependency job | the `python-dependency-tests` job in `.github/workflows/ci.yml` | synthetic tests that need `numpy`, `PIL`, the MCP SDK or another pinned package |
| `LIVE` | `tests/test_inventory.py` | anything that contacts a host, Docker or a browser |
| `HELPERS` | `tests/test_inventory.py` | files that other tests import or start. A name ending in `_fixture.py` or `_fixtures.py` counts as a helper without being listed |
| `UNREVIEWED` | `tests/test_inventory.py` | older files that nobody has promoted yet. Do not add new files |

A new test normally goes into the runner or the CI job, and then `tests/test_inventory.py` needs
no edit. CI runs the runner with nothing installed, so a test that cannot run without `numpy`,
`PIL` or another pinned package belongs in the CI dependency job, **not** in the runner. A file may
be in both lists if it skips the parts it cannot run.

`jsonschema` alone does not keep a test out of the runner. `garage_audio/application.py` and
`garage_audio/webserver.py` import it, but `tests/agent_runtime.py` installs a small stand-in,
backed by the repository's own validator, when the package is missing. Load that file with
`importlib` **before** the first `garage_audio` import, as `tests/version_consistency.py` and
`tests/trusted_lan.py` do. A child process that imports those modules must load it too; see
`tests/webserver_lifecycle.py`. The stand-in covers only the schema features that the validator
knows, so a test about `jsonschema` behaviour itself belongs in the CI dependency job.

The inventory test reads the two lists and the source text of the tests. It never imports or runs
them. Only top-level `tests/*.py` files are covered, not `tests/fixtures/`, `*.cjs` or `*.sh`. It
also fails if:

* a listed file does not exist, or a name is repeated in or across the lists in
  `tests/test_inventory.py`;
* a `LIVE` or `UNREVIEWED` file is also in the runner or the CI job;
* a file outside `LIVE` names a variable that switches live checks on. A file in the runner or the
  CI job may use such a name as test data, but may not read the variable. That read check is best
  effort; direct reads only: it misses a read through another name or an alias of `os.environ`;
* `UNREVIEWED` has more than `UNREVIEWED_MAX` entries.

It cannot tell whether a test is safe. That still takes a person who reads it.

To promote a file out of `UNREVIEWED`:

1. Read all of it. It must not contact a host, Docker or a browser, or read a live variable.
2. Run it twice, isolated, with the command under [One file by hand](#one-file-by-hand). Use a
   Python with nothing installed for the runner, or the virtual environment for the CI job. Both
   runs must pass and leave `git status` clean.
3. Add it to the runner or the CI job, remove it from `UNREVIEWED`, and lower `UNREVIEWED_MAX` to
   the new length.

The trusted-LAN and dashboard session tests (`trusted_lan.py`, `dashboard_sessions.py`) are in the
runner, so CI runs them. If you change `garage_audio/webserver.py` or the operations in
`garage_audio/application.py`, run both before you push
([command](SECURITY.md#the-dashboard-on-your-lan-is-plain-http)). `trusted_lan.py` binds `0.0.0.0`
on an ephemeral port while it runs, so run it isolated.

### What needs hardware

No test in CI and no test in the safe set opens an audio device. The following cannot be
verified without the reference hardware, and a pull request should not claim otherwise:

* anything that plays through a real DAC, including muted start and unmute;
* device identity admission against a real USB descriptor;
* DHCP, macvlan and firewall behaviour of the carrier namespace on a real LAN;
* Spotify Connect discovery and playback;
* microphone capture, sweeps and any acoustic result.

Never run test signals, sweeps or anything that raises gain on equipment you are not
standing next to.

## What CI checks

`.github/workflows/ci.yml` runs on every push and pull request:

1. `python scripts/check-no-host-values.py` (see the next section).
2. `python scripts/gen-audio-boot-inputs.py --check`: the installer manifest matches the
   tree (see [files you should not edit casually](#files-you-should-not-edit-casually)).
3. `python scripts/check-mcp-docs.py`: the tool tables in `docs/guides/mcp.md` match the MCP
   tools in the code. **Run it after adding, renaming or removing an MCP tool**, and update
   the table ([what it checks](docs/guides/mcp.md#checking-this-page-against-the-code)). No check
   covers the `garage-audio` commands: after changing one, update [its page](docs/guides/cli.md) by hand.
4. `python scripts/publication-check.py`: builds the sdist and wheel twice from a source
   snapshot and compares them.
5. An install of `requirements.lock` plus the built wheel, `pip check`, and
   `scripts/publication-runtime-check.py`.
6. `node --test web/tests/*.test.js` on Node 22.
7. `python scripts/run-synthetic-tests --web --require-isolation`: the safe set, without
   network access.
8. 16 more test files that need the pinned dependencies, `numpy` or the vendored CamillaDSP,
   also isolated. The list is in the `python-dependency-tests` job.
9. A `Dockerfile.dashboard` build, with the same runtime check inside the image.
10. A `Dockerfile.audio` build on top of it, with an import check of its modules, and a
    `Dockerfile.ma` build.

CI does **not** run the rest of `tests/`: other files that need the pinned dependencies, and
those that need Docker, root or a real audio host. It never opens an audio device and has no
linter. Run the safe set yourself before you push.

To run the packaging check locally (needs network for the build backend):

```sh
python -m pip install build==1.2.2.post1
python scripts/publication-check.py --output /absolute/path/outside/the/repository
```

If you add a file at the repository root, add it to `TOP` in
`scripts/publication-check.py` **and** to `MANIFEST.in`, or it will not ship. If you add a
file type under an existing directory, check that the matching `recursive-include` line in
`MANIFEST.in` covers its extension: the check fails when a snapshot input is missing from
the sdist.

## Adding a feature

### Playbook: a read-only advisor, step by step

An advisor answers a question from numbers, such as "does this rack stay cool?". It cannot touch the sound, which makes it the safest way
to add something useful. [Contribute an advisor](docs/guides/contributing-advisors.md) has a small one, complete with its test. The steps:

1. **Write the engine.** One module in `garage_audio/`, standard library only. The same input always gives the same report.
2. **Write the audit.** An `audit_...` function that takes any object, never raises, and works the result out again from its inputs.
   It fails for a flag that is not exactly `false`, for `true` as a number, for NaN and infinity, and for every changed field.
3. **Test both.** Limits, refusals, determinism and tampered results, in `tests/<name>.py`.
4. **Register the test** in `TESTS` of `scripts/run-synthetic-tests`. Otherwise `tests/test_inventory.py` fails.
5. **Write `docs/<name>.md`.** Say what the advisor cannot know.
6. **Open the pull request.** This is a complete contribution.
7. **Connect it later, one place per pull request:** the command line, the agent harness, the ops MCP server, the dashboard. The
   checklists below have the details for each.

These modules are good to copy from. Not every advisor is connected everywhere, and that is fine:

| Advisor | Main functions | Connected to |
|---|---|---|
| `diffuser_advisor.py` | `design_qrd_diffuser`, `design_skyline_diffuser`, `audit_diffuser_plan` | Nothing yet: engine, test and page only, so it shows steps 1 to 6. **Connecting it is a good first task** |
| `rack_thermal_advisor.py` | `evaluate_rack_heat_load`, `plan_cabinet_ventilation`, `audit_rack_thermal_plan` | Command line (`add_rack_thermal`, `run_rack_thermal`) and agent harness (`rack_thermal.*`, `Store._rack_thermal`) |
| `cabling_advisor.py` | `evaluate_speaker_run`, `evaluate_interconnect_run`, `audit_cabling_plan` | Ops MCP: `cabling_speaker_run`, `cabling_interconnect_run` and `cabling_audit`, with handlers in `ops_mcp/maintenance_cabling_ops.py` |
| `treatment_planner.py`, with bass traps | `design_bass_trap`, `plan_room_treatment`, `audit_treatment_plan` | All four: `add_treatment`, `treatment.*`, `ops_mcp/treatment_ops.py` and `web/treatment.js` |

An advisor must not suggest a boost, a level above a ceiling, or the removal of a limiter or a high-pass. If it touches a limit in the
[safety invariants](docs/guides/safety-invariants.md), import the constant or compare it with the original in a test. If it adds a limit,
add a row there.

### What a feature touches

These are the places that a new feature touches. The tests compare several of them with each other, so a forgotten one usually
fails the safe set. Not every feature needs all four parts: start with the advisor, and add the others in separate pull
requests.

### The advisor pattern

An advisor, or planner, calculates a plan from numbers that the caller gives it. Examples in `garage_audio/`: `gain_staging.py`,
`zone_sync.py`, `loudness_planner.py`, `crossover_advisor.py`, `multisub_optimizer.py`, `measurement_qa.py`.

* **Standard library only.** It imports `math`, `json` and the like, and at most helpers of another planner in this package.
* **Deterministic.** The same input gives the same result: no clock, no random numbers, no network.
* **No side effects.** It writes nothing, plays nothing and opens no device. Only the command-line helper `run_action` may read
  an input file; the functions that calculate take values.
* **Refuse, do not guess.** A value that is not finite, out of range or unknown raises the module's own error, a `ValueError`
  with a stable `code`, such as `ZoneSyncError`. (`crossover_advisor.py` raises a plain `ValueError`.)
* **Cut or delay only.** No gain in a plan is above 0 dB.
* **Marked as not applied.** Every report of a new module says `applied: false` and `live_sound_changed: false`. Some older modules
  have only the first, or neither.
* **Strict numbers.** Use `type(value) in (int, float)` and a range check. Python counts `True` as 1, and NaN passes a check that only asks
  whether a value is too high.
* **An audit that does not trust the plan.** `audit_...` accepts any object, also one edited by hand, and works the limits out
  again. An unsafe plan is a result with its violations, not an exception. (`measurement_qa.py` audits measurements, not plans.)
* **Limits are named constants**, so that the MCP schemas, the operations and the tests use the same values.

Modules that keep records, such as `target_curves.py` (custom curves) and `source_routing.py`, are not pure in this sense: they
write to a state directory that the caller names.

### A new advisor

- [ ] `garage_audio/<name>.py`, with the calculation, the audit, an error class with a `code`, and `error_payload`.
- [ ] For a command: `run_<name>` and `add_<name>` in `garage_audio/cli.py`, the call of `add_<name>` in `build_parser`, and the
      exit status in the text at the top of that file. If the input is one JSON object, use the helpers `_run_advisor` and
      `_add_advisor_actions`, as `run_rack_thermal` does. Older commands have `run_action`, `format_report` and `RUNTIME_CODES` in the
      module instead.
- [ ] `tests/<name>.py`: limits, refusals, determinism, and an audit of plans that were tampered with.
- [ ] The test in `TESTS` of `scripts/run-synthetic-tests`.
- [ ] `docs/<name>.md`, and a row in `docs/README.md`. For a command also `docs/guides/cli.md` and the planner table in
      `README.md`.

Example: `garage_audio/measurement_qa.py`, `tests/measurement_qa.py`, `docs/measurement-qa.md`.

### A new ops MCP tool

- [ ] A handler `(ctx, args)` in a `garage_audio/ops_mcp/*_ops.py` module. It translates arguments and errors (`OpsError`) and
      leaves the calculation to the advisor.
- [ ] A `Tool(...)` in `TOOLS` of `garage_audio/ops_mcp/tools.py`, with the lowest access level that fits, a closed schema and a
      description of every argument. A planner is `READ`. Keep the schema flat: a nested value is `{'type': 'object'}`, its description
      names the fields, and the advisor checks them.
- [ ] The name in exactly one domain of `DOMAINS` in `garage_audio/ops_mcp/discovery.py`.
- [ ] `docs/guides/mcp.md`: the tool tables under "Ops tools" **and the counts in their headings**. `scripts/check-mcp-docs.py`
      checks the names, not the counts.
- [ ] `docs/ops-mcp.md`: the row in its tool table, and the number of tools above it. No check covers this page.
- [ ] The number of tools in `README.md`, and the planner table in `docs/agents.md`.
- [ ] `tests/ops_mcp_<name>.py`, in `TESTS`: same result as the advisor, refusals, both modes, registration.

Example: `garage_audio/ops_mcp/measurement_qa_ops.py`, `tests/ops_mcp_measurement_qa.py`.

A tool for the Garage Audio MCP server is something else: it is defined in `garage_audio/capability_registry.py`, runs in
`garage_audio/control_bridge.py`, and is available to the dashboard and the on-platform agent too.

### A new agent harness operation

All of these are in `garage_audio/agent_harness.py`, unless another file is named:

- [ ] The operation in `SCHEMAS`, as `'group.name': (required, optional)`.
- [ ] The type of every argument in `_GROUP_TYPES`, with the limits taken from the constants of the advisor. Keep it flat: `plan` is
      `{'type': 'object'}`, and the advisor checks what is in it.
- [ ] A method of `Store`, and for a new group a branch in `Store.execute`.
- [ ] Error codes of the advisor in `_REFUSALS`, if they need another code than `invalid_request`.
- [ ] A plan goes through `_verified`, which refuses one that boosts or says that it was applied.
- [ ] A section or table row in `API_CONTRACT.md`: arguments, result and errors. The tests compare it with the code.
- [ ] The operation in the planner table in `docs/agents.md`.
- [ ] A test in `TESTS`: `tests/agent_harness_<name>.py`, or cases in `tests/<name>.py`, as `tests/rack_thermal_advisor.py` has.

`garage_audio/application.py` picks the operation up from `SCHEMAS`, and MCP clients reach it through `garage_operation`;
neither needs an edit. Examples: the `rack_thermal.*` operations, and the `gain_staging.*` and `mic_check.*` operations with
`tests/agent_harness_gain_mic_check.py`.

### A new dashboard panel

- [ ] `web/<name>.js`: a plain ES module that exports a panel class with `setAccess` and `refresh`. Put every text into the page
      with `textContent`, never `innerHTML`: names and plans are untrusted.
- [ ] A `<section>` with a stable id in `web/index.html`, and a link to it. `data-docker` hides it on a legacy server.
- [ ] `web/app.js`: the import, the instance, `setAccess`, `refresh`, and the deep link to its id.
- [ ] Its styles in `web/style.css`, also for a narrow screen.
- [ ] `web/tests/<name>-panel.test.js`, which `node --test web/tests/*.test.js` finds by itself. Test hostile names, the locked
      and the view-only state, and the wiring in `app.js`.
- [ ] If the page calculates by itself, a test that compares it with the Python advisor: values, refusals, audits and tampered plans
      ([how](docs/guides/contributing-advisors.md#parity-with-python)).
- [ ] A section in `docs/dashboard.md`, with links from its lists at the top and in "Page layout".

Examples: `web/power.js` with `web/tests/power-panel.test.js`, which runs `garage_audio/power_grounding_advisor.py` and compares, and
`web/sync_gain.js` with `web/tests/sync-gain-panel.test.js`.

## Never commit host-specific values

**The rule: no address, user name, device name, tailnet detail or secret of a real installation in a commit.** That goes for code,
tests, documentation, commit messages and pull requests. Git keeps what you push, also after you delete it.

This repository was scrubbed of the author's user name, home paths, LAN addresses and host
name, and a CI gate keeps it that way:

```sh
python3 scripts/check-no-host-values.py
```

It scans every tracked file (`git ls-files`), so run `git add -N .` first if you want new
files included. It must exit 0. It also matches the author's LAN prefix in regex-escaped
form. Its allowlist is line-scoped and covers only the copyright holder's name on the
lines that state it (license, package metadata, policies, changelog); an unused entry is
reported as stale. Do not add to it to make a failure go away.

The gate only knows the author's values. **Yours are your responsibility.** Before you
commit, check that you are not adding:

* your user name, home directory, host name or LAN addresses;
* a tailnet name, a `100.x.y.z` tailnet address or the name of a device on your tailnet;
* a USB serial number, a MAC address or a network interface name;
* tokens, keys, cookies, `.env` files, anything from `state/` or `secrets/`;
* receipts or logs from a real installation (they contain addresses and settings).

**Tests and examples use synthetic data only.** Do not commit a measurement, a calibration file, a room photo or a profile from
a real installation, not even your own. Make the numbers up, or calculate them in the test.

Use these placeholders instead, consistently:

| For | Write |
|---|---|
| The audio host's LAN address | `192.0.2.10` (documentation); in tests that need a private address, an RFC 1918 fixture such as `192.168.1.10` |
| An SSH target | `<user>@<audio-host>` |
| An install root | `/srv/garage-audio` or `<install-root>` |
| A USB serial number | `<SERIAL>` |
| A host name | `<audio-host>` or "the audio host" |

Per-install values (the USB serial, the parent interface, the carrier MAC, the carrier
image, the install root) are configuration in root-owned files under `/etc/garage-audio/`, never source. Do
not add a default, a fallback or a discovery path for any of them. Refer to them by key
(`identity.serial`, `parent_interface`, `carrier_mac`, `carrier_image`, `install_root`), use the
placeholders `<SERIAL>`, `<PARENT_INTERFACE>`, `<CARRIER_MAC>`, and in tests use clearly
synthetic values such as those in `tests/host_config_pins.py`. Validation lives in one
module, `garage_audio/host_config.py`, shared by the runtime and
`scripts/check-host-config`; change it there, with tests, rather than adding a second
check somewhere else.

If you did commit a secret, replace it at its source first, then clean up. Removing it from the latest commit is not enough.

## Files you should not edit casually

`config/audio-boot-inputs.json` lists the files a root installer trusts, each with its
sha256 (`python3 scripts/gen-audio-boot-inputs.py --check` prints the count). It is generated
by the same script, and CI fails if it does not match the tree. So:

* avoid touching the listed files for cosmetic reasons (three of them are documents:
  `docs/audio-boot.md`, `docs/container-audio.md`, `docs/audio-scalar-qualification.md`);
* **whenever a change touches a listed file, run
  `python3 scripts/gen-audio-boot-inputs.py --write` and commit the regenerated
  manifest in the same change**, then `--check` to confirm. Say in the pull request which
  pinned files changed and why. Never edit the manifest by hand;
* adding or removing a pinned file means editing `FILES` in the generator.

If your change touches a boot-configuration key, the device policy or anything in
`garage_audio/host_config.py`, also run `python3 scripts/check-host-config` against the
example and your own candidate files, and update
[porting](docs/operations/porting.md) and, for a change that an existing host must act
on, [host configuration migration](docs/operations/host-config-migration.md).

The native generation A files (see
[architecture](docs/design/architecture.md#1-two-generations-in-one-tree)) are legacy
and unsupported. Changes to them are accepted only to keep the tree building and the
gates passing.

Also leave alone unless your change is specifically about them: everything under
`vendor/` (checksummed third-party material), `requirements.lock`, and the image digests in
the Dockerfiles and `compose.yaml`.

## Style

There is no linter, formatter or type-checker configuration. Follow the file you are in.

* **Two code styles coexist.** Newer code, such as `garage_audio/ops_mcp/` and most of
  `tests/`, is conventional Python: four-space indents, one statement per line,
  docstrings. Several older core modules and scripts (`garage_audio/audio_boot.py`,
  `audio_recovery.py`, `scripts/audio-lifecycle.py`, among others) are written densely,
  with several statements per line and very long lines. Do not reformat a dense file as
  part of another change: it makes the review of safety-critical code impossible. Write
  new modules in the conventional style.
* **Standard library first.** The ops MCP core, the web server and the host-side owner
  deliberately avoid third-party imports. Do not add a dependency for convenience. A new
  dependency must be pinned in `requirements.txt` and `requirements.lock`.
* **Fail closed.** The hardware path refuses on anything unexpected and never falls back
  to a default device, a default path or a looser permission. Keep that. Do not turn a
  refusal into a warning.
* **Error messages carry no secrets** and, in receipts, no free text from exceptions
  (class names and enumerated codes only). Keep that too.
* **Frontend**: plain ES modules, no framework, no build step, tests with `node --test`.
* **Tests**: `unittest`, one runnable file per topic with an
  `if __name__ == '__main__': unittest.main()` block. A new live check must skip, with a
  `SKIP:` line and exit status 0, unless an explicit environment variable is set. A new
  standard-library test that should be in the safe set must be added to the list in
  `scripts/run-synthetic-tests`.
* **Documentation**: state only what the code does, name the file or symbol, and mark
  anything you did not verify as unverified. Keep sentences short; many readers use
  translation tools. Relative links must resolve.
* **Commit messages**: imperative, with the area first when it helps
  (`ops_mcp: ...`, `recovery: ...`, `docs: ...`), as in the existing history.

## Pull request checklist

Copy this into the description, or use the template that GitHub fills in.

- [ ] The change does one thing, and the description says what and why.
- [ ] `python3 scripts/check-no-host-values.py` exits 0, and I checked the diff for my own
      host values, serials, addresses and tokens.
- [ ] `python3 scripts/check-mcp-docs.py` and `python3 -m unittest tests/docs_links.py` exit 0.
- [ ] `python3 scripts/run-synthetic-tests --web` passes, or I explain what fails and why.
- [ ] I ran the specific test files for the code I touched, and listed them.
- [ ] New behaviour has a test that runs without hardware, or I explain why it cannot.
- [ ] I state plainly what I could **not** verify (hardware, Docker builds, root paths).
- [ ] Documentation is updated, links resolve, and counts or names quoted from code are
      still true.
- [ ] No file listed in `config/audio-boot-inputs.json` changed, or the description says
      which and why and I ran `python3 scripts/gen-audio-boot-inputs.py --write`
      (`--check` exits 0).
- [ ] If I touched per-install configuration, `python3 scripts/check-host-config` passes
      on my candidate files and the porting and migration guides are updated.
- [ ] No new dependency, or it is pinned in both requirements files and justified.
- [ ] Nothing in the change weakens a safety check, widens a permission, adds a restart
      policy to a generation container, or publishes a control socket. If it does, the
      description leads with that.
- [ ] If a hard limit is new or changed, [safety invariants](docs/guides/safety-invariants.md) is updated.
- [ ] `CHANGELOG.md` has an entry under "Unreleased" for anything a user would notice.

## Reporting bugs and asking questions

Use an issue template: bug report, feature request, or install or hardware report. For
anything involving the running stack, the
[troubleshooting guide](docs/guides/troubleshooting.md#what-to-put-in-a-bug-report) lists
what to collect and what to redact. Unanswered design questions that block larger changes
are listed in the [documentation index](docs/README.md#open-questions).

## License

Contributions are accepted under the repository's [MIT license](LICENSE). Material under
`vendor/` keeps its own licenses ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). Do not
add code or binaries whose license you cannot state.
