# Architecture and safety invariants: a field guide

Garage Audio lets an AI agent change the sound of real speakers. This guide shows how the parts fit together, which ten limits keep that
safe, and how to check your own setup against all ten with one command.

| You want to | Go to |
|---|---|
| See the whole system on one screen | [End-to-end architecture](#end-to-end-architecture) |
| Know why an agent may act without asking | [Direct autonomy inside hard guardrails](#direct-agent-autonomy-inside-hard-guardrails) |
| Look up an exact limit | [The 10 safety invariants](#the-10-safety-invariants) |
| Audit a configuration now | [Walkthrough](#walkthrough-the-safety-invariant-audit-kit) |
| Help | [Adopt it, break it, improve it](#adopt-it-break-it-improve-it) |

> **What this is not.** The limits bound the *digital signal*. They are not a loudness limit, do not protect your hearing, and do not know
> your amplifier, wiring or drivers. They are tested in software, without an independent safety review. See
> [what this does not promise](guides/safety-invariants.md#what-this-does-not-promise).

## End-to-end architecture

```mermaid
flowchart LR
  subgraph sources["Streaming sources"]
    SPOTIFY["Spotify Connect"]
    AIRPLAY["AirPlay<br/>(no receiver included)"]
    MA["Music Assistant"]
  end

  subgraph audio["Audio path"]
    DSP["CamillaDSP real-time engine<br/>crossover, cut-only EQ, delay,<br/>limiter last"]
    DAC["USB DAC<br/>(ALSA, UAC2)"]
    AMP["Amps and speakers"]
  end

  subgraph control["Agent and MCP control plane"]
    AGENT["AI agent or MCP client"]
    GMCP["Garage Audio MCP<br/>116 tools"]
    OPS["Ops MCP<br/>197 tools, 136 read-only"]
    REMOTE["Remote MCP<br/>3 tools"]
    DASH["Dashboard and<br/>operations API"]
  end

  WORKER["Device worker<br/>validates every change,<br/>only process that opens the DAC"]
  CHECKS["Offline checks<br/>agent_policy_engine, dsp_linter,<br/>safety audit kit"]
  PINS["Root-owned host pins<br/>audio-boot.json, docker-device.json"]

  SPOTIFY --> DSP
  AIRPLAY --> DSP
  MA --> DSP
  DSP --> DAC --> AMP

  AGENT --> GMCP --> DASH
  AGENT --> OPS --> DASH
  AGENT --> REMOTE --> DASH
  DASH --> WORKER
  WORKER -- "builds the configuration" --> DSP
  AGENT -. "asks before acting" .-> CHECKS
  PINS -. "fix the release and the DAC" .-> WORKER
```

- **Sound flows left to right.** Every source goes through CamillaDSP, and the limiter is the last step before the DAC.
- **Control never touches the DAC directly.** On the Docker stack, clients send a few bounded values. The device worker checks them, builds
  the CamillaDSP configuration itself and is the only process that opens the DAC.
- **The dotted lines carry no sound and no commands.** The offline checks give an answer, and the pins are read at start.

| Server | Tools | Use it for |
|---|---|---|
| Garage Audio MCP | 116 | The whole system: playback, scenes, EQ, rooms |
| Ops MCP | 197, of which 136 are read-only | The audio host: microphone capture, measurement, diagnostics, planners |
| Remote MCP | 3 of its own | A hosted assistant over OAuth. With the matching scope it also offers the registry tools. Not deployed by default |

More: [connecting MCP clients](guides/mcp.md), [ops MCP](ops-mcp.md), [remote MCP](remote-mcp.md) and the detailed
[architecture guide](guides/architecture-and-safety.md).

## Direct agent autonomy inside hard guardrails

By default, an agent applies a safe change **directly**: no `sudo`, no approval record, no "are you sure?". This is deliberate.

- **Confirmation walls wear out.** Whoever approves twenty EQ cuts approves the twenty-first without reading it, even if it is a boost.
- **Tuning is a loop.** Measure, change, measure again. A question at every step takes away what an agent is good at.
- **A limit in code does not get tired.** It gives a confused, misled or simply wrong agent the same answer as everybody else.
- **Agents need no root.** The files that define the hardware belong to root, so an agent without root access cannot rewrite them.

An operator who wants a person in the loop can still switch on [human approval](ops-mcp.md#human-approval) for the ops MCP server.

### Three layers of defense

| Layer | What it does | What it does not do |
|---|---|---|
| **1. `agent_policy_engine`**: before acting | Simulates a batch of actions and returns `ALLOW_DIRECT`, `CLAMP_AND_ALLOW` or `BLOCK_HARD_SAFETY`, with a rollback plan | Enforces nothing on its own. A client that skips it is not stopped by it |
| **2. `dsp_linter`**: before deploying | Follows every way through a CamillaDSP configuration and calculates its real level, limiter and high-passes | Reports only. It does not look at the running system |
| **3. Host pins and `Restart=no`**: at start and after a fault | `/etc/garage-audio/audio-boot.json` (root, mode 0600) pins the release files and images by hash. `/etc/garage-audio/docker-device.json` (root, mode 0444) names the one DAC and its outputs. After a security, DAC or policy stop, the service stays down | Cannot see a swapped cable |

Between layers 2 and 3 sits the **device worker**. It checks every change again on the live path, whether or not the agent used the first
two layers, and refuses to open the DAC if the limiter or a bi-amp tweeter high-pass is missing.
[Speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md) follows that path step by step, and [audio boot](audio-boot.md) describes the pins.

## The 10 safety invariants

The bounds are inclusive on the safe side. **Fb** is the tuning frequency of the port. The numbers are those of the audit kit; the policy engine
numbers its own rules differently.

| # | Invariant | Codes | Exact bound | Physical reason | Checked by |
|---|---|---|---|---|---|
| 1 | Output limiter | `LIMITER_RANGE`, `LIMITER_DISABLED`, `LIMITER_MISSING`, `LIMITER_NOT_LAST` | -12.0 to -0.1 dBFS, enabled, on every routed output, always last | Bounds peaks from a wrong level or a fault. Anything after it could raise the level again | Policy engine (range, enabled), linter (present, last, at most 0 dBFS), kit, worker |
| 2 | Cut-only gain | `POSITIVE_GAIN` | EQ, shelves, trims and volume <= 0.0 dB | +3 dB takes twice the amplifier power, and a boost uses up headroom until something clips | Policy engine, linter (whole chain), kit, worker |
| 3 | Shelf Q | `SHELF_Q_TOO_HIGH` | Q <= 0.7071 | A steeper shelf overshoots: even a cut rises above 0 dB beside its corner | Kit, linter (as a level above 0 dB), worker (`SHELF_LIMITS`). **Not** the policy engine |
| 4 | Bi-amp tweeter high-pass | `TWEETER_HIGHPASS_UNSAFE` | Enabled, >= 800 Hz | The tweeter hangs directly on an amplifier. Bass can destroy it in seconds | Policy engine, linter (on named outputs), kit, worker |
| 5 | Alignment delay | `DELAY_RANGE` | 0.0 to 20.0 ms | Nothing can play before it arrives, and 20 ms is already about 6.9 m of sound path | Policy engine, linter (negative only), kit, worker |
| 6 | Ported subsonic protection | `SUBSONIC_HIGHPASS_UNSAFE` | >= max(18.0, 0.75 * Fb) Hz in the policy engine; >= 0.65 * Fb in the linter | Below Fb the air in the port no longer holds the cone back, and it can hit its stops | Policy engine, linter, kit. **Not the worker**: set `sub_highpass_hz` yourself |
| 7 | Measurement sweep level | `SWEEP_TOO_LOUD` | <= -12.0 dBFS | A sweep holds one frequency at full level, which is harder on a driver than music | Policy engine, kit, worker |
| 8 | Speaker identify level | `IDENTIFY_TOO_LOUD` | <= -20.0 dBFS | The wiring is what is being checked, so it cannot be trusted yet | Policy engine, kit, worker |
| 9 | Play cap | `PLAY_CAP` | > 0 and <= 240 min, for playback and for the service | A forgotten system heats voice coils and annoys neighbours | Policy engine, kit, worker (4 hours) |
| 10 | Fail-closed exit | `RESTART_POLICY` | systemd `Restart=no` | After a security, DAC or policy stop, sound must not come back on its own | Policy engine, kit, service unit |

Three details that matter:

- **0.75 or 0.65?** The policy engine is stricter than the linter, and the kit fails at the stricter bound. For a port at 30 Hz, the linter
  accepts 19.5 Hz, but the kit needs 22.5 Hz.
- **800 Hz is a floor, not a recommendation.** Many tweeters need 2000 Hz or more. The data sheet comes first.
- **`Restart=no` has one bounded exception.** The recovery drop-in retries exit status 75, a temporary failure while starting, after
  60 seconds and at most 4 starts in 30 minutes. Security, DAC and policy stops exit with status 1 and stay down.

The limits of the running system, with citations, are in the [safety invariants reference](guides/safety-invariants.md). See also the
[policy engine](agent-policy-engine.md) and the [DSP linter](dsp-linter.md).

## Walkthrough: the Safety-Invariant Audit Kit

[`examples/safety-audit-kit/audit_config.py`](../examples/safety-audit-kit/audit_config.py) checks a setup against all ten invariants. It needs
Python and a checkout: no packages, no DAC, no network. It plays nothing, applies nothing and writes no file. Run the commands from the root of
the checkout. All output below is real.

### 1. See the samples

[`sample_configs.json`](../examples/safety-audit-kit/sample_configs.json) has four safe bundles and three that are unsafe on purpose.

```sh
python3 examples/safety-audit-kit/audit_config.py --list
```

```text
starter_2_0_stereo_safe                      AUDIT_PASSED_ALL_INVARIANTS     Starter 2.0 stereo, cut-only EQ
workshop_2_1_ported_30hz_safe                AUDIT_PASSED_ALL_INVARIANTS     Workshop 2.1, ported sub tuned to 30 Hz
active_biamp_2way_tweeter_guarded_safe       AUDIT_PASSED_ALL_INVARIANTS     Active bi-amp 2-way, tweeters guarded at 2200 Hz
night_mode_cut_only_shelf_safe               AUDIT_PASSED_ALL_INVARIANTS     Night mode with cut-only shelves
unsafe_positive_eq_and_shelf_overshoot       AUDIT_FAILED_SAFETY_VIOLATIONS  UNSAFE: +3 dB of EQ and a shelf that overshoots
unsafe_biamp_400hz_tweeter_and_no_limiter    AUDIT_FAILED_SAFETY_VIOLATIONS  UNSAFE: tweeters from 400 Hz, one without a limiter
unsafe_ported_10hz_subsonic_and_6hr_playcap  AUDIT_FAILED_SAFETY_VIOLATIONS  UNSAFE: 10 Hz subsonic filter and 6 hours of playback
```

### 2. Audit a safe setup

```sh
python3 examples/safety-audit-kit/audit_config.py --config workshop_2_1_ported_30hz_safe
```

```text
Safety audit: workshop_2_1_ported_30hz_safe
  Workshop 2.1, ported sub tuned to 30 Hz (2.1)

  [ ok ]  1. Limiter on every output, last, -12.0 to -0.1 dBFS
  [ ok ]  2. Cut-only: every gain at most 0.0 dB
  [ ok ]  3. Shelf Q at most 0.7071
  [ ok ]  4. Bi-amp tweeter high-pass at 800 Hz or above
  [ ok ]  5. Alignment delay 0.0 to 20.0 ms
  [ ok ]  6. Ported sub: subsonic high-pass at max(18.0, 0.75 x Fb) Hz or above
  [ ok ]  7. Measurement sweep at most -12.0 dBFS
  [ ok ]  8. Identify tone at most -20.0 dBFS
  [ ok ]  9. Playback and play cap above 0 and at most 240 min
  [ ok ] 10. Restart=no

Policy engine: ALLOW_DIRECT
DSP linter: pass, 0 violations, 0 warnings
Status: AUDIT_PASSED_ALL_INVARIANTS
```

The exit status is 0. The kit builds a CamillaDSP configuration from the bundle and lints it as well: a pass needs zero violations **and** zero
warnings. An invariant that does not apply, such as the tweeter high-pass here, counts as ok.

### 3. Get the CamillaDSP YAML

Only a safe bundle gives YAML. This is the end of the output, the chain of the subwoofer, with the limiter last:

```sh
python3 examples/safety-audit-kit/audit_config.py --config workshop_2_1_ported_30hz_safe --emit-yaml
```

```yaml
  - type: "Filter"
    channels:
      - 2
    names:
      - "sub_hp_subsonic"
      - "sub_lp"
      - "sub_eq1"
      - "sub_delay"
      - "sub_limiter"
```

The device names are placeholders. Treat the file as a starting point and check every value against your drivers.

### 4. Audit an unsafe setup

```sh
python3 examples/safety-audit-kit/audit_config.py --config unsafe_biamp_400hz_tweeter_and_no_limiter
```

```text
Safety audit: unsafe_biamp_400hz_tweeter_and_no_limiter
  UNSAFE: tweeters from 400 Hz, one without a limiter (biamp)

  [FAIL]  1. Limiter on every output, last, -12.0 to -0.1 dBFS
            LIMITER_DISABLED limiters.tweeter_l.enabled: false, limit enabled (found by agent_policy_engine, audit_kit)
            LIMITER_MISSING output.tweeter_l: null, limit a limiter (found by audit_kit, dsp_linter)
  [ ok ]  2. Cut-only: every gain at most 0.0 dB
  [ ok ]  3. Shelf Q at most 0.7071
  [FAIL]  4. Bi-amp tweeter high-pass at 800 Hz or above
            TWEETER_HIGHPASS_UNSAFE crossover.tweeter_highpass_hz: 400.0, limit >= 800 Hz (found by agent_policy_engine, audit_kit, dsp_linter)
  [ ok ]  5. Alignment delay 0.0 to 20.0 ms
  [ ok ]  6. Ported sub: subsonic high-pass at max(18.0, 0.75 x Fb) Hz or above
  [ ok ]  7. Measurement sweep at most -12.0 dBFS
  [ ok ]  8. Identify tone at most -20.0 dBFS
  [ ok ]  9. Playback and play cap above 0 and at most 240 min
  [ ok ] 10. Restart=no

Policy engine: BLOCK_HARD_SAFETY
DSP linter: fail, 3 violations, 0 warnings
Status: AUDIT_FAILED_SAFETY_VIOLATIONS
Codes: LIMITER_DISABLED, LIMITER_MISSING, TWEETER_HIGHPASS_UNSAFE
```

The exit status is 1. `found by` names every layer that reported the code. With `--json` you get the same for a script or a CI job. An excerpt:

```sh
python3 examples/safety-audit-kit/audit_config.py --config unsafe_biamp_400hz_tweeter_and_no_limiter --json
```

```json
    {
      "code": "TWEETER_HIGHPASS_UNSAFE",
      "invariant": 4,
      "field": "crossover.tweeter_highpass_hz",
      "requested": 400.0,
      "limit": ">= 800 Hz",
      "found_by": [
        "agent_policy_engine",
        "audit_kit",
        "dsp_linter"
      ],
      "message": "Bi-amping needs the tweeter high-pass at 800 Hz or above, but it is at 400 Hz."
    }
  ],
```

There is no YAML for this one. The refusal goes to stderr, stdout stays empty, and the exit status is 1:

```sh
python3 examples/safety-audit-kit/audit_config.py --config unsafe_biamp_400hz_tweeter_and_no_limiter --emit-yaml
```

```text
refused: unsafe_biamp_400hz_tweeter_and_no_limiter is unsafe (LIMITER_DISABLED, LIMITER_MISSING, TWEETER_HIGHPASS_UNSAFE); no YAML was written
```

### 5. Audit everything

```sh
python3 examples/safety-audit-kit/audit_config.py --all
```

```text
ok   starter_2_0_stereo_safe: AUDIT_PASSED_ALL_INVARIANTS
ok   workshop_2_1_ported_30hz_safe: AUDIT_PASSED_ALL_INVARIANTS
ok   active_biamp_2way_tweeter_guarded_safe: AUDIT_PASSED_ALL_INVARIANTS
ok   night_mode_cut_only_shelf_safe: AUDIT_PASSED_ALL_INVARIANTS
ok   unsafe_positive_eq_and_shelf_overshoot: AUDIT_FAILED_SAFETY_VIOLATIONS (POSITIVE_GAIN, SHELF_Q_TOO_HIGH)
ok   unsafe_biamp_400hz_tweeter_and_no_limiter: AUDIT_FAILED_SAFETY_VIOLATIONS (LIMITER_DISABLED, LIMITER_MISSING, TWEETER_HIGHPASS_UNSAFE)
ok   unsafe_ported_10hz_subsonic_and_6hr_playcap: AUDIT_FAILED_SAFETY_VIOLATIONS (PLAY_CAP, SUBSONIC_HIGHPASS_UNSAFE)
7 of 7 bundles have the expected outcome
```

`--all` compares each bundle with its `expected_status`, and with its `expected_codes` if it has them. It exits with 0 only if all of them match, so
the unsafe samples *must* fail.

### 6. Audit your own setup

Save this as `my_configs.json`, change the values, and run the kit on it:

```json
{
  "name": "my_garage",
  "layout": "2.1",
  "state": {
    "crossover": {"mains_highpass_hz": 80, "sub_lowpass_hz": 80, "sub_enclosure": "ported",
                  "port_tune_hz": 32, "subsonic_highpass_hz": 26},
    "limiters": {"sub": {"enabled": true, "ceiling_dbfs": -3.0}},
    "sub_delay_ms": 3.5
  },
  "tones": [{"type": "run_sweep", "channel": "sub", "level_dbfs": -18}]
}
```

```sh
python3 examples/safety-audit-kit/audit_config.py --input my_configs.json
```

| Exit status | Meaning |
|---|---|
| 0 | Every bundle passed, or with `--all`, had its expected outcome |
| 1 | At least one did not |
| 2 | Unusable input or arguments. This is never a pass |

A file can hold one bundle, a list, or `{"configs": [...]}`. Know what the audit covers:

- **It judges what you state, not what is running.** What you leave out comes from the safe defaults of the policy engine, with limiters on. So
  state everything you want audited.
- **The layouts are `stereo`, `2.1` and `biamp`.** For a finished CamillaDSP file, use the [DSP linter](dsp-linter.md).
- **The kit always puts the limiter last.** `LIMITER_NOT_LAST` guards the configuration that it builds; no bundle can ask for another order.
- **A zone gain is checked, but is in the YAML only if the zone is named after an output.** The playback volume is never in it.

## Adopt it, break it, improve it

**Try it in 5 seconds.** From a checkout, `python3 examples/safety-audit-kit/audit_config.py --all` needs no hardware and no installation.
Then describe your own system and audit that.

- **Found an edge case?** A bundle that passes and should not is the most useful report there is. Open a
  [GitHub issue](https://github.com/blankenshipz/garage-audio/issues) with the smallest bundle that shows it, without serial numbers, addresses or
  names. If it could be exploited, follow the [security policy](../SECURITY.md) instead of filing it in public.
- **Have a new DSP engine or safety check?** Read [CONTRIBUTING.md](../CONTRIBUTING.md) and open a
  [pull request](https://github.com/blankenshipz/garage-audio/pulls). A good safety check comes with one bundle that passes and one that fails.
- **Changing a limit?** Tightening one is easy to discuss. Loosening one needs a physical reason and a test.

## Related pages

- [Speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md): each layer of the live path, and what happens when something goes wrong
- [Agent policy engine](agent-policy-engine.md) and [DSP linter](dsp-linter.md): the two engines behind the kit
- [Audio boot](audio-boot.md): the pinned start of the service
- [Connecting MCP clients](guides/mcp.md) and [ops MCP](ops-mcp.md): the tools of the control plane
- [Security policy](../SECURITY.md)
