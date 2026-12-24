# First-time setup checklist

From an empty garage to a first quiet test tone and a first read-only audit by an agent. Work from top to bottom, and tick what you
have done. **If a step fails, stop there.**

| Phase | Question | Can it make sound? |
|---|---|---|
| [1. Power](#phase-1-power-and-grounding) | Is the circuit safe and strong enough? | No |
| [2. Wiring](#phase-2-speaker-wiring-and-tweeter-protection) | Does every cable go to the right driver, and is the tweeter protected? | No, everything is unplugged |
| [3. Host](#phase-3-dac-and-linux-host) | Is the Linux host ready, and does it know your DAC? | No |
| [4. DSP and first sound](#phase-4-dsp-safety-and-first-sound) | Are the filters and the limiter there before a signal is? | **Yes, from the first start on** |
| [5. Agent](#phase-5-connect-an-agent) | Can an agent read the system? | No, if you keep it read-only |

> **Only stereo playback has been reported to work on real hardware, on one system.** The [install procedure](../operations/install.md)
> has never been completed on a fresh host. If you stop at a step, an install report on GitHub helps the next person.

This page is the short list. The reasons are in [hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md). Have you not
bought anything yet? Start with a [garage build blueprint](garage-build-blueprints.md).

## Limits that always hold

| Limit | Value |
|---|---|
| EQ and trims | Only cut: 0 dB at most |
| Limiter | Mandatory, and the last step on every output |
| Measurement signals | -12 dBFS at most |
| Identification tones | -20 dBFS at most |
| Bi-amp tweeter high-pass | 800 Hz or more, and never below what the maker of the tweeter allows |
| Delays, also for a sub | 0 ms or more, never negative |
| Ported sub | Needs a subsonic high-pass |
| Playback | Stops after 4 hours |

The device worker of the Docker stack enforces these, **except for the ported sub**: it does not know your port. With a CamillaDSP
configuration of your own, most of them are up to you. Details: [the limits](architecture-and-safety.md#the-limits).

**The planners on this page are read-only.** They calculate from the numbers you enter and say `"applied": false` or the same in
words. A pass means that your numbers fit together. It does not mean that they are right.

## Before you start

- [ ] You have a checkout, Python 3.13 or newer, and bash or zsh. The planners need no audio hardware and no network.
- [ ] The data sheets of the DAC, amplifiers and speakers are at hand.
- [ ] You defined the command for this terminal, **in the root of the checkout**:

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }
garage-audio --help
```

Keep your own input files outside of the checkout, so that they are not committed by accident. The commands `power`, `phase` and `bom`
read one JSON object from a file, or from standard input with `-`.

## Phase 1: Power and grounding

> **Never lift, cut, tape over or bypass the safety ground**, not even for a test, and never bypass a GFCI. Never fit a larger
> breaker. **Mains work is for a licensed electrician:** outlets, panels, breakers and new circuits.

- [ ] **The outlet has ground-fault protection** (GFCI, or RCD outside of North America). It can be in the outlet, in the breaker or
      upstream. If you do not find it, ask an electrician.
- [ ] **The GFCI trips.** Unplug the audio equipment and plug in a lamp. Press TEST: the lamp goes out. Press RESET: it comes back. If
      not, do not use the outlet.
- [ ] **The outlet has a working ground.** A plug-in tester finds common faults, but does not prove that the wiring is good. In
      doubt, ask an electrician.
- [ ] **You know what is on the breaker.** Note its rating, and everything it feeds, also on the other side of the wall:
      refrigerator, lights, compressor, heater.
- [ ] **The load fits.** Replace the presets below with what you have, and use the watts of the nameplates if you know them:

```sh
garage-audio power budget - <<'EOF'
{"circuit": "us_15a_120v", "length_m": 15, "wire_awg": 14, "gfci": true,
 "loads": [{"preset": "led_shop_lights"}, {"preset": "mini_pc_streamer"}, {"preset": "usb_dac_interface"},
           {"preset": "class_d_stereo_amp"}, {"preset": "powered_sub_12in"}]}
EOF
```

```text
Circuit: 15 A at 120 V
Running load: 245 W, 2.9 A, 19 % of the breaker; +9.1 A to the 80 % limit
... (shortened)
Verdict: PASS
```

- [ ] The verdict is not `FAIL`, and you decided about every warning. If it fails, take loads off the circuit.
- [ ] You wrote down the switching order that it prints. **Amplifiers go on last and off first.**
- [ ] All audio devices share one outlet or power strip, within its rating. That also avoids most ground loops.

For an agent, the same check is the Ops MCP tool `power_circuit_budget`. If you hear hum later, use `garage-audio power ground-loop` or
`ground_loop_diagnose`: they reject a proposed fix that they recognize as lifting the safety ground. More:
[power and grounding advisor](../power-grounding-advisor.md).

## Phase 2: Speaker wiring and tweeter protection

> **Everything is off and unplugged in this phase.** Wait a few minutes before you touch a terminal: amplifiers store energy.

### Parts and cables

- [ ] **The parts fit together.** `garage-audio bom chain` checks channels, impedance, power, line level and the tweeter capacitor.
      The [blueprint guide](garage-build-blueprints.md#run-one-check) shows how to get a complete input to edit.
- [ ] **Nothing is missing from the shopping list.** `garage-audio bom budget` compares it with your budget. It looks up no prices.
- [ ] **The speaker cable is thick enough**, made of copper and not CCA, and rated for where it runs. Cabling has no command: ask an
      agent to use the Ops MCP tool `cabling_speaker_run`, or read the [gauge table](hardware-wiring-and-safety.md#speaker-cable-and-load).
      Never close a wall over a cable with the flag `unrated_concealed_cable`, even if the result says `safe`.
- [ ] **The line cables suit the distance.** Balanced for long runs, and away from mains cables and motors. The Ops MCP tool is
      `cabling_interconnect_run`.

A smaller AWG number is a thicker cable. Measure the length one way, along the path of the cable. All input fields:
[cabling advisor](../cabling-advisor.md), [BOM advisor](../bom-advisor.md#signal-chain).

### Polarity

- [ ] Plus goes to plus and minus to minus, at **both** ends of every cable. No loose strand touches the other terminal.
- [ ] Every cable has a label at both ends: output, amplifier channel and driver.
- [ ] A second person traced every cable from the DAC to the driver and read it out.
- [ ] You know which polarity your crossover needs. For a sub and mains with an LR4 crossover at 80 Hz, where the mains arrive 2 ms
      later:

```sh
garage-audio phase summation - <<'EOF'
{"pair": "sub_main", "crossover_topology": "LR4", "crossover_hz": 80, "delay_ms": 2}
EOF
```

```text
Sum of sub and main at 80 Hz: -1.1 dB, 1.1 dB below an in-phase sum, -58 degrees apart
... (shortened)
  - Add 2 ms of delay to the sub channel.
... (shortened)
Verdict: partial_loss
```

**This calculates; it cannot see your cables.** It shows what a swapped cable would do if you set `"polarity_b": "inverted"`. If the sub
arrives later, a negative delay is not the answer: see [the sub arrives late](../phase-advisor.md#the-sub-arrives-late). The Ops MCP
tool is `phase_crossover_align`.

### Bi-amp only: protect the tweeters

- [ ] The metal links between the tweeter and woofer terminals are removed.
- [ ] **The tweeters stay disconnected** until every output has been identified in phase 4.
- [ ] **Each tweeter has a capacitor in series**, in the plus wire: non-polarised, and rated for the voltage of the amplifier.
- [ ] `garage-audio bom chain` has your value in `bringup_accessories.tweeter_protection_cap_uf`, and `f_protect_hz` is about two
      octaves below the crossover. Its output has no warning about the capacitor.
- [ ] You looked up the lowest crossover frequency that the maker of the tweeter allows. **800 Hz is the lowest that the software
      accepts, and too low for many tweeters.**

**The capacitor does not replace the high-pass in the DSP.** You need both. How to choose the value:
[size the capacitor](hardware-wiring-and-safety.md#size-the-capacitor).

## Phase 3: DAC and Linux host

- [ ] The host runs Linux on x86_64 with systemd, and you have root access. All requirements:
      [prerequisites](../operations/install.md#0-prerequisites).
- [ ] The DAC has an output for every driver or sub, and is plugged in and switched on. **The amplifiers stay off.**
- [ ] The host passes the checks before the installation. They change nothing and open no sound device:

```sh
garage-audio doctor --phase preinstall
```

- [ ] You fixed every `fail`, and read every `warn` and `skip`. `skip` means not checked, not fine.
- [ ] You looked at what `init` would write. It writes candidates for you to review, installs nothing and starts nothing:

```sh
garage-audio init --dry-run
garage-audio init --output ../garage-audio-setup
```

- [ ] You read `NEXT-STEPS.md` in that directory. **The candidates are not ready to install:** hashes and image ids are still
      placeholders.

### The two host-local pin files

Some values belong to one installation only, such as which DAC may be opened. They are pinned in files on the host, never in the source:

| File | What it pins | Who writes it |
|---|---|---|
| `/etc/garage-audio/audio-boot.json` | Install root, network interface, carrier address and image, and the hashes of the files that may start | You, from the candidate, in [step 7](../operations/install.md#7-frozen-inputs-and-boot-configuration) |
| `/etc/garage-audio/docker-device.json` | The one DAC that may be opened, its format, and which output drives which speaker | The [device bootstrap](../operations/install.md#5-device-bootstrap), not you |

- [ ] Both files belong to root, and no other account can write them. No agent or tool can change them.
- [ ] Nothing in them is a guess. A missing or wrong value stops the start; there is no fallback to another DAC.
- [ ] **The output order is right.** For bi-amp, the tweeters come first. A wrong order can send bass to a tweeter:
      [order of the outputs](../hardware-profiles.md#3-write-the-policy).
- [ ] Bi-amp: you [raised the tweeter floor](../hardware-profiles.md#set-the-tweeter-floor) to the minimum of your tweeter.
- [ ] **You never commit or publish these files.** They contain a serial number and addresses. Documentation and issues use
      placeholders such as `<SERIAL>` and `<audio-host>`.
- [ ] The candidates pass the check, which prints no values:

```sh
python3 scripts/check-host-config --boot-config <boot-candidate.json> --device-policy <device-policy.json>
```

Then follow the [install procedure](../operations/install.md), but **do not start the service before you have done the next section**.

## Phase 4: DSP safety and first sound

### Before any sound

- [ ] **The configuration passes the linter.** Give it a CamillaDSP configuration as JSON:

```sh
garage-audio lint-dsp check <graph.json> --speaker-mode stereo
```

| Your system | Add |
|---|---|
| Bi-amp | `--speaker-mode biamp`, `--tweeter-channel` for **every** tweeter output, and `--tweeter-hpf-floor` with the minimum of your tweeter |
| Ported sub | `--ported-sub-channel` and `--port-tuning-hz` |

- [ ] The verdict is `PASS`, and no check that your system needs is `skipped`. The linter counts outputs from 0 and knows only what you
      tell it. A complete example, with a configuration to copy:
      [lint the configuration](hardware-wiring-and-safety.md#2-lint-the-configuration).
- [ ] **You worked out a limiter for each driver**, with the real gain of your amplifier, and the plan passes the audit:

```sh
garage-audio limiter design --driver-preset bookshelf_6in --amp-power 100 --amp-gain-db 26 --safety-margin-db 3.1 \
  --json > ../limiter-plan.json
garage-audio limiter audit --plan-json ../limiter-plan.json
```

```text
Safety audit: passed
... (shortened)
```

- [ ] **You put the result to use.** The plan changes nothing. The owner writes the ceiling into the
      [tuning policy](../operations/install.md#10b-tuning-policy). One ceiling holds for all outputs, so take the lowest:
      [put it to use](dsp-workflow-end-to-end.md#put-it-to-use).

The Ops MCP tools are `dsp_lint_check`, `limiter_design` and `limiter_audit`.

### First power-on

- [ ] The [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) is done. Every level control is at minimum.
- [ ] Somebody can reach the power switch of the amplifiers at any time.
- [ ] DAC first, then the host, then the service, and the amplifiers last. **Starting the service can make sound**, because an earlier
      session can [resume by itself](../operations/install.md#9-first-start).
- [ ] Nothing hums loudly, smells or gets hot. Otherwise switch it off.

### Identify every output

**This needs a connected agent.** Do [phase 5](#phase-5-connect-an-agent) first, including the read-only audit, and then come back.

| | Garage Audio MCP | Ops MCP |
|---|---|---|
| Tool | `speaker_identify` | `dsp_identify_speaker`, on the Docker stack only |
| Needs | The running dashboard | `worker.url`, `allow_write` and `allow_measure` |

Both play three short tones on one speaker, at -30 dBFS by default and **never above -20 dBFS**. Both are refused if the
[tuning policy](../operations/install.md#10b-tuning-policy) says `"measurement": false`, as the shipped example does.

- [ ] No music is playing. Ask for one speaker at a time, and say which one you heard. The software cannot hear it.
- [ ] If a tone is too quiet, raise the amplifier a little, not the tone.
- [ ] Bi-amp: woofers first, then a cheap test speaker in place of each tweeter, and the real tweeters last:
      [the exact order](../recipes/bi-amp.md#identify-each-output).
- [ ] If the wrong driver plays, switch the amplifiers off, correct the cable and start again. **Do not press Play.**

### First calibration sweep

- [ ] The microphone has its own calibration file, and `garage-audio mic-check calibration --file <file>` passes.
- [ ] You stay in the room with a hand near the power switch, wear hearing protection, and warned everybody else.
- [ ] The agent runs `measure_noise_check`, then `measure_level_check`, and only then `measure_sweep`:
      [guided measurement](../ops-mcp-measurement.md).
- [ ] **The sweep peaks at -12 dBFS or lower.** That is a ceiling, not a target. Without a tuning policy file, the worker already stops
      at -18 dBFS. If the microphone hears too little, raise its preamp gain, not the sweep.
- [ ] You checked the result with the levels of your sweep. **This command judges numbers; it plays nothing:**

```sh
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

```text
Sweep quality: PASS
  [pass] Playback level is -18.0 dBFS, the ceiling is -12 dBFS
... (shortened)
```

- [ ] You pressed Play at a very low volume and raised it slowly. When you finish: **amplifiers off first**.

## Phase 5: Connect an agent

There are two MCP servers. Do not mix them up:

| | Garage Audio MCP | Ops MCP |
|---|---|---|
| For | Playback, volume, EQ, rooms | The planners on this page, inspection and guided measurement |
| Start | `sh scripts/dashboard-mcp` | `python -m garage_audio.ops_mcp` |
| Client entry | `garage-audio mcp-config` prints it | You write it, see below |
| Needs the running stack | Yes | No |

### Ops MCP

- [ ] The dependencies are installed, and you made a private copy of the example configuration:
      [quickstart, path 2](quickstart.md#path-2-the-ops-mcp-server-against-your-own-music-assistant-or-camilladsp).
- [ ] **For the first run, `allow_write`, `allow_playback` and `allow_measure` are `false`** in your copy. The default is `true`, and
      then changes apply directly.
- [ ] The configuration is valid. This starts no server:

```sh
.venv/bin/python -m garage_audio.ops_mcp --config /absolute/path/to/config.json --check-config
```

- [ ] The client has this entry. Claude Code reads `.mcp.json` in your project, Cursor `~/.cursor/mcp.json`:

```json
{"mcpServers": {"garage-audio-ops": {
  "command": "/absolute/path/to/garage-audio/.venv/bin/python",
  "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/config.json"],
  "cwd": "/absolute/path/to/garage-audio"}}}
```

### Garage Audio MCP, when the stack runs

- [ ] You printed the entry for your client and merged it into its file. The command changes no file:

```sh
garage-audio mcp-config --client claude-code --ssh-host '<user>@<audio-host>'
garage-audio mcp-config --client cursor --ssh-host '<user>@<audio-host>'
```

- [ ] For the full Docker stack, you added `--container garage-audio-next-dashboard`.
- [ ] No token is in a file that you commit, and you did not publish the output: it contains a path on your computer.

Other clients, HTTP and tokens: [connecting MCP clients](mcp.md).

### Your first read-only audit

- [ ] Ask the agent for these, in this order. None of them plays, changes or applies anything:

| Tool | Server | What it tells you |
|---|---|---|
| `system_capabilities` | Both | Which tools there are and which are switched on; on Ops MCP also the safety limits |
| `garage_status` | Garage Audio MCP only | The state of the system. It is the older name of `system_status`. On Ops MCP, use `get_status` |
| `diagnostics_analyze` | Both | Why there is no sound, if there is none: cause, evidence and what to do |
| `limiter_audit` | Ops MCP | Whether a limiter plan is safe. It needs a `plan`, for example from `limiter_design` |
| `power_circuit_budget` | Ops MCP | Whether the loads fit on the circuit |

A prompt to start with:

> Do a read-only audit of my Garage Audio system. Call `system_capabilities` and tell me which tools are switched on. Then call
> `get_status` and `diagnostics_analyze`. Ask me for the ratings of my speakers and amplifiers, and do not guess one. Then run
> `limiter_design` and `limiter_audit` for each driver, and `power_circuit_budget` for everything on my breaker. Explain each warning
> in one sentence. Do not apply, play or change anything.

- [ ] The planner results say `"applied": false`. You read the violations and the warnings, not only the verdict.
- [ ] To identify speakers and measure over Ops MCP, you read the [security model](../ops-mcp.md#security-model), set `allow_write` and
      `allow_measure` to `true`, restarted the server, and went back to [identify every output](#identify-every-output).

## What is verified and what is not

- The commands with output on this page were run on example values. They prove the calculation, not your wiring.
- 2.1, bi-amp, the limiter, the identification tones and measuring are tested in software only.
- The advice on outlets, cables and capacitors is general electrical practice, not tested by this project. The manuals of your devices
  and your local electrical rules come first.

## Where next

- [DSP workflow from placement to backup](dsp-workflow-end-to-end.md): the first real tuning job
- [Recipes](../recipes/README.md): the exact configuration of each layout
- [Troubleshooting](troubleshooting.md) and [sound troubleshooting](sound-troubleshooting.md): when a step fails
- [Contribute your own garage build blueprint](garage-build-blueprints.md#contribute-your-own-garage-build-blueprint)
