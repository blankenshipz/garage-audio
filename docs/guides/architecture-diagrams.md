# Architecture in four diagrams

Four pictures of Garage Audio: how the sound travels, how an agent gets in, how a room correction is made, and what happens when
something goes wrong. Each one has a short walkthrough and links to the page with the details.

| You want to know | Go to |
|---|---|
| What the sound passes on its way to the speakers | [1. Signal chain](#1-signal-chain-and-speaker-protection) |
| What an MCP client can reach, and through which part | [2. Control plane](#2-agents-and-the-control-plane) |
| How a measurement becomes a correction | [3. Measurement loop](#3-measurement-and-room-tuning-loop) |
| What is closed to the network, and what stays stopped after a fault | [4. Faults and security](#4-faults-and-the-security-boundary) |

**Status:** tested with fakes and synthetic data. Only stereo playback has been reported to work on real hardware. The limiter, bi-amp,
subs and measuring have not been confirmed on real speakers ([status](../../README.md#status)).

## How to read these diagrams

- **They show the Docker stack**, the only supported deployment. Where the older [legacy mode](../ops-mcp.md#two-modes-worker-docker-stack-and-legacy)
  appears, it is labelled.
- **A solid arrow** is a path that exists. **A dotted arrow** is optional, legacy or not included. **An arrow that ends in a cross** is
  a path that is refused or must never be made.
- **A box is a role, not always a program of its own.** One container can hold several boxes.
- **"Live" and "advisor" are different things.** The device worker enforces a live limit on everything that plays. An advisor only
  judges the numbers that you give it. The [safety invariants](safety-invariants.md#how-to-read-this-page) say which is which for every limit.
- **The diagrams leave things out.** If one disagrees with the code, the code is right: please
  [open an issue](https://github.com/blankenshipz/garage-audio/issues).

## 1. Signal chain and speaker protection

From the source to the speaker. The numbered steps are the real order of the CamillaDSP pipeline.

```mermaid
flowchart TB
  SPOTIFY["Spotify Connect"]
  AIRPLAY["AirPlay<br/>(no receiver included)"]

  subgraph carrier["Carrier network namespace"]
    MA["Music Assistant"]
    subgraph transport["Transport container, no sound card"]
      SQ["Squeezelite"]
      PW["PipeWire sink<br/>garage_music"]
    end
  end

  subgraph worker["Device worker container, no network"]
    CAP["Capture<br/>pw-record"]
    subgraph camilla["CamillaDSP pipeline"]
      S1["Step 1: headroom<br/>-60 to -6 dB"]
      S2["Step 2: route to outputs"]
      S3["Step 3: crossover<br/>bi-amp tweeter HPF, min 800 Hz"]
      S4["Step 4: protective high-pass<br/>subs, 20 Hz by default"]
      S5["Step 5: trim and delay<br/>max 0 dB, min 0 ms"]
      S6["Step 6: cut-only EQ<br/>-12 to 0 dB"]
      S7["Step 7: final limiter<br/>-12 to -0.1 dBFS"]
    end
  end

  DAC["USB DAC"]
  AMP["Amplifiers"]
  SPK["Speakers"]

  SPOTIFY --> MA
  AIRPLAY -.-> MA
  MA --> SQ
  SQ --> PW
  PW -- "shared PipeWire socket" --> CAP
  CAP -- "pipe" --> S1
  S1 --> S2 --> S3 --> S4 --> S5 --> S6 --> S7
  S7 -- "ALSA hardware device" --> DAC
  DAC --> AMP --> SPK
```

1. **Source.** Spotify Connect, through its plugin in Music Assistant, is the path that has been used. **The stack includes no AirPlay
   receiver:** `airplay` is only a label in the [routing rules](../source-routing.md) and a preset in the
   [zone sync planner](../zone-sync.md).
2. **Transport.** Music Assistant plays to Squeezelite inside a private network namespace, called the carrier. Squeezelite plays into a
   PipeWire sink. This container sees no sound card.
3. **Handover.** The device worker has no network. It reaches PipeWire through a socket on a shared volume, records the sink with
   `pw-record`, and pipes the samples into CamillaDSP. **No ALSA loopback device is involved.** The ALSA name `garage_music` in
   `config/asound.conf` only leads Squeezelite to PipeWire.
4. **Headroom and routing** (steps 1 and 2). At least 6 dB is taken off first. Then each output gets its signal; a sub gets left plus right
   by default.
5. **Crossover** (step 3). Only with a sub or bi-amp. A bi-amp tweeter must have a high-pass from 800 to 8000 Hz. Without one, the system
   does not play. 800 Hz is the lowest corner that is accepted, **not a recommendation**.
6. **Protective high-pass** (step 4). Subs get one at 20 Hz by default. The owner can set it from 10 to 40 Hz or switch it off, and can add
   one for the mains. **The worker does not know whether a sub is ported.** Only the advisors compare the filter with the port tuning.
7. **Trim, delay and EQ** (steps 5 and 6). A trim goes from -24 to 0 dB, a delay from 0 to 20 ms. The correction has at most 6 filters per
   speaker, and none of them can boost.
8. **Limiter** (step 7). Always last, on every routed output, at -1 dBFS by default. There is no "off". It clamps peaks and does not stop
   sustained power.
9. **Checked twice.** The compiler builds this order. Just before the DAC opens, the worker checks the finished result again: outputs,
   headroom, limiter and, for bi-amp, the tweeter high-pass. If one is wrong, the DAC stays closed.
10. **Out.** The device worker is the only process that opens the DAC. It runs CamillaDSP as its child, starts it muted, and unmutes only
    after reading that state back. Everything after the DAC, such as the amplifier gain and the wiring, is up to you.

In the code: `compile_graph` in `garage_audio/audio_config.py` and `hardware_graph` in `garage_audio/audio_device.py`.

More: [audio path](../design/architecture.md#3-audio-path), [audio configuration](../audio-configuration.md#runtime-correction-contract),
[the limits](architecture-and-safety.md#the-limits), [bi-amp wiring](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters).

## 2. Agents and the control plane

Two MCP servers, one way to the sound. The planners stand beside that way: they calculate, and change nothing.

```mermaid
flowchart TB
  CLIENTS["MCP clients<br/>Claude Desktop, Cursor, Claude Code"]
  BROWSER["Browser"]

  subgraph host["Audio host"]
    OPS["Ops MCP server<br/>garage_audio.ops_mcp<br/>188 tools, 127 read-only"]
  end

  subgraph dash["Dashboard container"]
    GMCP["Garage Audio MCP server<br/>garage_audio.mcp_server<br/>116 tools"]
    AGENT["On-platform agent<br/>(optional)"]
    API["Dashboard operations<br/>and control bridge"]
  end

  PLAN["Offline planners and dsp_linter<br/>standard library, apply nothing"]
  WORKER["Device worker<br/>checks every value again"]
  STATE["Accepted configuration<br/>plus the one before it"]
  DSP["CamillaDSP<br/>as a child of the worker"]
  LEGACY["Legacy only:<br/>your own CamillaDSP"]

  CLIENTS -- "stdio or HTTP" --> OPS
  CLIENTS -- "stdio over SSH, or HTTP" --> GMCP
  BROWSER --> API
  BROWSER -- "Chat page" --> AGENT
  GMCP --> API
  AGENT --> API
  OPS -- "worker mode" --> API
  OPS --> PLAN
  API --> PLAN
  API -- "control socket" --> WORKER
  WORKER -- "stores" --> STATE
  STATE -- "dsp_revert" --> WORKER
  WORKER -- "at the next Play" --> DSP
  OPS -. "legacy mode, websocket" .-> LEGACY
```

1. **Connect.** The [Garage Audio MCP server](mcp.md#garage-audio-mcp) is the main one: playback, sound, rooms, diagnosis. The
   [ops MCP server](../ops-mcp.md), started with `python -m garage_audio.ops_mcp`, runs on the audio host and adds microphone capture,
   guided measuring and most planners. The diagram shows the Garage Audio server over stdio, inside the dashboard container. Over HTTP it can
   also run next to it on the host.
2. **The on-platform agent is a third way in.** It lives in the dashboard, is off until you configure a provider, and uses the tools of
   the Garage Audio server. It does not go through the ops server. An outside agent can hand it a request with `agent_ask`.
3. **Plan.** The planners and the [DSP linter](../dsp-linter.md) need only Python: no DAC, no player, no network. A plan says
   `"applied": false`. **The worker does not run the audits of the planners.**
4. **Change.** A change goes through the dashboard to the worker as a small set of numbers. No client can send a CamillaDSP
   configuration, a path or a command. The worker checks every value and refuses what is out of range.
5. **No approval step by default.** A valid change applies directly. Playback stops, and the new sound is heard at the next Play. The
   owner can tighten the ops server with `allow_write`, `allow_playback`, `allow_measure` and
   [`require_approval`](../ops-mcp.md#human-approval).
6. **Go back.** The worker keeps **one** earlier configuration, and `dsp_revert` uses it up. To keep more, save
   [snapshots](../agent-tools.md#speaker-alignment-and-snapshots). Volume, playback and room changes have no undo.

**The two modes of the ops server.** The configuration decides, and only one is active:

| | Worker mode (`worker.url` set) | Legacy mode (`worker.url` is null) |
|---|---|---|
| For | The Docker stack | A native install with a CamillaDSP of your own |
| Who writes the DSP | The device worker only | The ops server, over the CamillaDSP websocket |
| Who enforces the limits | The worker, and the ops server before it | The ops server only, with [limits of its own](../ops-mcp.md#speaker-protection-limits) |
| 4-hour playback cap | Yes | **No** |

More: [from a request to the sound](architecture-and-safety.md#from-a-request-to-the-sound), [connecting MCP clients](mcp.md),
[client setup](mcp-client-setup.md), [the MCP servers in the architecture](../design/architecture.md#8-mcp-servers).

## 3. Measurement and room-tuning loop

Measure, cut a little, measure again. A step that fails sends you back, not on.

```mermaid
flowchart TB
  MIC["Calibrated USB microphone<br/>matching 0 or 90 degree file"]
  CAL["mic-check calibration<br/>measurement_qa"]
  PREP["Sweep plan<br/>sweep_advisor<br/>max -12 dBFS, identify max -20"]
  SWEEP["Sweep<br/>worker plays, ops server records"]
  QA{"mic-check session:<br/>ready for PEQ?"}
  PEQ["Cut-only plan<br/>target_curves"]
  LINT{"dsp_linter:<br/>no failure?"}
  APPLY["Apply through the worker<br/>playback stops"]
  PLAY["Person: amplifier down,<br/>press Play"]
  VERIFY["Measure again<br/>same positions and level"]
  BETTER{"Better, and<br/>nothing worse?"}
  KEEP["Keep it, save a snapshot"]
  UNDO["dsp_revert"]

  MIC --> CAL
  CAL --> PREP
  PREP --> SWEEP
  SWEEP --> QA
  QA -- "no: fix noise, gain or position" --> PREP
  QA -- "yes" --> PEQ
  PEQ --> LINT
  LINT -- "no" --> PEQ
  LINT -- "yes" --> APPLY
  APPLY --> PLAY
  PLAY --> VERIFY
  VERIFY --> BETTER
  BETTER -- "yes" --> KEEP
  BETTER -- "no" --> UNDO
  UNDO --> PEQ
```

1. **Microphone.** Use the calibration file of your serial number that fits how the microphone points: **90° straight up at the
   ceiling**, the usual way for a room, or **0° at the speaker**. The wrong file bends the treble.
2. **Check the file.** `garage-audio mic-check calibration` reads it. The code is `garage_audio/measurement_qa.py`.
3. **Plan the sweep.** The [sweep advisor](../sweep-advisor.md) checks the level, estimates the signal-to-noise ratio, and works out the
   reflection gate: how long the microphone hears the speaker before the first reflection. It is used from Python and has no command.
4. **Sweep.** The device worker plays the signal and the ops server records the microphone. **-12 dBFS is a hard ceiling**, and -20 dBFS
   for the tones that identify a speaker. Without a policy file, the worker stops at -18 dBFS. Start lower. Sweeps are audible: protect your
   ears, and keep the amplifier low.
5. **Check the result.** `garage-audio mic-check session` compares repeated sweeps. "Ready for PEQ" means that nothing failed and that a
   signal-to-noise ratio is known. It does not mean that the microphone was in the right place.
6. **Plan the cuts.** `garage-audio target synthesize` fits [cut-only filters](../target-curves.md) to the peaks. It never fills a dip. For the
   worker, limit the plan with `--max-bands 6 --max-freq 1000`.
7. **Lint.** `garage-audio lint-dsp check` judges a complete CamillaDSP configuration, not a list of filters, so
   [compile the plan first](dsp-workflow-end-to-end.md#4-lint-and-compare-the-configuration). This is your own check: the worker has separate ones.
8. **Apply.** `dsp_filters_apply` or `room_apply_correction` sends the filters to the worker. Playback stops and does not start by itself.
9. **Verify.** Measure at the same positions and level, with the correction active. Keep the change only if the peaks are lower and nothing
   else got worse. Otherwise go back with `dsp_revert`, or `room_revert_correction` on the ops server, and plan again.

**The arrows are steps for you or your agent, not one automatic program.** The predicted curve of a plan is filter math. Only the second
measurement shows what the room does.

More: [DSP workflow, end to end](dsp-workflow-end-to-end.md), [measure, improve, verify](measure-improve-verify.md),
[measurement QA](../measurement-qa.md), [ops MCP measurement](../ops-mcp-measurement.md), [room correction](../ops-mcp-room-correction.md),
[measurement workflow of the dashboard](../measurement-workflow.md).

## 4. Faults and the security boundary

The upper half shows who can get in. The lower half shows what stops, and what may start again.

```mermaid
flowchart TB
  NET["Public internet"]
  REMOTE["Your remote computer"]
  LAN["Home network"]

  subgraph surfaces["Network surfaces"]
    MCP["MCP servers over HTTP<br/>127.0.0.1:8770 and :8766<br/>bearer token"]
    DASH["Dashboard, port 8098<br/>loopback and your LAN address<br/>login or view-only"]
  end

  SOCKETS["Never published, no login:<br/>CamillaDSP TCP 1234,<br/>Soloist control, PipeWire"]
  POLICY["Owner policy file<br/>hardware_apply, measurement"]
  WORKER["Device worker<br/>fixed limits"]
  CAP["Playback halts<br/>after max 240 min,<br/>or a pause of 10 min"]

  subgraph life["Lifecycle service, Restart=no"]
    FAULT{"What failed?"}
    RETRY["Own retries<br/>after 5, 30, 120 s"]
    ONE["Exit 1<br/>stays stopped"]
    TEMP["Exit 75<br/>temporary"]
  end

  PERSON["A person fixes the cause<br/>and starts it"]
  SYSTEMD["Recovery drop-in<br/>waits 60 s, max 4 starts in 30 min"]

  NET -- "no port forward, no Funnel" --x surfaces
  REMOTE -- "SSH tunnel or private tailnet" --> surfaces
  LAN --> DASH
  LAN -- "blocked" --x SOCKETS
  MCP --> WORKER
  DASH --> WORKER
  POLICY -- "can forbid" --> WORKER
  WORKER --> CAP
  WORKER -- "fault in the stack" --> FAULT
  FAULT -- "security, ownership,<br/>device identity, policy" --> ONE
  FAULT -- "crash or not ready yet" --> RETRY
  RETRY -- "crash, used up" --> ONE
  RETRY -- "not ready, used up" --> TEMP
  ONE --> PERSON
  TEMP --> SYSTEMD
  SYSTEMD -- "new start" --> life
```

1. **MCP servers.** Over stdio they open no port. Over HTTP they listen on `127.0.0.1` by default and do not start without a bearer token of
   at least 32 characters. **Another bind address only logs a warning**, so check it yourself.
2. **The dashboard can be on your home network.** Compose publishes port 8098 on loopback and on the LAN address that you set, as plain
   HTTP. In trusted-LAN mode, everybody there gets a view-only session without a token: they can read, pause and stop, but not play or
   change. An operator session needs the token.
3. **From elsewhere,** use an SSH tunnel or a private tailnet. **Never use a public port forward, Tailscale Funnel or a similar public
   tunnel.**
4. **Control sockets stay private.** The CamillaDSP websocket (TCP 1234), the control port of Soloist, which is the Spotify Connect receiver,
   and the PipeWire socket have no login. Never publish, proxy or forward them. `camilladsp_unreachable` on the Docker stack is intended.
5. **The owner's switches win.** In the root-owned `/etc/garage-audio/tuning/tuning.json`, `hardware_apply: false` forbids DSP changes and
   `measurement: false` forbids test signals, for every client. **Without the file, both are allowed.** An unusable file refuses both, and
   playback too.
6. **Playback ends.** Music stops 4 hours (240 minutes) after it started, and a pause longer than 10 minutes ends it. This stops the music,
   not the service. A new Play after a stop starts a new 4 hours.
7. **Some faults need a person.** After a security, ownership, device identity or policy stop, the lifecycle service exits with status 1.
   `Restart=no` keeps it stopped, because a restart could open the DAC in a state that somebody has to look at first.
8. **Some faults may retry.** The service itself retries a crash of some containers, or a system that is not ready yet, up to three times.
   If the crash retries run out, it exits with 1. If the system never got ready, it exits with 75, and only then does systemd try again, if
   the recovery drop-in is installed.
9. **Not in the picture:** a lost DHCP lease or a DAC that is switched off when the stack starts. The service waits for these without a
   limit on the number of tries.

**Do not add `Restart=always`**, and do not let an agent restart the service in a loop
([why](../audio-recovery.md#why-systemd-restart-is-not-the-safety-net)).

More: [security policy](../../SECURITY.md#which-address-to-listen-on), [safety invariants](safety-invariants.md#terminal-stops),
[audio recovery](../audio-recovery.md#what-recovers), [failure classes](../design/architecture.md#5-supervisor-guard-and-recovery).

## Related

- [Architecture and speaker safety](architecture-and-safety.md): the parts on one page, and every limit with its place
- [Safety invariants](safety-invariants.md): the limits as a table, with the code that enforces them
- [Operator MCP server](../ops-mcp.md): modes, switches and tools
- [Architecture](../design/architecture.md): the detailed version, with the files it was checked against
- [DSP workflow, end to end](dsp-workflow-end-to-end.md): diagram 3 with commands and their output
- [Measure, improve, verify, roll back](measure-improve-verify.md): the order for a new installation, with pass criteria
- [Audio and DSP glossary](audio-dsp-glossary.md): the words used here
