# Adopt or integrate Garage Audio

For people who want to try Garage Audio, connect their own AI agent to it, or build on it. You can do most of this page without
audio hardware.

| You want to | Go to |
|---|---|
| Decide whether it suits you | [Why Garage Audio](#why-garage-audio) |
| Try it without speakers | [Five-minute sandbox](#five-minute-sandbox-without-hardware) |
| Connect Claude Desktop, Cursor or another MCP client | [Connect an MCP client](#connect-an-mcp-client) |
| Know what an agent cannot do | [Safety guarantees](#safety-guarantees-at-a-glance) |
| Help the project | [Take part](#take-part) |

**Status:** version 0.1.0, with one reference installation. Only Spotify Connect stereo playback has been reported to work on
real hardware. Measuring, applying a correction, subwoofers and bi-amp are implemented, but tested with fakes and synthetic data
only. Nobody has installed the full stack on a second machine. See the [status table](../../README.md#status).

## Why Garage Audio

You can build a similar system yourself from CamillaDSP, REW and Home Assistant. They are good tools, and Garage Audio does not
replace them: **it uses CamillaDSP as its audio engine** and imports measurements exported from REW as text. What it adds is the
layer that lets an AI agent work with such a system inside fixed limits.

| Task | Assembled by hand | Garage Audio |
|---|---|---|
| **Filters and crossovers** | CamillaDSP runs almost any configuration, also one with a boost or without a limiter. That freedom is its strength; the safety is your job | A smaller set of layouts and cut-only EQ, compiled to CamillaDSP. It refuses what is outside the limits |
| **Measuring** | REW is mature, and does far more analysis than this project | Its own sweeps and planners, with structured results that an agent can read. Not verified on real hardware |
| **Automation** | Home Assistant connects many devices; you write the scripts between it, the player and the DSP | One set of tools for playback, sound, rooms, measuring and diagnosis. No Home Assistant integration is included |
| **An AI agent** | You decide which commands it gets, and check them yourself | Two MCP servers with typed arguments, stable error codes and limits in the code, not in the prompt |
| **Undo** | You keep your own copies of the configuration | `dsp_revert`, DSP snapshots, and a log of what the tools changed |

**Choose the manual route** if you need FIR filters, unusual routing, more than four outputs, another operating system, or a
setup that many people already run. **Choose Garage Audio** if you want an agent to operate the system, and accept an early
project with fewer options. You can also use only the planners or only the ops MCP server next to what you have.

See also [why not just buy an AVR](why-not-an-avr.md).

## Five-minute sandbox without hardware

You need Git and Python 3.13 or newer. Nothing in this section plays sound or opens an audio device. The planners need no
installation and no network. Only [the dashboard preview](#preview-the-dashboard) downloads packages, once.

```text
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
```

Run this once in the checkout. It defines the command for this terminal and moves to a practice directory outside the
repository. All later blocks need it:

```sh
export PYTHONPATH="$PWD"
garage-audio() { python3 -B -m garage_audio.cli "$@"; }
mkdir -p ../garage-audio-practice
cd ../garage-audio-practice
```

### Ask the planners

```sh
garage-audio room-modes analyze --length 6 --width 4 --height 3
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.0
garage-audio sync plan --preset-demo
garage-audio loudness plan --preset late_night
garage-audio multisub optimize --preset garage_dual_corners
```

The second one finds a DAC that is too hot for the amplifier, and says what to do about it:

```text
  Amplifier input  1.000 Vrms (+2.22 dBu) for full power: CLIPS from -6.02 dBFS up (6.02 dB too much)
Recommended: digital trim -6.03 dB, limiter ceiling -6.03 dBFS
```

The numbers are examples and the results are estimates. Add `--json` for output that a program can read. All commands and their
options: [offline planners](cli.md#offline-planners-and-records).

### See a limit hold

The crossover advisor has no command of its own, so call it from Python. Ask for a tweeter crossover that is too low, then
remove the high-pass from the finished plan:

```sh
python3 -B - <<'EOF'
from garage_audio.crossover_advisor import advise_crossover, audit_crossover_plan

plan = advise_crossover('biamp-2way', requested_tweeter_hz=500, tweeter_driver='compression-driver-1in')
print(plan['safety_enforced'])
print('safe:', audit_crossover_plan(plan)['safe'])

plan['bands']['tweeter'].remove('tweeter_highpass')
print('safe without the high-pass:', audit_crossover_plan(plan)['safe'])
EOF
```

```text
['Tweeter high-pass raised from the requested 500 Hz to the protection floor of 1000 Hz.']
safe: True
safe without the high-pass: False
```

On the command line, a failed check exits with 1, so that a script or an agent stops there. This sweep was played too loud:

```sh
garage-audio mic-check sweep --playback-level-dbfs -6 --peak-input-dbfs -14 --noise-floor-dbfs -58 || echo "refused with status $?"
```

```text
Sweep quality: FAIL
  [fail] Playback level is -6.0 dBFS, the ceiling is -12 dBFS
```

### Preview the dashboard

This is the real dashboard server with an empty state directory, without Docker. Do this on a computer that does **not** run the
audio stack: there, the dashboard could reach the real speakers.

Install the pinned dependencies in the practice directory. This is the step that needs the network:

```sh
python3 -m venv venv
venv/bin/pip install -r "$PYTHONPATH/requirements.lock"
```

Create an access token and start the server. It keeps running until you press Ctrl+C:

```sh
(umask 077; mkdir -p dashboard-state; python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > dashboard-token)
GARAGE_APP_TOKEN_FILE="$PWD/dashboard-token" venv/bin/python -B -m garage_audio.webserver --state "$PWD/dashboard-state"
```

Open `http://127.0.0.1:8098`, press **Unlock for changes** and enter the token from the file `dashboard-token`. The server
listens only on this computer.

| Works in the preview | Does not work |
|---|---|
| Room records, and the planner panels under **Measure**: room modes, crossover, decay, subwoofers, loudness, zone sync, gain staging | Playback, volume, changes to the sound, and measuring: there is no player, no device worker and no DAC. They are shown as unavailable |

What each page is for: [the dashboard guide](../dashboard.md#using-the-dashboard). To build the Docker image instead, see [what
you can build without hardware](quickstart.md#what-you-can-build-today-without-hardware). Remove the practice directory when you
are done.

## Connect an MCP client

There are two servers. **For a first try without the stack, take the ops server:** its planners work without any hardware.

| | Garage Audio MCP | Ops MCP |
|---|---|---|
| **Use it for** | The whole system: playback, sound, rooms, measuring, diagnosis | Microphone capture, guided measuring, acoustic planners, and your own Music Assistant or CamillaDSP |
| **Entrypoint** | `python -m garage_audio.mcp_server` | `python -m garage_audio.ops_mcp` |
| **Needs** | A running dashboard | Python and the pinned dependencies |
| **stdio** | `sh scripts/dashboard-mcp`, which runs the server in the dashboard container over SSH | Your client starts the entrypoint itself |
| **Streamable HTTP** | `http://127.0.0.1:8770/mcp`, with `--transport http` | `http://127.0.0.1:8766/mcp`, with `--transport http` |
| **Credential** | stdio: your SSH key. HTTP: a bearer token | stdio: none. HTTP: a bearer token |
| **Reference** | [Garage Audio MCP](mcp.md#garage-audio-mcp) | [Ops MCP](mcp.md#ops-mcp) |

**Both servers apply changes directly, without asking.** Whoever can use one controls the system inside the
[limits](#safety-guarantees-at-a-glance). The ops server can be made read-only; do that first.

### Ops MCP, read-only

Write a configuration with every switch off, and check it. This needs no installed packages:

```sh
mkdir -p -m 700 ops-state
cat > ops-config.json <<EOF
{"allow_write": false, "allow_playback": false, "allow_measure": false, "state_dir": "$PWD/ops-state"}
EOF
python3 -B -m garage_audio.ops_mcp --config ops-config.json --check-config
```

It prints the effective configuration and exits with 0. To serve MCP, install the dependencies in the checkout, as in [start and
validate](mcp.md#start-and-validate). Then add this to your client, with absolute paths:

```json
{"mcpServers": {"garage-audio-ops": {
  "command": "/absolute/path/to/garage-audio/.venv/bin/python",
  "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/config.json"],
  "cwd": "/absolute/path/to/garage-audio"}}}
```

All tools stay listed. One that is switched off says so in its description, and a call is refused with `write_disabled`. Good
first requests: "Which tools do you have for acoustics?" (`system_capabilities`) and "Does a 2 Vrms DAC overdrive an amplifier
with 1 V sensitivity?" (`gain_staging_analyze`).

### Garage Audio MCP

You need a running dashboard container, and SSH with a key to its host. The command prints the entry for your client and changes
no file:

```sh
garage-audio mcp-config --client claude-desktop --ssh-host '<user>@<audio-host>'
garage-audio mcp-config --client cursor --ssh-host '<user>@<audio-host>'
```

Replace `<user>@<audio-host>` with your SSH target. With the full stack, add `--container garage-audio-next-dashboard`. The SSH
user must be allowed to run `docker exec`, which is equivalent to root on that host ([requirements](mcp.md#over-stdio-default)).

### Where the entry goes

| Client | File | Over HTTP |
|---|---|---|
| Claude Desktop | `claude_desktop_config.json` (Settings, Developer, Edit Config) | Through the third-party `mcp-remote` package, which needs Node.js |
| Cursor | `~/.cursor/mcp.json` | `url` and `headers` |
| Claude Code | `.mcp.json` in your project | `url` and `headers`, with the token in an environment variable |
| Any other stdio client | See its documentation | It starts `command` with `args` and `env`. The `mcpServers` wrapper is a convention of several clients, not a rule |
| Any other HTTP client | See its documentation | It needs Streamable HTTP and must send `Authorization: Bearer <token>` |

The entries were checked against the code, not by connecting each client. All variants, also for Windows: [generating a client
entry](mcp.md#generating-a-client-entry).

### Over HTTP

Print an entry for the ops server. The token stays a placeholder:

```sh
garage-audio mcp-config --client cursor --transport http --name garage-audio-ops --url http://127.0.0.1:8766/mcp
```

Rules for both servers:

- **A bearer token is mandatory.** Without one the server does not start, and a request with a wrong one gets `401`. The token
  has 32 to 4096 printable characters.
- **Keep the token in a file that only its owner can read** (mode 0600). The Garage Audio server takes `--token-file` or
  `GARAGE_MCP_TOKEN_FILE`; the ops server takes `server.token_file` in its configuration, or `GARAGE_OPS_MCP_TOKEN_FILE`.
- **Use a different token for each server**, and never the one of the dashboard.
- **There is no TLS.** The servers listen on loopback. From another computer, use an SSH tunnel or a TLS proxy that you control.
- **Never commit a token**, and never paste one into a chat, an issue or a tool argument.

The commands that create a token and start each server: [Garage Audio MCP over HTTP](mcp.md#over-http), [ops MCP over
HTTP](mcp.md#ops-mcp-over-http). Who reads which token: [token handling](mcp.md#token-handling-in-one-place).

## Safety guarantees at a glance

On the Docker stack the device worker, the only process that opens the DAC, checks these limits again. No agent tool can raise
them.

| Guarantee | Value | Scope |
|---|---|---|
| **Hard limiter** | Always the last step, at -12 to -0.1 dBFS (default -1). There is no "off" | Every routed output |
| **Cut-only EQ** | Every filter from -12 to 0 dB. A boost is refused, not clamped | Every correction the worker plays |
| **Measurement ceiling** | Peak at -12 dBFS or lower | Sweeps and level checks |
| **Identify ceiling** | -20 dBFS or lower | The tones that show which speaker is which |
| **Tweeter high-pass** | 800 Hz or higher. Without one, a bi-amp system does not play | Bi-amp layouts. The worker does not know your tweeter, which may need more than 800 Hz |
| **Play cap** | Music stops after 4 hours. No timer, scene or rule extends it | Music on the Docker stack |

**What this does not promise:**

- The limits bound the **digital signal**. They are not a loudness limit: the amplifier and the speakers decide how loud -12
  dBFS is. They do not protect your hearing.
- They do not protect a driver from sustained power, wrong wiring or a wrong amplifier setting.
- They are tested in software, not yet on real hardware.
- They hold on the path through the worker. In a CamillaDSP configuration of your own, the limiter and the high-pass are your
  job. The ops server's mode for such a system has [limits of its own](../ops-mcp.md#speaker-protection-limits); only there can
  an owner who turns on `require_approval` allow a boost.
- A planner proposes and checks. A passed audit does not replace a measurement.

The full version: [hard speaker-safety guarantees](../../README.md#hard-speaker-safety-guarantees).

## Take part

One installation is not enough to know what works. Reports from a second one are the most useful contribution, also when it did
not work.

1. **Try it on your own setup.** Start with the [hardware blueprint](hardware-setups.md) that is closest to yours and replace
   the example numbers. The [use-case cookbook](use-cases.md) has the same tools by task.
2. **Share what you found.**
   - A [profile bundle](../profile-bundles.md) holds scenes, snapshots and room profiles, without host-specific values.
   - An [audit report](../audit-report.md) checks stored settings against the limits and masks private values ([how to make
     one](use-cases.md#make-a-report-you-can-share)).
   - **Read the file before you publish it.** Masking works by pattern: it does not recognize a person's name or a plain machine
     name, and names that you chose are included.
3. **[Open an issue](https://github.com/blankenshipz/garage-audio/issues)** for a bug, an idea, or an install that got stuck.
   Say which DAC and layout you have. Report vulnerabilities through [SECURITY.md](../../SECURITY.md) instead.
4. **Send a pull request.** Planners, MCP tools, dashboard panels and documentation can be tested without hardware.
   [CONTRIBUTING.md](../../CONTRIBUTING.md) has a checklist for each.
5. **[Star the repository](https://github.com/blankenshipz/garage-audio)** if it is useful to you, so that others find it.

## Where next

- [Quickstart](quickstart.md): what runs today, and what the full stack still needs
- [Connecting MCP clients](mcp.md): every endpoint, token and tool
- [What to ask an agent](agent-workflows.md)
- [Planning your own system](building-your-own-system.md)
- [Architecture](../design/architecture.md)
