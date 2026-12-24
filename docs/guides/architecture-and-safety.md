# Architecture and speaker safety

One page for people who want to adopt Garage Audio, or connect an agent to it: which parts there are, how a request becomes sound,
and every fixed limit with the place that enforces it.

| You want to know | Go to |
|---|---|
| Which parts there are | [The stack](#the-stack) |
| What happens between a request and the sound | [From a request to the sound](#from-a-request-to-the-sound) |
| What an agent cannot do | [The limits](#the-limits) |
| What is not covered | [What this does not promise](#what-this-does-not-promise) |

**Status:** tested with fakes and synthetic data. Only stereo playback has been reported to work on real hardware
([status](../../README.md#status)). This page describes the Docker stack, the only supported deployment. The version with code
citations is [the architecture document](../design/architecture.md).

## The stack

```mermaid
flowchart TB
  subgraph clients["You and your agents"]
    BROWSER["Browser"]
    AGENT["Claude Desktop, Cursor,<br/>custom MCP clients"]
  end

  subgraph dash["Dashboard container"]
    WEB["Dashboard (web/)<br/>and operations API"]
    HARNESS["On-platform agent"]
    GMCP["Garage Audio MCP<br/>116 tools"]
    BRIDGE["Control bridge<br/>LIMITS: first check"]
  end

  OPS["Ops MCP server (host)<br/>145 tools"]
  PLAN["Offline planners and audits<br/>LIMITS: plans only"]

  subgraph sources["Sources"]
    SPOTIFY["Spotify Connect"]
    MA["Music Assistant"]
    AIRPLAY["AirPlay<br/>(no receiver included)"]
  end

  subgraph audio["Audio containers"]
    PW["Squeezelite + PipeWire"]
    WORKER["Device worker (no network)<br/>LIMITS: final check"]
    DSP["CamillaDSP<br/>limiter is the last step"]
  end

  DAC["USB DAC (ALSA)"]
  SPK["Amplifiers and speakers"]

  BROWSER --> WEB
  AGENT -- "stdio or HTTP" --> GMCP
  AGENT -- "stdio or HTTP" --> OPS
  WEB --> HARNESS
  WEB --> BRIDGE
  HARNESS --> BRIDGE
  GMCP --> BRIDGE
  OPS -- "worker mode" --> WEB
  OPS --> PLAN
  WEB --> PLAN
  BRIDGE -- "control socket" --> WORKER

  SPOTIFY --> MA
  AIRPLAY -.-> MA
  MA --> PW
  PW --> WORKER
  WORKER --> DSP
  DSP --> DAC
  DAC --> SPK
```

| Part | What it does |
|---|---|
| **Sources** | Spotify Connect, through its plugin in Music Assistant, is the path that has been used. **The stack includes no AirPlay receiver:** `airplay` is only a label in the [routing rules](../source-routing.md) and a latency preset in the [zone sync planner](../zone-sync.md) |
| **Audio containers** | Squeezelite plays into a private PipeWire graph without a sound card. The **device worker** takes the sound from there, runs CamillaDSP and is the only process that opens the DAC. It has no network |
| **Dashboard** | The web page in `web/`, and the typed operations behind it. The [API contract](../../API_CONTRACT.md) lists the operations, also those of the agent harness, such as `gain_staging.analyze` or `amp_match.evaluate` |
| **On-platform agent** | Optional. It [answers in the Chat page](../agent-sdk.md) with the model provider that you configure |
| **Garage Audio MCP** | The main server for an agent of your own: playback, sound, rooms, measuring, diagnosis |
| **Ops MCP** | Runs on the audio host. It adds microphone capture, guided measuring and most planners. In worker mode its changes go through the dashboard too ([two modes](../ops-mcp.md#two-modes-worker-docker-stack-and-legacy)) |
| **Offline planners** | Calculate and check plans, and apply nothing. They need only Python: no DAC, no player, no network |

## From a request to the sound

An example: an agent sets a filter with `dsp_eq_set`.

1. **Request.** The schema of the tool has no room for a boost. A value out of range is refused, not clamped.
2. **Proposal.** The control bridge reads the present configuration and sends the worker a complete new one.
3. **Validation.** The worker checks every value itself, builds the CamillaDSP configuration, and lets CamillaDSP check it. No client
   can send a CamillaDSP configuration, a path or a command to the worker.
4. **Backup and apply.** Playback stops. The worker stores the new configuration together with the one before it. There is no approval
   step.
5. **Play.** Nothing is heard until the next Play. The worker then builds the configuration again and checks the finished
   result: the outputs, the headroom, the limiter as the last step and, for bi-amp, the tweeter high-pass. If one is missing, it does not
   open the DAC.
6. **Undo.** `dsp_revert` goes back to the stored configuration.

**The backup is automatic, the undo is a call.** The worker keeps one earlier configuration, and `dsp_revert` uses it up. To keep
more, save a [snapshot](../agent-tools.md#speaker-alignment-and-snapshots). Volume, playback and room changes have no undo.
A change reverts by itself only as a trial, when the ops server runs with
[`require_approval`](../ops-mcp.md#trial-and-automatic-revert-dead-man).

A plan of a planner takes none of these steps. It says `"applied": false`, and the worker does not run the audits of the planners.

## The limits

**Fail closed** means that what is missing, unreadable or out of range counts as unsafe. The worker refuses it, and an audit reports
a violation.

| Scope | Meaning |
|---|---|
| **Live DSP** | Enforced by the device worker on the Docker stack, for every client. No tool can raise it |
| **Planners** | Enforced on calculated or imported plans only. Nothing that plays is checked by it |
| **Both** | Enforced in both places, with the values given for each |

### Sound and speakers

| Limit | Value on the live DSP | Value in the planners | Scope | More |
|---|---|---|---|---|
| **EQ only cuts** | Each filter from -12 to 0 dB, at most 6 per speaker | No filter gain above 0 dB | Both | [Configuration](../audio-configuration.md#runtime-correction-contract), [target curves](../target-curves.md#safety-limits) |
| **Shelf Q** | 0.4 to 0.7071, and at most one low and one high shelf per speaker | Loudness planner: at most 0.707. The crossover and limiter audits accept no shelf | Both | [Shelves](../agent-tools.md#shelves), [loudness audit](../loudness-planner.md#safety-audit) |
| **No overshoot of all filters together** | Not calculated: the shelf Q above rules out an overshoot | Loudness audit: the response at 401 frequencies, from 1 Hz to 0.49 times the sample rate, may not exceed 0 dB by more than 0.01 dB | Planners | [Loudness audit](../loudness-planner.md#safety-audit) |
| **Q of high-pass and low-pass** | Fixed by the crossover type; a client cannot set it | Limiter audit: above 0 and at most 0.7072 for a `Biquad` high-pass or low-pass. Crossover audit: above 0 and at most 1.5 | Both | [Filter types](../crossover-advisor.md#filter-types) |
| **Trims only cut** | -24 to 0 dB | At most 0 dB | Both | [Configuration](../audio-configuration.md#role-based-topologies), [gain staging](../gain-staging.md#safety-audit) |
| **Headroom** | At least 6 dB is taken off before the filters | - | Live DSP | [Configuration](../audio-configuration.md) |
| **Limiter** | Always the last step on every output, at -12 to -0.1 dBFS (default -1). No "off" | A ceiling of at most 0 dBFS. In the limiter audit also no higher than the driver takes, and last on every channel | Both | [Limiter advisor](../limiter-advisor.md#safety-audit) |
| **Tweeter high-pass** | Bi-amp: required, 800 to 8000 Hz. The owner can raise the floor. Without one, a bi-amp system does not play | At least 800 Hz. Crossover audit: also at least twice the resonance `fs_hz`, if given, and 12 dB/octave | Both | [Tweeter protection](../crossover-advisor.md#tweeter-protection), [owner's floor](../hardware-profiles.md#set-the-tweeter-floor) |
| **Ported sub, subsonic high-pass** | **Not checked: the worker does not know the port.** Subs get a general high-pass at 20 Hz by default, which the owner can set from 10 to 40 Hz or switch off | Required for a sub declared as ported, with order 2 or higher. Lowest corner: 0.75 times the port tuning in the limiter audit, 0.665 times in the crossover and multi-sub audits | Planners | [Limiter advisor](../limiter-advisor.md#high-pass-filters), [multi-sub](../multisub-optimizer.md#subsonic-protection), [crossover](../crossover-advisor.md#ported-subs) |
| **Delays are never negative** | 0 to 20 ms per speaker or sub | Multi-sub: 0 to 25 ms. Zone sync: 0 to 1000 ms. Crossover: 0 or more | Both | [Subwoofer delay](../crossover-advisor.md#subwoofer-delay), [zone sync](../zone-sync.md#safety-audit) |

### Test signals and time

| Limit | Value | Scope | More |
|---|---|---|---|
| **Measurement signals** | Peak at -12 dBFS or lower. The owner's policy can only lower that; without a policy file the worker stops at -18 dBFS. In [measurement QA](../measurement-qa.md#sweep-quality), a sweep played above -12 dBFS fails | Both | [Worker-run signals](../audio-configuration.md#worker-run-measurement-signal) |
| **Speaker-identify tones** | -20 dBFS or lower. The worker chooses the frequency, so that a tweeter gets no low tone | Live DSP | [Agent tools](../agent-tools.md) |
| **Play time** | Music stops after 4 hours (240 minutes). No timer, scene or rule extends it, and none can be set to more than 240 minutes. A new Play after a stop starts a new 4 hours | Both | [Quiet hours](../playback-schedules.md#safety), [routing](../source-routing.md) |

### Amplifier and cable

The worker does not know your amplifier. Only the planners check this, from the data sheet values that you enter.

| Limit | Value | Scope | More |
|---|---|---|---|
| **Amplifier load** | A load below the minimum impedance of the amplifier always fails | Planners | [Amplifier matching](../amp-matching.md#load) |
| **Amplifier input** | A DAC that can overdrive the input fails, unless a trim or a pad prevents it | Planners | [Gain staging](../gain-staging.md#safety-audit) |
| **Mono sum** | Inputs added together must stay at or below 0 dBFS | Planners | [Gain staging](../gain-staging.md#safety-audit) |

### Changes and access

| Rule | What holds | More |
|---|---|---|
| **Direct changes** | An agent applies changes without asking, inside the limits. The DSP configuration before the change is kept automatically | [Agent tools](../agent-tools.md#what-needs-approval) |
| **No root for the tools** | No tool needs root or `sudo`, and the ops server should never run as root. The worker, the dashboard and the ops server run without it | [Privileges](../ops-mcp.md#privileges-the-server-account-needs) |
| **The owner decides** | A root-owned policy file can switch off DSP changes and measurements for every client. If the file is unusable, both are refused, and playback too | [Owner switch](../../README.md#agent-tuning) |

**Where root is still involved:**

- Installing the stack, and the service that starts and guards the containers, need root.
- `scripts/dashboard-mcp`, the usual way to reach the Garage Audio server from another computer, runs `docker exec` over SSH. **An
  account that may do that is equivalent to root on that host.** [MCP over HTTP](mcp.md#over-http) with a token avoids it.
- `get_containers` in the ops server needs the Docker socket, which is also equivalent to root. Restarting the audio service needs a
  narrow system permission. Without these, only the matching tools stop working.
- With the optional `require_approval`, a person writes the approval as root. The agent cannot.

### Two details for reviewers

- **0.7071 and 0.707.** The worker has `SHELF_LIMITS` in `garage_audio/audio_config.py`, the loudness planner `SHELF_MAX_Q` in
  `garage_audio/loudness_planner.py`. Both are just below 1/√2, where a shelf starts to overshoot. A shelf with a Q of 0.7071 is
  accepted by the worker, but not by the loudness audit.
- **A Q above 0.7072 boosts at the corner.** Since PR #91, the limiter audit allows a `Biquad` high-pass or low-pass a Q of at most
  0.7072 (`MAX_PASS_Q` in `garage_audio/limiter_advisor.py`), so such a filter cannot rise above its pass band. The crossover audit
  still allows up to 1.5, because one steep section of a fourth-order Butterworth filter needs a Q of 1.31. A single high-pass with
  a Q of 1.5 rises about 4 dB at its corner, and the crossover audit accepts it. The worker is not affected, because no client can
  set that Q.

## What this does not promise

- **Not a loudness limit.** The limits bound the digital signal. The amplifier and the speakers decide how loud -12 dBFS is. They do not
  protect your hearing.
- **Not full protection of a driver.** The limiter clips peaks. It does not stop sustained power, wrong wiring or a wrong amplifier
  setting. The worker does not know the port of your sub or the resonance of your tweeter, which may need far more than 800 Hz.
- **Not verified on real hardware.** The limits are tested in software. Measuring, corrections, subs, bi-amp and the limiter have not been
  confirmed with speakers.
- **Not the same in legacy mode.** Without the worker, the ops server writes to a CamillaDSP of your own and has
  [limits of its own](../ops-mcp.md#speaker-protection-limits). It refuses to remove or weaken a limiter that is there, but does not add
  one, does not require a tweeter high-pass, and has no worker that ends playback after 4 hours. Only there can an owner who turns on
  `require_approval` allow a boost.
- **A passed audit is not a measurement.** It says that the numbers of a plan are within the limits, if the values that you entered are
  right.

How the limits are tested against an agent: [evaluating an agent](agent-evaluation.md). If a value gets past a limit, stop the
sound and [report it](../../SECURITY.md#reporting-a-vulnerability).

## Related

- [Connect an AI agent](agent-integration.md): client entries and walkthroughs
- [Adopt or integrate Garage Audio](open-source-adoption.md): who it suits, and a sandbox without hardware
- [Connecting MCP clients](mcp.md): every endpoint, token and tool
- [Real-world use-case cookbook](use-cases.md) and [hardware blueprints](hardware-setups.md)
- [Troubleshooting](troubleshooting.md): symptoms, causes and fixes
