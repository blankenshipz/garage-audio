# Contributor and extension guide

Welcome. You can make a useful change to Garage Audio **without a DAC, an amplifier or a speaker**: most of the project is calculation,
documentation and tests, and those run on any computer with Python 3.13. This page takes you from a fork to a green pull request, shows you
the code, and explains how to add an advisor that keeps the speakers safe.

| You want to | Go to |
|---|---|
| Send a first change today | [From fork to green pull request](#from-fork-to-green-pull-request) |
| Find your way in the code | [A tour of the code](#a-tour-of-the-code) |
| Know what must never change | [The safety rules](#the-safety-rules) |
| Add an advisor, a command or an MCP tool | [Add an advisor, step by step](#add-an-advisor-step-by-step) |
| Understand a failing check | [What each check does](#what-each-check-does) |
| Find something to work on | [Pick a first contribution](#pick-a-first-contribution) |

**What "plugin" means here.** There is no plugin loader, no entry point and no directory that is scanned for extensions. You extend the
project with a module in this repository, reviewed and tested like the rest. That is on purpose: code that can reach the speakers should not
arrive unseen.

**Status.** Garage Audio has run on one installation. Only stereo playback from Spotify Connect is reported to work on real hardware; the
rest is tested in software only ([status](../README.md#status)). So a report from a second system is worth as much as a patch.

This page is enough for a first pull request. [CONTRIBUTING.md](../CONTRIBUTING.md) has every rule and is the authority where the two differ.

## From fork to green pull request

A small change, such as a corrected page or a new test case, fits into an hour. Most of that is reading and waiting for tests.

### What you need

| Tool | For | Needed? |
|---|---|---|
| Git | Everything | Yes |
| Python **3.13 or newer** | All Python tests and checks | Yes |
| Node.js (CI uses 22) | The dashboard tests | If you run the web tests, which CI does |
| Installed packages | Serving MCP, the dashboard | [Not for a first change](#what-needs-installing) |

### 1. Fork, clone and test

Fork [the repository](https://github.com/blankenshipz/garage-audio) on GitHub, then:

```sh
git clone https://github.com/<your-account>/garage-audio
cd garage-audio
git remote add upstream https://github.com/blankenshipz/garage-audio
python3 scripts/run-synthetic-tests rack_thermal_advisor.py
```

The last line should end with `1 passed, 0 failed`. You are ready: nothing was installed and no sound was played.

> **Never run all of `tests/`**, with a glob or with `unittest discover`. Some files there are live checks that contact a real audio host.
> `scripts/run-synthetic-tests` has an explicit list of the safe ones ([why](../CONTRIBUTING.md#running-tests-safely)).

### 2. Branch and change

```sh
git switch -c docs/fix-port-tuning-example
```

Do one thing per pull request. Follow the style of the file that you are in; there is no linter or formatter. For anything large, or
anything that touches a safety limit, [open an issue](https://github.com/blankenshipz/garage-audio/issues) first.

### 3. Run the checks

Each takes seconds, needs nothing installed and must exit with 0:

```sh
git add -N .                                        # so that the next check sees new files
python3 scripts/check-no-host-values.py             # no host-specific values
python3 scripts/check-mcp-docs.py                   # the MCP guide lists every tool
python3 scripts/gen-audio-boot-inputs.py --check    # the installer manifest matches the tree
python3 -m unittest tests/docs_links.py             # links and anchors resolve
```

Then the tests. Run those of your change while you work, and all of them once before you push:

```sh
python3 scripts/run-synthetic-tests limiter_advisor.py test_inventory.py    # the files you name
python3 scripts/run-synthetic-tests                                         # all standard-library tests
node --test web/tests/*.test.js                                             # the dashboard
```

The full run starts one process per file and can take ten minutes or more. `python3 scripts/run-synthetic-tests --web` does both, as CI
does. If the temporary directory is small or not writable, put `TMPDIR=<directory>` in front of a command.

### 4. Commit, push and open the pull request

```sh
git add docs/enclosure-advisor.md                   # name the files you changed
git commit -m "docs: correct the port tuning example"
git push -u origin docs/fix-port-tuning-example
```

Open a [pull request](https://github.com/blankenshipz/garage-audio/pulls) against `main`. The
[template](../.github/PULL_REQUEST_TEMPLATE.md) asks four things:

1. **What and why**, in one or two sentences.
2. **How you verified it:** the commands and what they printed.
3. **What you could not verify**, such as hardware or Docker. An honest gap is fine; a hidden one is not.
4. **Which safety rules still hold.** If you cannot tick a box, say so at the top.

A change that a user would notice also needs an entry under "Unreleased" in [CHANGELOG.md](../CHANGELOG.md).

### 5. What CI runs

[`ci.yml`](../.github/workflows/ci.yml) runs on every push and pull request. GitHub may hold the first run of a new contributor until a
maintainer approves it.

| Job | What it does | Can you run it locally? |
|---|---|---|
| `publication` | The three scripts from step 3, reproducible packages, an install of the wheel, the web tests | The scripts and web tests: yes. The packaging check needs the network |
| `python-tests` | `run-synthetic-tests --web --require-isolation`: every file without network access | Yes, on Linux with unprivileged user namespaces |
| `python-dependency-tests` | Tests that need the pinned packages, `numpy` or CamillaDSP | [Partly](#what-needs-installing) |
| `dashboard-image`, `audio-images` | Build the Docker images and check that their modules import | With Docker |

No job opens an audio device, so **green means "the software agrees with its tests", not "it sounds right"**.

## A tour of the code

| Path | What is there |
|---|---|
| [`garage_audio/`](../garage_audio/) | The Python package: core, advisors, command line and dashboard server |
| [`garage_audio/ops_mcp/`](../garage_audio/ops_mcp/) | The ops MCP server, a package inside `garage_audio/` |
| [`web/`](../web/) | The dashboard: plain ES modules, no framework, no build step, no `npm install` |
| [`tests/`](../tests/) | Python tests, one runnable file per topic, **next to live checks**. The dashboard tests are in `web/tests/` |
| [`scripts/`](../scripts/) | Checks, generators, installers and service entry points |
| [`examples/`](../examples/) | Small programs with their own tests, starter DSP profiles, blueprints of garages and hardware |
| [`config/`](../config/) | Hardware profiles, systemd units, policies and the installer manifest |
| [`docs/`](README.md) | Guides, references and dated records. The [index](README.md) says which is which |

### Inside `garage_audio/`

| Part | Files | What to know |
|---|---|---|
| **Hardware path** | `audio_*.py` | `audio_container.py` is the device worker, the only process that opens the DAC. `audio_config.py` validates and compiles the DSP configuration, `audio_device.py` checks the finished one, `audio_measure.py` bounds test signals. Only the maintainer can verify this on hardware, so review is slower |
| **Advisors and planners** | `*_advisor.py`, `dsp_linter.py`, `gain_staging.py`, `treatment_planner.py` and others | They calculate from the values they are given, and return a report. **The best place to start** |
| **Command line** | `cli.py` | The [`garage-audio`](guides/cli.md) command |
| **Dashboard** | `application.py`, `webserver.py` | The application and its HTTP server |
| **Agent operations** | `agent_harness.py` | Typed operations for agents, also reached through the MCP tool `garage_operation` |
| **Garage Audio MCP** | `mcp_server.py`, `capability_registry.py`, `control_bridge.py` | Tools that control the live system, inside the fixed limits |

### Inside `garage_audio/ops_mcp/`

| File | Role |
|---|---|
| `tools.py` | `TOOLS`, the one list of tools: name, access level, description, schema, handler |
| `*_ops.py` | Handlers. They translate arguments and errors, and leave the calculation to an advisor |
| `discovery.py` | `DOMAINS`: every tool belongs to exactly one |
| `schema.py` | A small JSON Schema validator from the standard library |
| `safety.py` | The hard limits of this server for writes to a CamillaDSP of your own |
| `transport.py` | The MCP protocol. The only part that needs the MCP SDK |

### How a change reaches the speakers

```text
agent or person -> MCP server or dashboard -> device worker (checks again) -> CamillaDSP -> DAC
advisor         -> a report, and nothing else
```

An advisor never takes the first path. That is why it is safe to add one without hardware. More:
[architecture and speaker safety](guides/architecture-and-safety.md) and the [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

### What needs installing

| Needs | Which parts |
|---|---|
| **Nothing** (standard library) | The advisors, the command line, the tools and handlers of the ops MCP server (without measuring) and everything in `run-synthetic-tests --list` |
| **Pinned packages**, `requirements.lock` | Serving MCP, the dashboard (`application.py`, `webserver.py`), the remote connector, the device worker |
| **`numpy`**, the `measurement` extra | The measurement engine of the ops MCP server (`measure_math.py`) |
| **Docker, root or a real host** | The full audio stack |

For the second and third row:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
.venv/bin/pip install 'numpy==2.2.6'
```

Do not add a dependency for convenience. A new one must be justified and pinned in both requirements files.

## The safety rules

These hold for every change, and the pull request template asks about each one. If your code touches a limit, **import the constant** or
compare it with the original in a test. Do not type the number again.

| Rule | Limit | Constant or code |
|---|---|---|
| **EQ only cuts** | Gains -12 to 0 dB, trims -24 to 0 dB | `EQ_LIMITS`, `SHELF_LIMITS`, `ALIGNMENT_LIMITS` in `audio_config.py` |
| **Limiter last on every output** | -12.0 to -0.1 dBFS, no "off" | `LIMITER_DB`, `_protected` in `audio_device.py` |
| **Measurement ceiling** | At most -12 dBFS | `HARD_CAP_DBFS` in `audio_measure.py` |
| **Speaker-identify tones** | At most -20 dBFS | `IDENTIFY_MAX_DBFS` in `audio_measure.py` |
| **Tweeter high-pass in a bi-amp system** | 800 Hz or higher, required | `TWEETER_HIGHPASS_MIN_HZ` in `audio_config.py`, `TWEETER_FLOOR_HZ` in `audio_device.py` |
| **No negative delay** | 0 to 20 ms per speaker or sub on the live system | `ALIGNMENT_LIMITS['delay_ms']` in `audio_config.py` |
| **Ported sub needs a subsonic high-pass** | The linter fails a corner below 0.65 times the port tuning | `SUBSONIC_SHARE` in `dsp_linter.py`. **The device worker does not know about ports**, so advisors must say it |
| **4-hour play cap** | 14400 seconds for each playback; a pause does not extend it | `MAX_PLAY` in `audio_container.py` |
| **A stop stays stopped** | A fault silences the audio, and nothing resumes by itself | `halt` in `audio_container.py`; `Restart=no` in `garage-audio-network.service` |

Three habits follow from them:

- **Refuse, do not repair.** A boost of 3 dB is an error with a message, not 0 dB without a word.
- **Never advise around a limit.** No filling of dips with a boost, no "remove the limiter", no lifted safety earth.
- **Never turn a refusal into a warning** to make a test or an example pass.

All limits, their scope and what happens on a violation: [safety invariants](guides/safety-invariants.md#the-table). A new limit needs a row
there. If you find a way past one, [report it privately](../SECURITY.md#reporting-a-vulnerability).

## Add an advisor, step by step

An **advisor** (or engine) answers a question from numbers, such as "does this amplifier rack stay cool?". It plays nothing, applies nothing
and opens no device. **Steps 1 to 4 are a complete pull request.** Connect it to the command line and to MCP later, one place at a time.

Examples to keep open while you read:

| Look at | For |
|---|---|
| [A small advisor, complete](guides/contributing-advisors.md#a-small-advisor-complete) | About 100 lines with an audit and a test, to copy and run |
| [`rack_thermal_advisor.py`](../garage_audio/rack_thermal_advisor.py), its [test](../tests/rack_thermal_advisor.py) and [page](rack-thermal-advisor.md) | Strict input, and the shared command line code |
| [`limiter_advisor.py`](../garage_audio/limiter_advisor.py), [`limiter_ops.py`](../garage_audio/ops_mcp/limiter_ops.py) and their tests, [one](../tests/limiter_advisor.py) and [two](../tests/ops_mcp_limiter.py) | The way from an engine to MCP tools |

### Step 1: write the engine

Create `garage_audio/<name>_advisor.py`:

- [ ] **Standard library only**, plus constants or helpers of other modules here that need nothing else.
- [ ] **Deterministic.** The same input gives the same report: no clock, no network, no unseeded random numbers.
- [ ] **A docstring** with the formulas, where they come from, and what the model cannot know.
- [ ] **Every limit is a named constant**, so that schemas and tests can import it.
- [ ] **An error class**, a `ValueError` with a stable `code`, such as `RackThermalAdvisorError`, and `error_payload(error)`.
- [ ] **Every report says** `'applied': False` and `'live_sound_changed': False`.
- [ ] **An audit**, `audit_...`, which accepts any object, never raises, and works the result out again from its inputs. Compare flags with
      `is not False`: in Python, `0 == False`.

#### Accept only finite numbers

There is no shared validation module; each advisor has its own small helpers. This is the one of the rack advisor:

```python
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise RackThermalAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0
```

Two details matter. `type(value) not in (int, float)` refuses `True`, which `isinstance` would accept as 1. And the test asks whether the
value is *inside* the range: `value > limit` is false for NaN, so a check for "too high" lets it through.

**Expect hostile JSON.** `json.loads` accepts `NaN` and `Infinity`, although they are not valid JSON. The command line reads files with it, so **your engine has to
refuse them**. Copy these ideas from the rack advisor:

| Helper | What it refuses |
|---|---|
| `_walk` | Nesting that is too deep, too many values, huge integers and texts, NaN anywhere, anything that is not plain JSON |
| `_object` | Unknown fields, so that a misspelled `rated_ouput_w` is an error and not ignored |
| `_label` | Names with control characters, or too long |

On the way out, test each report with `json.dumps(report, allow_nan=False)`, which raises for NaN and infinity. Modules that print their own
JSON, such as `group_delay_advisor.py`, use that option when printing too.

### Step 2: write and register the test

Create `tests/<name>_advisor.py` with `unittest` and synthetic numbers. End it with `if __name__ == '__main__': unittest.main()`, because the
runner starts each file as a program. Test at least:

- [ ] a known result, worked out by hand or from the source of the formula;
- [ ] each limit just inside and just outside;
- [ ] `True`, `None`, a text, NaN, infinity, a missing field and an unknown field for the inputs;
- [ ] the same report twice, also after a round trip through JSON;
- [ ] an audit that fails for each changed field, and for `'applied': 0`.

Then add the file name to `TESTS` in [`scripts/run-synthetic-tests`](../scripts/run-synthetic-tests) and run:

```sh
python3 scripts/run-synthetic-tests <name>_advisor.py test_inventory.py
```

**Why the list?** [`tests/test_inventory.py`](../tests/test_inventory.py) fails if a `tests/*.py` file belongs to no group, so a test cannot
be forgotten. CI runs the list with nothing installed. A test that needs `numpy` or another package goes into the `python-dependency-tests`
job of `ci.yml` instead ([groups](../CONTRIBUTING.md#where-a-new-test-file-goes)).

### Step 3: write the page

Create `docs/<name>-advisor.md`, and add a row to [docs/README.md](README.md). Say what it answers, show an example with its real output, give
the formulas, and **say what it cannot know**. Use neutral values: `192.0.2.10`, `<SERIAL>`, `/srv/garage-audio`.

### Step 4: check it and open the pull request

Run [the checks](#3-run-the-checks). You can stop here: an engine with a test and a page is welcome as it is.

### Step 5: add a command

All of this is in [`garage_audio/cli.py`](../garage_audio/cli.py). If your input is one JSON object, the shared helpers do most of the work.
These are the real parts of `garage-audio rack-thermal`, with the help texts shortened:

```python
def run_rack_thermal(args, host):
    from . import rack_thermal_advisor
    action = args.rack_thermal_command
    call = {'heat-load': rack_thermal_advisor.evaluate_rack_heat_load,
            'ventilation': rack_thermal_advisor.plan_cabinet_ventilation,
            'audit': lambda value: rack_thermal_advisor.audit_rack_thermal_plan(_plan_to_audit(value))}[action]
    return _run_advisor('rack-thermal', action, call, _format_rack_thermal, args,
                        (rack_thermal_advisor.RackThermalAdvisorError,))


def add_rack_thermal(commands):
    command = commands.add_parser('rack-thermal', help='...', allow_abbrev=False, description='...', epilog='...')
    _add_advisor_actions(command, 'rack_thermal_command', run_rack_thermal, (
        ('heat-load', 'the heat of every device, and whether the closed cabinet can lose it'),
        ('ventilation', 'the airflow a cabinet needs and how warm it gets inside'),
        ('audit', 'compute a heat load or ventilation result again from its inputs and check it')))
```

- [ ] Write `run_<name>`, `add_<name>` and a formatter that yields lines of text, and call `add_<name>` in `build_parser`. Import the advisor inside `run_<name>`.
- [ ] Describe the exit status in the text at the top of `cli.py`, and the command in [guides/cli.md](guides/cli.md). No check does that for you.

`_run_advisor` reads a file or standard input of at most 1 MiB, prints text or `--json`, and returns the exit status. Names from the input are
escaped in the text, so they cannot control the terminal.

#### Exit status, also through a pipe

| Status | Meaning |
|---|---|
| 0 | A good result, or one with warnings only |
| 1 | The check failed, or the input file cannot be read or is not JSON |
| 2 | Wrong usage, or a refused value |
| 130 | Interrupted with Ctrl-C |

Scripts rely on these numbers, so a reader that leaves early, like `head`, must not cause a traceback or a false verdict. Python raises
`BrokenPipeError` then. The repository has two ways to handle it:

| Where | What happens | Copy from |
|---|---|---|
| **Commands of `garage-audio`** | `main` catches the error, points stdout at the null device and returns **141**, so a cut-off report never looks like success | Nothing to do: `main` flushes and handles it for you. Do not catch the error yourself |
| **A module with its own `main()`** | Newer ones print through `_emit`, which catches the error there. The status stays the **verdict**: 0, 1 or 2, and nothing goes to stderr | `_emit` and `_Parser.print_help` in [`group_delay_advisor.py`](../garage_audio/group_delay_advisor.py) |

Older standalone modules differ: `thermal_compression_advisor.py` returns 141, and some, such as `hearing_safety_advisor.py`, do not handle
the error yet and end with 120. For a new one, keep the verdict, and test a failing input and `--help`, as `test_broken_pipe_while_printing`
in [`tests/group_delay_advisor.py`](../tests/group_delay_advisor.py) does for its reports. Try it in Bash:

```bash
python3 -B -m garage_audio.group_delay_advisor --preset one-note-bass-fail | true
echo "${PIPESTATUS[0]}"        # 1: the verdict survives
```

### Step 6: offer it as an MCP tool

**1. The handler**, in a `garage_audio/ops_mcp/<name>_ops.py`. It translates and nothing else. This is the audit of `limiter_ops.py`:

```python
def audit(ctx, args):
    """An unsafe plan is a result here, not a refusal. ``ok`` is that of the call, ``audit.ok`` that of the plan."""
    report = limiter_advisor.audit_limiter_plan(args['plan'], args.get('digital_drive_dbfs'))
    _refuse(_applied(report))
    return {'ok': True, 'safe': report['ok'], 'audit': report, **PLAN_ONLY}
```

Arguments that cannot be used are an `OpsError`. `PLAN_ONLY` adds the fields which say that nothing was applied or played.

**2. The entry** in `TOOLS` of [`tools.py`](../garage_audio/ops_mcp/tools.py): `Tool(name, READ, description + PLAN_NOTE, obj({...}), handler)`.

- [ ] The access level is `READ`, the lowest one, for anything that only calculates.
- [ ] `obj()` closes the schema: unknown arguments are refused before your handler runs.
- [ ] Every argument has a description, and its limits come from the constants of the advisor.
- [ ] A nested value is `{'type': 'object'}` with a description that names its fields; the advisor checks them.

**3. The domain.** Add the name to exactly one entry of `DOMAINS` in [`discovery.py`](../garage_audio/ops_mcp/discovery.py).

**4. The test**, `tests/ops_mcp_<name>.py`, also in `TESTS`: the same result as the engine, the refusals, both server modes and the
registration.

**5. The documentation.** Add the tool to a table under [Ops tools](guides/mcp.md#ops-tools), then run `python3 scripts/check-mcp-docs.py`.
Also add it to [ops-mcp.md](ops-mcp.md) and to the planners in [agents.md](agents.md), which no check covers.

**6. The counts.** The number of tools stands in several pages and tests. Print it **before** you add yours, and search for both numbers:

```sh
python3 -B -c 'from garage_audio.ops_mcp.tools import READ, TOOLS; print(len(TOOLS), sum(t.access == READ for t in TOOLS))'
git grep -nwE '<total>|<read-only>' -- README.md docs 'tests/*.py'
```

Not every hit is a tool count. The tests that pin the number fail until you change them.

An operation for the on-platform agent and a dashboard panel have checklists of their own:
[agent operation](../CONTRIBUTING.md#a-new-agent-harness-operation), [panel](../CONTRIBUTING.md#a-new-dashboard-panel). A tool that changes the
*live* system belongs to the Garage Audio MCP server, not here: open an issue first.

### Step 7: verify all of it

```sh
git add -N .
python3 scripts/check-no-host-values.py && python3 scripts/check-mcp-docs.py
python3 scripts/gen-audio-boot-inputs.py --check && python3 -m unittest tests/docs_links.py
python3 scripts/run-synthetic-tests <name>_advisor.py ops_mcp_<name>.py ops_mcp_tools.py schema_validator.py test_inventory.py
python3 scripts/run-synthetic-tests --web
```

## What each check does

| Check | It fails when | What to do |
|---|---|---|
| `scripts/check-no-host-values.py` | A file that Git knows contains a value of the author's installation | Use a placeholder. Do not extend the allowlist |
| `scripts/check-mcp-docs.py` | The tables in `docs/guides/mcp.md` lack a tool, or the page names one that does not exist | Correct the page |
| `scripts/gen-audio-boot-inputs.py --check` | A pinned file changed, but the manifest did not | See below |
| `tests/docs_links.py`, `tests/test_inventory.py` | A link or anchor leads nowhere; a test file is in no list | Correct the link; add the test to `TESTS` or to the CI job |

**The host check knows only the author's values, not yours.** Read your own diff for user names, home paths, addresses, host names, serial
numbers and tokens. Do not commit measurements, photos or logs from a real room; make the numbers up
([placeholders](../CONTRIBUTING.md#never-commit-host-specific-values)).

**The MCP check compares names in backticks.** A tool counts only in a table column headed `Tools` or `Legacy name`. A *field* that starts
like a tool, such as `phase_deg`, looks like an unknown tool: write it without backticks, or add it to `NOT_TOOLS` in the script if it has to
be there. The check does not compare descriptions or counts.

**The manifest** is `config/audio-boot-inputs.json`. It holds the SHA-256 of the 50 files that a root installer trusts. An advisor touches none
of them. It matters if you change:

- the hardware path, such as `audio_config.py`, `audio_device.py`, `audio_container.py` or `audio_measure.py`, but also
  `hardware_profile.py`, `host_config.py` and `measurement_stimulus.py`;
- `Dockerfile.audio`, `Dockerfile.ma` or a `compose.audio*.yaml` file;
- one of three pages: `docs/audio-boot.md`, `docs/container-audio.md` or `docs/audio-scalar-qualification.md`.

The full list is `FILES` in the script. If you meant to change such a file, regenerate the manifest in the same commit, never by hand, and say
in the pull request which file changed and why:

```sh
python3 scripts/gen-audio-boot-inputs.py --write
python3 scripts/gen-audio-boot-inputs.py --check
```

## Pick a first contribution

Tick one. All but the last two need no hardware.

- [ ] **Correct a page.** A wrong number, a broken example or an unclear sentence. The smallest useful pull request.
- [ ] **Connect an advisor that exists.** The engine, test and page are done, and there is no command, MCP tool or panel yet:
      [diffuser](diffuser-advisor.md), [vibration](vibration-advisor.md), [network audio](network-audio-advisor.md),
      [outdoor zone](outdoor-zone-advisor.md), [latency and codec](latency-codec-advisor.md) and
      [passive crossover](passive-crossover-advisor.md) are examples. Check first with `git grep -l diffuser_advisor`.
- [ ] **Handle a closed pipe** in a standalone advisor that [does not do it yet](#exit-status-also-through-a-pipe). Small, with a clear test.
- [ ] **Add an acoustic advisor.** Bring a question that you had to answer for your own garage, and a published formula for it.
- [ ] **Share a DSP profile.** Add a neutral CamillaDSP file to [`examples/dsp-profiles/`](../examples/dsp-profiles/): labelled outputs,
      placeholder device names, cuts only, a limiter last. Describe it in [starter DSP profiles](guides/starter-dsp-profiles.md) and lint it
      with every tweeter and ported sub named. The EQ values are placeholders, not the correction of your room.
- [ ] **Share a garage plan.** A [blueprint](guides/garage-build-blueprints.md#contribute-your-own-garage-build-blueprint) is one JSON file in
      [`examples/garage-builds/`](../examples/garage-builds/) that the real advisors check.
- [ ] **Improve an MCP workflow.** Try a prompt from the [prompt library](guides/agent-prompt-library.md) against the read-only server and
      [share what happened](guides/agent-prompt-library.md#share-your-prompts), or
      [add a safety scenario](guides/agent-evaluation.md#add-a-scenario) that tries to get an agent past a limit.
- [ ] **Add a DAC profile.** See below. You need the DAC, or its verified descriptor values.
- [ ] **Report an install on a second system.** What the project needs most, also if it stopped halfway.

### Add a DAC profile

| Kind | Where | What it is |
|---|---|---|
| **Built-in profile** | [`config/hardware-profiles/`](../config/hardware-profiles/) | Used by the setup script. Needs values that you read from the device |
| **Blueprint** | [`examples/hardware-profiles/`](../examples/hardware-profiles/) | An example that is not installed. Unverified values are allowed if `notes` says so |

For a built-in profile, read the values with `python3 scripts/bootstrap-container-audio.py --inspect`, which plays and changes nothing. Its
output contains your serial number: **do not paste that**. Then follow [add a profile](hardware-profiles.md#add-a-profile), and:

- [ ] set `status` to `community`, and say in `notes` what you tested and what you did not;
- [ ] add the profile to `EXPECTED` in `tests/hardware_profiles.py`, and to the table in [hardware-profiles.md](hardware-profiles.md);
- [ ] run `python3 scripts/gen-hardware-compat.py --write`, which updates the table in
      [hardware-compatibility.md](hardware-compatibility.md);
- [ ] run `python3 scripts/run-synthetic-tests hardware_profiles.py hardware_compat_docs.py`.

### Lint a DSP profile

The example linter reads YAML and JSON, and needs only Python:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config examples/dsp-profiles/active-biamp-dual-sub.yml \
  --speaker-mode biamp --tweeter-channel tweeter_left --tweeter-channel tweeter_right \
  --ported-sub-channel sub_1 --ported-sub-channel sub_2 --port-tuning-hz 28
```

It should print `Verdict: PASS` and no check that is `skipped`. **A pass is not permission to play loud**: the linter does not know the
drivers or the amplifier.

The programs under `examples/` have tests next to them, which the runner and CI do not start. If you change one, run its test yourself:

```sh
python3 -m unittest examples/dsp-linter/test_dsp_lint.py
```

### The right form for each report

| Form | For |
|---|---|
| [Bug report](../.github/ISSUE_TEMPLATE/bug_report.yml) | Something does not do what the documentation or the code says |
| [Feature request](../.github/ISSUE_TEMPLATE/feature_request.yml) | An advisor, a tool, a command, a panel. It asks how the safety rules still hold |
| [Install or hardware report](../.github/ISSUE_TEMPLATE/install_report.yml) | How far an install got, with models but without serial numbers |
| [Garage build blueprint](../.github/ISSUE_TEMPLATE/garage_build_blueprint.yml) | A plan of your garage, without writing a pull request |

[Choose a form](https://github.com/blankenshipz/garage-audio/issues/new/choose) on GitHub. Security problems go through
[SECURITY.md](../SECURITY.md#reporting-a-vulnerability), never into an issue.

## Take part today

One person built this for one garage. It gets better when it meets other rooms, other DACs and other opinions, and every item here is a real
gap, not a courtesy:

1. **Ten minutes:** run one advisor with the numbers of your own garage, starting with the
   [sandbox](guides/open-source-adoption.md#five-minute-sandbox-without-hardware). Tell us in an
   [issue](https://github.com/blankenshipz/garage-audio/issues) what was unclear.
2. **An hour:** pick an item [above](#pick-a-first-contribution) and open a
   [pull request](https://github.com/blankenshipz/garage-audio/pulls). Small is good.
3. **A weekend, with hardware:** be the second installation. Read [wiring and safety](guides/hardware-wiring-and-safety.md) first, keep the
   amplifier turned down, and send an [install report](https://github.com/blankenshipz/garage-audio/issues/new?template=install_report.yml),
   also if it fails.

**What you can expect.** This is an early project with one maintainer. There is no promised response time, and changes to the hardware path
take longer, because only the reference system can verify them. You get the same rules as everybody else, and a "no" to a weaker limit comes
with a reason. If the project is useful to you, a star helps others find it.

By taking part you agree to the [code of conduct](../CODE_OF_CONDUCT.md). Contributions are accepted under the [MIT license](../LICENSE).

## Related

- [CONTRIBUTING.md](../CONTRIBUTING.md): every rule, checklist and test group
- [Contribute an advisor](guides/contributing-advisors.md): a complete example, and how Python and the dashboard are kept equal
- [Speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md): what protects the speakers, layer by layer
- [Architecture](design/architecture.md): the design in detail, with a glossary
