# Zero-to-First-Calibrated-Song Adoption Playbook

Five steps from a fresh checkout to music that is tuned to your garage. The first step needs no hardware, and nothing makes a sound before
you have checked the speaker protection.

| Step | You get | Hardware | Can it make sound? |
|---|---|---|---|
| [1. Offline trial](#step-1-60-second-offline-trial) | Five audited example systems | None | No |
| [2. Hardware checklist](#step-2-hardware-checklist) | A parts list that fits together | None yet | No |
| [3. Safe first boot](#step-3-safe-first-boot--speaker-protection-verification) | Verified speaker protection | Everything | **Yes, from the first start on** |
| [4. Connect your agent](#step-4-connect-your-ai-agent) | An agent that plans, measures and tunes | Client, and the host for live control | Only if you allow it |
| [5. Contribute](#step-5-contribute-your-build) | Your build helps the next person | None | No |

> **Be realistic about the full stack.** The planners and audits run anywhere with Python 3.13. The live audio stack is an early,
> single-installation project: only stereo playback on one reference system has been reported to work, and moving it to your host is a
> [porting job](guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job). See the [status](../README.md#status).

## Step 1: 60-Second Offline Trial

**Zero hardware.** You need Python 3.13 or newer, and nothing to install. The script uses no network, plays nothing and writes no file.

```sh
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
python3 examples/quickstart-audit/run_quickstart_audit.py --list-presets
python3 examples/quickstart-audit/run_quickstart_audit.py --all
python3 examples/quickstart-audit/run_quickstart_audit.py --preset weekend-mechanic-2car
python3 examples/quickstart-audit/run_quickstart_audit.py --preset suburban-driveway-quiet-hours --emit-yaml
python3 examples/quickstart-audit/run_quickstart_audit.py --preset weekend-mechanic-2car --json
```

| Option | What it does |
|---|---|
| `--list-presets` | Lists the five personas with their expected verdicts |
| `--all` | Audits all five, and ends with a summary |
| `--preset <name>` | Audits one persona. Default: `weekend-mechanic-2car` |
| `--emit-yaml` | Prints only the CamillaDSP snippet of one persona |
| `--json` | Prints JSON for scripts and agents. Also works with `--all` and `--list-presets`, but not with `--emit-yaml` |

### Read the summary

`--all` ends with this table:

```text
SUMMARY
  Persona                         Verdict  Expected  Exit  Guardrails
  weekend-mechanic-2car           WARN     WARN      0     3 PASS, 2 N/A
  woodshop-biamp-horns            WARN     WARN      0     5 PASS
  suburban-driveway-quiet-hours   PASS     PASS      0     3 PASS, 2 N/A
  summer-detailing-bay-sub        WARN     WARN      0     4 PASS, 1 N/A
  unsafe-diy-rig-caught           FAIL     FAIL      1     5 FAIL

WORST VERDICT  FAIL, exit status 1
unsafe-diy-rig-caught has to FAIL, so --all exits with 1. That is the expected result.
```

**Exit status 1 is the expected result here.** The worst persona decides, and `unsafe-diy-rig-caught` fails on purpose, to show that the audit
catches a dangerous rig. The other four exit with 0. For a single persona, 0 means PASS or WARN, 1 means FAIL, and 2 means invalid input.

### Preview the CamillaDSP filters

```yaml
# Garage Audio quickstart persona suburban-driveway-quiet-hours, audit verdict PASS.
# Preview only, not applied. Illustrative values: merge it with your devices and audit it again.
mixers:
  to_outputs:
    channels:
      in: 2
      out: 2
    labels: [main_left, main_right]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
filters:
  main_trim:
    type: Gain
    parameters:
      gain: 0.0
      inverted: false
      mute: false
  loudness_taper:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 27.5
      q: 0.7
      gain: -6.4
  loudness_shelf_1:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 113.6
      q: 0.7
      gain: -3.1
  loudness_shelf_2:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 418.9
      q: 0.7
      gain: -0.4
  loudness_mid:
    type: Biquad
    parameters:
      type: Peaking
      freq: 1000.0
      q: 0.5
      gain: -3.2
  loudness_presence:
    type: Biquad
    parameters:
      type: Peaking
      freq: 5500.0
      q: 0.7
      gain: -3.4
  main_limiter:
    type: Limiter
    parameters:
      clip_limit: -9.0
      soft_clip: false
pipeline:
  - type: Mixer
    name: to_outputs
  - type: Filter
    channels: [0, 1]
    names: [main_trim, loudness_taper, loudness_shelf_1, loudness_shelf_2, loudness_mid, loudness_presence, main_limiter]
```

Every gain is 0 dB or less, and the limiter is the last filter. The snippet has no `devices` section and is not applied anywhere: add your own
devices, then [lint it](#lint-your-configuration). `--emit-yaml` also prints the filters of a persona that fails, marked as unsafe, so check the
exit status.

The story behind each persona: [real-world builds and use cases](USE_CASES.md).

## Step 2: Hardware Checklist

- [ ] **Linux host.** An x86_64 mini-PC with a wired network port runs everything. A Raspberry Pi can run the planners, but **not the full
      stack**, which is [amd64 only](operations/porting.md#amd64-only).
- [ ] **USB DAC.** Two channels for stereo. Four for a sub or active bi-amp. Eight for bi-amp with subs, which needs a CamillaDSP configuration
      of your own, because the Docker stack uses [at most four outputs](recipes/README.md#not-supported). Check
      [DAC compatibility](hardware-compatibility.md) first.
- [ ] **Calibrated USB measurement microphone**, UMIK-1 class, with the calibration files for its own serial number. See
      [DACs and microphones](guides/dac-and-mic-compatibility.md#measurement-microphones).
- [ ] **Amplifier, speakers and sub.** Active bi-amp needs one amplifier channel per driver. Check load and power with
      [amplifier matching](amp-matching.md).
- [ ] **Bi-amp only: a series film capacitor for each tweeter.** It protects when the DSP does not run
      ([why](guides/active-biamp-crossover-guide.md#two-protections)).

| Tier | Core parts | Layout | Recipe |
|---|---|---|---|
| **Starter, ~$150** | Small host, USB DAC, compact 2.1 or desktop amplifier, entry microphone | 2.0 or 2.1 | [Stereo](recipes/stereo-2.0.md) |
| **Enthusiast, ~$500** | Dedicated DAC, multi-channel amplifier, sealed or ported sub, calibrated USB microphone | 2.1 or 2.2 | [2.1](recipes/sub-2.1.md), [two subs](recipes/dual-sub-2.2.md) |
| **Pro Bi-Amp, ~$1,500** | USB DAC with 4 to 8 channels, one amplifier channel per driver, PA woofers, horn tweeters, sub | Bi-amp | [Bi-amp](recipes/bi-amp.md) |

These are rough planning figures in USD, with used parts or things you already own. Bought new, plan for more. Next:
[hardware buying guide](guides/hardware-buying-guide.md), [build blueprints](guides/garage-build-blueprints.md) and
[all recipes](recipes/README.md).

## Step 3: Safe First Boot & Speaker-Protection Verification

**Keep the amplifiers off** until every line that fits your system is ticked.

- [ ] **Cut-only EQ.** Every gain is 0 dB or less. Never boost a modal null: it costs power and cone travel, and the null stays.
- [ ] **A limiter on every routed output**, as the last filter, from -12.0 to -0.1 dBFS. The [limiter advisor](limiter-advisor.md) works out the
      ceiling for your driver and amplifier.
- [ ] **Tweeter high-pass at 800 Hz or higher** on every active bi-amp tweeter, and at least twice its resonance.
- [ ] **Subsonic high-pass on every ported box**, at 0.75 x the port tuning or higher. A box at 35 Hz needs at least 26.25 Hz.
- [ ] **4-hour play cap.** No session is planned for more than 240 minutes.
- [ ] **`Restart=no` on the audio service.** A crashed audio process must not restart by itself into an unexpected loud state.

Check the last one on the audio host. It should print `Restart=no`:

```sh
systemctl show garage-audio-network.service -p Restart
```

The optional recovery drop-in lets systemd retry one exit status only, 75, a temporary failure before anything started. Do not add
`Restart=always` ([the reasons](audio-recovery.md#why-systemd-restart-is-not-the-safety-net)).

**Who enforces this?** On the Docker stack, the device worker enforces the cut-only EQ, the limiter, the bi-amp tweeter high-pass and the
play cap. It does **not** check the subsonic high-pass or your amplifier. With a CamillaDSP of your own, none of it is enforced live, so the
checklist is all you have. Every limit and its scope: [safety invariants](guides/safety-invariants.md).

### Lint your configuration

The [linter example](../examples/dsp-linter/lint_dsp_config.py) reads CamillaDSP YAML or JSON, and changes nothing. Try it on the snippet
from step 1:

```sh
python3 examples/quickstart-audit/run_quickstart_audit.py --preset suburban-driveway-quiet-hours --emit-yaml > ../preview.yaml
python3 examples/dsp-linter/lint_dsp_config.py --config ../preview.yaml --speaker-mode stereo
```

Then lint your own file, **and name the outputs**. The linter cannot see what is connected:

```sh
# Active bi-amp: name every tweeter output, counted from 0
python3 examples/dsp-linter/lint_dsp_config.py --config /absolute/path/to/camilladsp.yml \
  --speaker-mode biamp --tweeter-channel 2 --tweeter-channel 3

# 2.1 with a ported sub on output 2, tuned to 35 Hz
python3 examples/dsp-linter/lint_dsp_config.py --config /absolute/path/to/camilladsp.yml \
  --speaker-mode 2.1 --ported-sub-channel 2 --port-tuning-hz 35
```

- **Exit status:** 0 for PASS or WARN, 1 for FAIL, 2 for invalid input. Do not power on after a 1 or a 2.
- **`skipped` is not a pass.** If a tweeter or subsonic check is skipped and you have such a driver, name its output.
- **Two limits are looser than the checklist:** the linter accepts a limiter up to 0 dBFS, and a subsonic corner from 0.65 x the tuning. Use
  the stricter values above. It does not know your play time either.

All checks: [DSP linter](dsp-linter.md).

### Power on

1. Finish the full [pre-power-on checklist](guides/hardware-wiring-and-safety.md#pre-power-on-checklist), with all level controls at minimum.
2. Switch on the DAC, then the host, then the service, and **the amplifiers last**. Starting the service can resume music.
3. Identify each output with quiet tones, tweeters last: [identify every output](guides/first-time-setup-checklist.md#identify-every-output).
   This step needs a connected agent, so do step 4 first.
4. When you finish, switch the amplifiers off first
   ([why it thumps otherwise](guides/amp-sequencing-and-thump-prevention-guide.md#why-it-thumps)).

A pass bounds the digital signal. It is not a permission to play loud.

## Step 4: Connect Your AI Agent

There are three ways in, and they share the same speaker-safety idea: the limits are in code, so no prompt can lift them.

| | What it is | Use it for |
|---|---|---|
| **Ops MCP server**, `garage-audio-ops` | `python -m garage_audio.ops_mcp`. Planners, linting, guided measurement and host details | **Start here.** It can be read-only, and the planners need no audio hardware |
| **Garage Audio MCP server**, `garage-audio` | `sh scripts/dashboard-mcp`. Playback, volume, scenes and room correction on the running system | Live control. **Changes apply directly**, with no read-only mode and no approval step |
| **On-platform agent** | The Chat page of the dashboard. MCP clients reach it with `agent_ask` | Live control without an external client. It has no planners |

The on-platform agent is source only, not deployed, and tested with scripted models only ([details](agent-sdk.md)). The
[remote MCP connector](remote-mcp.md) for hosted assistants over OAuth is not activated either. Use stdio, locally or over SSH. Never put an
MCP port on the public internet.

### Set up the read-only ops server

In the checkout, on the computer that runs the server:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
mkdir -p -m 700 /absolute/path/to/ops-state
```

Save this as `/absolute/path/to/ops-config.json`. **All three switches default to `true`**, so do not leave one out:

```json
{
  "allow_write": false,
  "allow_playback": false,
  "allow_measure": false,
  "state_dir": "/absolute/path/to/ops-state"
}
```

Check it before you connect a client:

```sh
.venv/bin/python -m garage_audio.ops_mcp --config /absolute/path/to/ops-config.json --check-config
```

### Claude Desktop and Cursor

Both take the same entry. If the file already has an `mcpServers` object, add only the inner entry.

- **Claude Desktop:** Settings, Developer, Edit Config opens `claude_desktop_config.json`. Then quit it completely and start it again.
- **Cursor:** `.cursor/mcp.json` in a project, or `~/.cursor/mcp.json` for all projects.

```json
{
  "mcpServers": {
    "garage-audio-ops": {
      "command": "/absolute/path/to/garage-audio/.venv/bin/python",
      "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/ops-config.json"],
      "cwd": "/absolute/path/to/garage-audio"
    }
  }
}
```

The templates to copy are [`claude-desktop.json`](../examples/mcp-clients/claude-desktop.json) and
[`cursor-mcp.json`](../examples/mcp-clients/cursor-mcp.json).

### OpenCode

OpenCode uses another format: `command` is one list, and the entry goes in `opencode.jsonc` in your project, below `mcp.servers`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "garage-audio-ops": {
        "type": "local",
        "command": [
          "/absolute/path/to/garage-audio/.venv/bin/python",
          "-m",
          "garage_audio.ops_mcp",
          "--config",
          "/absolute/path/to/ops-config.json"
        ]
      }
    }
  }
}
```

Check it with `opencode mcp list`. Older OpenCode versions expect the entry directly below `mcp`, without `servers`. The format follows
[OpenCode's own documentation](https://opencode.ai/docs/mcp-servers/), which wins if it differs from this page.

### Live control of the running system

When the dashboard runs, add the second server. This entry is for Claude Desktop and Cursor; `<user>@<audio-host>` is your SSH target, and SSH
must work without a prompt:

```json
{
  "mcpServers": {
    "garage-audio": {
      "command": "sh",
      "args": ["/absolute/path/to/garage-audio/scripts/dashboard-mcp"],
      "env": {
        "GARAGE_HOST": "<user>@<audio-host>",
        "GARAGE_MCP_CONTAINER": "garage-audio-dashboard"
      }
    }
  }
}
```

For OpenCode, use `["sh", "/absolute/path/to/garage-audio/scripts/dashboard-mcp"]` as `command`, and name the variables under `environment`
instead of `env`.

None of these entries was tested by connecting each client. More clients, SSH setup and troubleshooting:
[MCP client setup](guides/mcp-client-setup.md). Every tool: [connecting MCP clients](guides/mcp.md).

### What to say in the garage

| Say this | Tools that fit | Server |
|---|---|---|
| "Tune my 2-car garage for rock without waking the neighbors after 9 PM" | `loudness_contour_plan` to plan. Then `room_correction_propose`, `scene_apply` and `schedule_save` | Ops, then Garage Audio |
| "Audit my active bi-amp horn crossover before I power on the amp" | `crossover_plan_audit`, `dsp_lint_check` | Ops |
| "Check if my ported 15-inch sub will overheat in a 40 C summer detailing bay" | `limiter_design`, `limiter_simulate`, and the thermal command below | Ops, and a shell |
| "Find the boomy 56 Hz room mode in my 6.1 x 6.1 m garage and build a cut-only filter" | `room_modes_analyze`, and `target_peq_synthesize` with a measurement | Ops |
| "Verify my shop playlist stays within safe NIOSH hearing dose alongside my table saw" | `noise_exposure_plan` | Ops |

- **Give the numbers.** Ceiling height, driver data, amplifier power and minutes at the saw make the difference between a plan and a guess.
- **Coil temperature has no MCP tool yet.** Run the [thermal compression advisor](thermal-compression-advisor.md) yourself, or let an agent
  with a shell run it, with the values of your driver:

  ```sh
  python3 -m garage_audio.thermal_compression_advisor --preset summer_garage_40c_sub_edm
  ```

- **Quiet hours need a trigger.** A saved schedule acts only when an agent or a scheduled job calls `schedule_evaluate`
  ([playback schedules](playback-schedules.md)).

More prompts, with expected answers: [agent prompt library](guides/agent-prompt-library.md).

### Play your first calibrated song

1. **Check the microphone** and its calibration file: [microphone and sweep guide](guides/measurement-mic-calibration-and-sweep-guide.md).
2. **Allow measuring.** Sweeps are audible and the read-only configuration refuses them. Read
   [what changes when you turn a switch on](guides/mcp-client-setup.md#when-you-turn-a-switch-on) first. Sweeps peak at -12 dBFS or lower.
3. **Measure, and ask for a proposal.** Say: "Measure the garage, propose a cut-only correction, and show me what it changes before you
   apply it." The wait is only your request: the server does not ask for approval.
4. **Apply, and measure again.** Keep the change only if it helped. `dsp_revert` undoes the last DSP change.
5. **Press Play** at a very low volume and raise it slowly.

The whole loop, step by step: [measure, improve, verify](guides/measure-improve-verify.md).

## Step 5: Contribute Your Build

You do not need audio hardware or a big patch to help:

| Contribute | Where | Start with |
|---|---|---|
| **A room or garage build profile** | [`examples/garage-builds/`](../examples/garage-builds/) | [Blueprint guide](guides/garage-build-blueprints.md#contribute-your-own-garage-build-blueprint) |
| **A starter DSP profile** | [`examples/dsp-profiles/`](../examples/dsp-profiles/) | [Starter profiles](guides/starter-dsp-profiles.md) |
| **Hardware notes**, also when it did not work | An issue: Install or hardware report | [Report a result](hardware-compatibility.md#report-a-result) |
| **Audit runs before and after a change** | An issue or a pull request | The output of the quickstart audit or the linter, and what you changed |
| **A new advisor** | `garage_audio/` | [Contribute an advisor](guides/contributing-advisors.md) |

Say which numbers you measured, which come from a data sheet and which are estimates. Remove serial numbers, addresses, host names and tokens
before you post. The checks to run are in [CONTRIBUTING.md](../CONTRIBUTING.md#checks-to-run-before-every-push).

**Start now:** [star and fork the repository](https://github.com/blankenshipz/garage-audio), find the build closest to yours in
[real-world builds and use cases](USE_CASES.md), and [open an issue](https://github.com/blankenshipz/garage-audio/issues/new/choose) with your
room dimensions and parts. All documentation: [docs index](README.md).
