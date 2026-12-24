# Comparing Garage Audio with the alternatives

Garage Audio is one of several ways to get good sound in a garage, and often not the simplest. This page says where it fits next to
bare CamillaDSP, REW with a miniDSP, an AVR, a smart speaker and Music Assistant alone, and when to use one of those instead.

| You want to | Go to |
|---|---|
| Decide in a minute | [Which one fits](#which-one-fits) |
| See everything side by side | [The comparison table](#the-comparison-table) |
| Know when to stay away | [Use something else if](#use-something-else-if) |
| Know what is different here | [What is different here](#what-is-different-here) |
| Know what is missing | [Where Garage Audio is weaker](#where-garage-audio-is-weaker) |

## Read this first

- **This is an early project with one reference installation.** Spotify Connect stereo is the only playback path that has been reported
  to work on real hardware, by the author. Nobody has installed the full stack on a second machine.
- **Subwoofers, bi-amp, the limiter, measuring and applying a correction are tested in software only.** See the
  [status table](../../README.md#status).
- **This page compares features, not sound.** Nobody has done a listening test or a measurement of Garage Audio against the
  alternatives, and we do not claim that it sounds better.
- **The other products change.** What is said about them is general knowledge about the class, not a test of a model or a version.
  Check the current manual before you buy.
- **No system here protects your hearing.** A digital limiter does not know how loud your amplifier is.

## Which one fits

Take the first line that describes you:

1. **You want some background music and no project.** A portable Bluetooth speaker or a smart speaker.
2. **You need HDMI, video switching or surround sound.** An AVR.
3. **You want a DSP box that works without a computer after setup.** REW and a miniDSP.
4. **You want to play your sources in several rooms, and the sound is fine as it is.** Music Assistant alone.
5. **You want full control over every filter, FIR or more than four outputs, and take care of the safety yourself.** Bare CamillaDSP. You
   can still check its configuration with the [linter](../dsp-linter.md) of this project.
6. **You want to plan a system: room, parts, power, cables.** The offline planners of Garage Audio. They need only Python 3.13, and work
   with any system on this page.
7. **You run Linux, have speakers with an amplifier, want an agent to operate them inside fixed limits, and accept an early project.**
   Garage Audio, as a [porting job](quickstart.md#path-3-the-full-audio-stack-is-a-porting-job).

These do not exclude each other. Garage Audio **uses** CamillaDSP and Music Assistant, and imports measurements from REW.

## The comparison table

| | Garage Audio | Bare CamillaDSP | REW + miniDSP | AVR with Audyssey or Dirac | Smart or Bluetooth speaker | Music Assistant alone |
|---|---|---|---|---|---|---|
| **What it is** | Self-hosted audio stack, planners and agent tools | DSP engine | Measuring program and hardware DSP | Amplifier, inputs and room correction in one box | Speaker, amplifier and player in one box | Library and player hub |
| **Setup effort** | High: Linux, Docker and a porting job | High: you write the configuration | Medium | Low to medium | Very low | Medium |
| **Maturity** | Early, one installation | Established | Established | Mature products | Mature products | Established, large community |
| **Subs and bi-amp** | 2.0, 2.1, 2.2 and bi-amp, at most 4 outputs; only 2.0 has played on real hardware | Whatever your interface can do | Depends on the outputs of the box | Subs yes; active bi-amp with your own crossover rarely | A matching sub at most | Not its job |
| **Room correction** | Cut-only EQ from measurements; not verified on real hardware | You bring the filters | Strong, with you in the loop | Strong, guided and automatic | Automatic on some, few controls | Basic EQ, no measuring |
| **Limits for speaker safety** | [In code, always on](safety-invariants.md) | You configure them | You configure them | Chosen by the maker, for its own amplifier | Chosen by the maker, for its own driver | Not its job |
| **Control by an AI agent** | Two MCP servers with typed tools | Websocket; you build the rest | Scripts, if at all | Often network control; you build the rest | Through the app or a hub | An API; you build the rest |
| **Works without the cloud** | Yes, but a streaming source needs its service | Yes | Yes, after download and activation | Mostly; streaming needs it | Bluetooth yes, smart features mostly no | Yes, but a streaming source needs its service |
| **Dust, heat and cold** | Your choice of parts; planners help to check it | Your choice of parts | Your choice of parts | Made for a living room | Some portable ones are sealed and very robust | Your choice of parts |
| **Support** | Issues on GitHub, no warranty | Community | Community and vendor | Vendor and warranty | Vendor and warranty | Community |

## One by one

### Bare CamillaDSP

**Its strengths.** A fast, flexible and proven engine: IIR and FIR filters, any routing, resampling, as many channels as your interface has.
It checks that a configuration is valid, and offers a websocket and a separate web interface. Garage Audio uses it as its audio engine,
so the filters are the same ones.

**What you do yourself.** You write and look after the YAML. CamillaDSP has limiters, but it does not insist on one. It also runs a
configuration with a boost, or without a high-pass on a tweeter, because it cannot know what is connected. It has no room planner and no
agent interface.

**What Garage Audio adds.** Fixed layouts compiled to a CamillaDSP configuration, limits that cannot be switched off, undo, planners and MCP tools.

**The price.** Much less freedom: at most four outputs, at most six EQ cuts and two shelves per speaker, and no FIR on the Docker stack.
**If you are happy with your CamillaDSP, keep it.** These work next to it and change nothing:

- `garage-audio lint-dsp check` finds a boost, a missing limiter or a missing high-pass. It reads the configuration as JSON.
- The [ops MCP server](../ops-mcp.md) can read a native CamillaDSP. Start with writing switched off. This has been tested with
  fakes only.

### REW with a miniDSP

**Its strengths.** REW is a mature measuring program, and it analyzes far more than this project does. A miniDSP is a small box that
keeps its settings, starts quickly, and needs no computer after setup. Some models have Dirac. Many people use this pair, so advice is easy to
find. **For most people who want a measured 2.1 or active two-way system today, it is the safer choice.**

**What it is not.** It is not a music server and not a Linux audio appliance. You measure, decide, export and load by hand. What is
connected to which output, and which limiter protects it, is up to you.

**What Garage Audio adds.** Player, DSP, records and tools in one system that an agent can operate. It
[imports REW text exports](../ops-mcp-room-correction.md), so REW stays useful. Its own sweeps have not been verified on real hardware.

### AVR with Audyssey or Dirac

**Its strengths.** One box with amplifiers, HDMI, surround decoding, a remote control and a warranty. The room correction is guided and
well developed, and better models handle several subs. It protects its own amplifiers.

**What does not fit a garage.** Most are made for a clean, heated living room. They have open vents, and many are class AB, so they
need air that has no sawdust in it. The data sheet states the lowest and highest operating temperature: compare it with January and July.
An active crossover of your own for woofer and tweeter is rarely possible. The firmware is closed. Many can be controlled over the network,
but an agent then gets commands, not limits.

More: [why not just buy an AVR](why-not-an-avr.md).

### Smart speakers and Bluetooth PA

This group has two very different kinds:

- **Smart speakers** such as Sonos or HomePod are easy to use, group rooms well, and some adapt to the room.
  They depend on the app, the account and the ecosystem of the maker, and on how long it supports them.
- **Portable Bluetooth and PA speakers** need no account at all. Some run on a battery, are sealed against dust and water, and
  can be put away. **For a dusty shop this is often the most sensible answer.**

**What is missing in both.** You cannot give each driver its own output, align several subs of your choice, or see the filters. No
one tells you where in a concrete room to put them, but you can use the [planners](#offline-planners) for that.

### Music Assistant alone

**Its strengths.** An excellent hub for sources and players: local files, streaming services, many kinds of players, groups and a good
interface. It has an API, and simple sound settings for each player.

**What it is not.** It is not a system for active crossovers, driver protection or room measurement, and does not try to be.

**Garage Audio is meant to work with it, not to replace it.** Music Assistant finds and queues the music. Garage Audio adds what
comes after: CamillaDSP inside fixed limits, room records and corrections, planners and agent tools. Two ways to combine them:

| Way | What it takes |
|---|---|
| The ops MCP server next to your own Music Assistant | An access token and a configuration file: [path 2](quickstart.md#path-2-the-ops-mcp-server-against-your-own-music-assistant-or-camilladsp). Tested with fakes, not with a second real installation |
| The full Docker stack | A [patched Music Assistant image](../../README.md#requirements), built locally, and a porting job. It does not simply attach to the one you have |

## What is different here

### Limits in the code

An agent can be wrong, so the limits are not in its prompt. On the Docker stack, one worker opens the DAC, and it checks every
configuration again:

- EQ and trims only cut. A boost is refused.
- A limiter is the last step on every routed output. There is no "off".
- A bi-amp system does not play without a tweeter high-pass at 800 Hz or higher.
- Test signals peak at -12 dBFS or lower, and playback stops after 4 hours.

Each limit with its number, scope and place in the code: [safety invariants](safety-invariants.md). Two things to know. The limits are tested in
software, not on real speakers. And they bound the digital signal: they do not stop sustained power, know your drivers, or protect
your ears.

### Tools for an agent

The [ops MCP server](../ops-mcp.md#tools) has **188 tools, 127 of them read-only**. Another server, the
[Garage Audio MCP server](mcp.md#garage-audio-mcp), controls the whole system. Arguments are typed, and errors have stable codes. For a start
that changes nothing, set `allow_write`, `allow_playback` and `allow_measure` to `false`:
[connect read-only first](agent-prompt-library.md#connect-read-only-first).

**Outside of that mode, changes apply directly, without an approval step.** That is the design. If you do not want it, use the
[switches](../ops-mcp.md#security-model).

### Offline planners

These need only Python 3.13 and its standard library. They calculate from the numbers you enter, play nothing, contact nothing, and
apply nothing:

| For | Commands (`garage-audio ...`) |
|---|---|
| Parts and power | `bom`, `gain-staging`, `power`, `rack-thermal`, `environment` |
| Speakers and protection | `enclosure`, `limiter`, `lint-dsp` (also `dsp-linter`), `phase`, `profile-diff` |
| Room and placement | `room-modes`, `decay`, `treatment`, `coverage`, `imaging`, `multisub` |
| Listening | `target`, `loudness`, `noise-floor`, `sync`, `listening-test` |
| Measuring and upkeep | `mic-check`, `maintenance` |

Of these, only `target save` and `target delete` write something: your own target curves. Some planners have no command:

| Planner | How to use it |
|---|---|
| [Amplifier matching](../amp-matching.md) | Ops MCP tools `amp_match_evaluate`, `amp_match_cable_loss` and `amp_match_audit`; [dashboard](../dashboard.md#amplifier-matching-and-cable-loss) `#amp-match` |
| [Cabling](../cabling-advisor.md) | Ops MCP tools `cabling_speaker_run`, `cabling_interconnect_run` and `cabling_audit` |
| [Crossover](../crossover-advisor.md) | Ops MCP tools `crossover_plan_generate` and `crossover_plan_audit` |
| [Placement](../placement-advisor.md) | Ops MCP tools `placement_evaluate`, `placement_optimize` and `placement_audit`; [dashboard](../dashboard.md#speaker--seat-placement-optimizer) `#placement` |
| [Vibration](../vibration-advisor.md), [passive crossover](../passive-crossover-advisor.md), [open door](../open-door-advisor.md), [diffuser](../diffuser-advisor.md) | Python only |

They are estimates from simple models. Measure what you build.

### No lock-in

The code is MIT licensed and runs on your own computer. There is no account and no cloud service of this project. Settings are files that
you can [back up](../operations/backup-restore.md). Three limits to that:

- **A streaming service is still a cloud service.** Spotify Connect needs Spotify, and an account there.
- **An AI agent may send data to its provider**: your messages and the results of the tools. A local model avoids that. See
  [the agent and your data](../../SECURITY.md#the-on-platform-agent-and-your-data).
- **Some bundled components have other licenses.** See the [third-party notices](../../THIRD_PARTY_NOTICES.md).

## Where Garage Audio is weaker

- **It is hard to install.** No images are published, and no command installs everything. Expect to read
  [the porting guide](../operations/porting.md).
- **It has little proof.** One garage, one model of DAC, stereo.
- **It runs only on Linux x86_64.** A Raspberry Pi cannot run the full stack.
- **It has at most four outputs**, all of them on one DAC. Bi-amp together with a sub is
  [not supported](../recipes/README.md#not-supported), and neither are two zones on one DAC.
- **It has no video, no surround sound and no remote control.** There is a web dashboard.
- **A change stops the music.** A new DSP configuration takes effect at the next Play.
- **There is no vendor.** If it breaks before the party, you repair it.

## Use something else if

| If this is you | Then use |
|---|---|
| You want one speaker for occasional background music | A portable Bluetooth speaker |
| You want to unpack it, plug it in and forget it, or do not want to look after Linux | A smart speaker or an AVR |
| You need HDMI, eARC, lip sync for films or surround sound | An AVR |
| Other people have to repair it when you are away | An AVR, or a miniDSP with a simple amplifier |
| You need FIR filters, a three-way active system or more than four outputs | Bare CamillaDSP, or a larger hardware DSP |
| You want room correction that many people have proven | REW with a miniDSP, or an AVR with Audyssey or Dirac |
| You are building sound for an audience, or for safety announcements | Professional equipment, and somebody who is liable for it |
| You do not want an agent, and have no interest in the planners | Music Assistant, with or without your own CamillaDSP |

None of these is a second-best answer. The best system for a garage is the one that you switch on.

## Try it before you decide

This needs a checkout and Python 3.13 or newer, and no audio hardware. Run it in the checkout:

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli room-modes analyze --length 6 --width 4 --height 3
PYTHONPATH=. python3 -B -m garage_audio.cli gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.0
PYTHONPATH=. python3 -B -m garage_audio.cli multisub optimize --preset garage_dual_corners
```

If the answers help you, you have gained something, whatever system you choose. The [five-minute
sandbox](open-source-adoption.md#five-minute-sandbox-without-hardware) goes on from here.

## Where next

- [Quickstart](quickstart.md): three paths, and what each one needs
- [Garage build blueprints](garage-build-blueprints.md): five example garages with checks to run
- [Hardware blueprints](hardware-setups.md): four systems with parts lists and signal flow
- [Hardware buying guide](hardware-buying-guide.md): what to look for in each part, and how to check it
- [Safety invariants](safety-invariants.md): every limit and where it is enforced
- [Adopt or integrate](open-source-adoption.md): connect your own agent
- [Why not just buy an AVR](why-not-an-avr.md)

Is something here unfair to another project, or out of date? Please [open an issue](https://github.com/blankenshipz/garage-audio/issues).
