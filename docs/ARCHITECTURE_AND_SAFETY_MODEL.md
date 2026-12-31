# Architecture and safety model, for contributors

**An AI agent can tune your garage speakers without asking you to confirm each step, because the software refuses the dangerous requests
itself.** This page shows how that works, which part of the code enforces each limit, and how to add an engine of your own. You need Python
3.13 or newer and a clone. You do not need a DAC, an amplifier or a speaker.

| You want to | Go to |
|---|---|
| See how sound and requests travel | [System architecture](#system-architecture) |
| Know why there is no confirmation step | [Safety by construction](#safety-by-construction) |
| Look up a limit and who enforces it | [The invariants](#the-invariants) |
| Add an engine | [Add a new engine](#add-a-new-engine) |
| Check your pull request in seconds | [The preflight](#run-the-preflight) |

**Status.** The limits are tested in software. Only stereo playback from Spotify Connect is reported to work on real hardware; the limiter,
bi-amp, subs and measuring have not been confirmed on real speakers ([status](../README.md#status)).

## System architecture

There are two paths. **Sound** goes down the left side. **Requests** come in from the right, and all of them end at the device worker, the
only process that opens the DAC.

```mermaid
flowchart TB
  subgraph sources["Sources"]
    SPOTIFY["Spotify Connect"]
    AIRPLAY["AirPlay<br/>(no receiver included)"]
  end
  subgraph signal["Signal path"]
    MA["Music Assistant"]
    PW["Squeezelite, then PipeWire sink<br/>ALSA name: garage_music"]
    WORKER["Device worker<br/>checks every limit again"]
    DSP["CamillaDSP 4.1.3<br/>2.0, 2.1, 2.2 or bi-amp<br/>limiter last"]
    DAC["USB DAC"]
    AMP["Amplifiers and speakers"]
  end
  subgraph control["Control plane"]
    BROWSER["Browser"]
    CLIENT["Your MCP client"]
    AGENT["On-platform agent<br/>(optional)"]
    MCP["Garage Audio MCP server"]
    OPS["Ops MCP server"]
    DASH["Dashboard<br/>operations and control bridge"]
  end
  subgraph planning["Planning: calculates, applies nothing"]
    LINT["dsp_linter"]
    ENGINES["Pure-Python acoustic<br/>and DSP engines"]
  end
  SPOTIFY --> MA
  AIRPLAY -.-> MA
  MA --> PW
  PW -- "pw-record" --> WORKER
  WORKER -- "pipe" --> DSP
  DSP -- "ALSA hardware device" --> DAC --> AMP
  BROWSER --> DASH
  BROWSER -- "Chat page" --> AGENT --> DASH
  CLIENT --> MCP --> DASH
  CLIENT --> OPS -- "worker mode" --> DASH
  DASH -- "control socket" --> WORKER
  DASH --> LINT
  DASH --> ENGINES
  OPS --> LINT
  OPS --> ENGINES
```

The same signal path in one line:

```text
Spotify Connect -> Music Assistant -> Squeezelite -> PipeWire (garage_music) -> device worker -> CamillaDSP -> USB DAC -> amplifiers
```

Three details that people often expect to be different:

- **There is no ALSA loopback device.** Many CamillaDSP setups use one. Here `garage_music` in [`config/asound.conf`](../config/asound.conf)
  leads Squeezelite into PipeWire, and the worker records that sink with `pw-record`.
- **There is no AirPlay receiver in the stack.** You can [add a source yourself](STREAMING_AND_SOURCE_INTEGRATION.md#airplay-with-shairport-sync).
- **"2.1" is a speaker layout**, two mains and one sub, and not a version. The CamillaDSP version is 4.1.3.

| Part | Code | What it does |
|---|---|---|
| Device worker | `garage_audio/audio_container.py`, `audio_device.py`, `audio_config.py` | Builds the CamillaDSP graph from a small set of numbers, checks it, opens the DAC |
| Dashboard | `garage_audio/webserver.py`, `application.py` | The web page and the typed operations that everything else uses |
| Garage Audio MCP server | `garage_audio/mcp_server.py`, `capability_registry.py` | Playback, sound and rooms for an MCP client |
| Ops MCP server | `garage_audio/ops_mcp/` | Microphone capture, guided measuring and most planners, on the audio host |
| On-platform agent | `garage_audio/agent_runtime.py`, `agent_harness.py` | An agent inside the dashboard. Off until you [configure a provider](agent-sdk.md) |
| DSP linter | `garage_audio/dsp_linter.py` | Judges a CamillaDSP configuration that you give it |
| Engines and advisors | `garage_audio/*_engine.py`, `*_advisor.py` and others | Calculate from the numbers that you give them |

This is the Docker stack, the only supported deployment. More detail: [four diagrams](guides/architecture-diagrams.md) and the
[architecture document](design/architecture.md).

## Safety by construction

A valid change by an agent applies directly: no `sudo` prompt on the host and no "are you sure?". That is a design decision:

- **People stop reading confirmations.** After twenty harmless ones, the dangerous one is approved too.
- **A limit does not get tired.** +12 dB at 40 Hz is refused at the first attempt and at the hundredth, from every client.
- **Agents work in loops.** Measure, correct and measure again only works if no step waits for a person.

So the protection sits **below** the agent:

1. **A small vocabulary.** A client sends a few numbers, such as a trim or a filter. It cannot send a CamillaDSP configuration, a path or a
   command to the worker.
2. **Refuse, do not repair.** A value out of range changes nothing and returns an error.
3. **Check again at the end.** Before the DAC opens, `hardware_graph` in `audio_device.py` checks the finished graph again: headroom, the
   limiter as last step and, for bi-amp, the tweeter high-pass. If one is wrong, the DAC stays closed.
4. **Access is a separate question.** Limits decide *what* can be done. Tokens and the policy of the owner decide *who* may do it. The
   owner can [allow less](../SECURITY.md#what-an-agent-can-do), and an agent cannot undo that with a tool.

> **What this does not promise.** The limits bound the digital signal. They do not know the gain of your amplifier, your wiring or your
> drivers, and they are not a loudness limit. Set the amplifier so that full volume is safe. There has been no independent safety review
> ([all limits of the limits](guides/safety-invariants.md#what-this-does-not-promise)).

### The invariants

**Read the scope before the number.** *Live* means that the device worker enforces it for every client of the Docker stack. *Planning*
means that an engine judges the numbers you give it: **the worker does not run those engines**, so a system that breaks a planning rule
still plays.

| Invariant | Live stack | Planning engines |
|---|---|---|
| **EQ and shelves only cut** | -12.0 to 0.0 dB. `EQ_LIMITS`, `SHELF_LIMITS` in `audio_config.py` | At most 0.0 dB. The linter judges the whole chain, and warns about a boost that headroom covers |
| **Shelf Q at most 0.7071** | 0.4 to 0.7071. `SHELF_LIMITS` | Newer engines refuse more. The linter looks at the resulting gain, not at the Q |
| **Limiter last on every output** | -12.0 to -0.1 dBFS, no "off". `LIMITER_DB`, `_protected` in `audio_device.py` | Newer engines use the same range. The linter accepts a ceiling up to 0 dBFS |
| **Measurement sweeps** | At most -12.0 dBFS. `HARD_CAP_DBFS` in `audio_measure.py`. Without a policy file, at most -18 | At most -12.0 dBFS |
| **Direct channel identify** | At most -20.0 dBFS. `IDENTIFY_MAX_DBFS` in `audio_measure.py` | At most -20.0 dBFS |
| **Bi-amp tweeter high-pass** | Required, at least 800 Hz. `TWEETER_HIGHPASS_MIN_HZ` in `audio_config.py`, `TWEETER_FLOOR_HZ` in `audio_device.py` | At least 800 Hz |
| **Ported sub: subsonic high-pass** | **Not enforced.** The worker does not know whether a sub is ported. Subs get 20 Hz by default, and the owner can change it or switch it off | At least `max(18.0, 0.7 * Fb)` Hz in newer engines, where `Fb` is the port tuning. Older modules differ: the linter fails below `0.65 * Fb` |
| **Alignment delays** | 0.0 to 20.0 ms, never negative. `ALIGNMENT_LIMITS` in `audio_config.py` | 0.0 to 20.0 ms for a speaker or sub in newer engines. Some older modules allow more |
| **Playback cap** | 4 hours (240 minutes) from the start; a pause does not extend it. `MAX_PLAY` in `audio_container.py`. A new Play starts a new 4 hours | At most 240 minutes |
| **Terminal stops stay stopped** | `Restart=no` in `garage-audio-network.service`, [see below](#a-stop-stays-stopped) | Does not apply |

Every limit, with the reaction to a violation: [safety invariants](guides/safety-invariants.md#the-table).

**Why 0.7071?** That is 1/√2, rounded down. A shelf with a higher Q overshoots next to its corner: a shelf that is set to cut then boosts a
little beside the cut. Up to 1/√2 there is no overshoot, so "0 dB or less" is true at every frequency and not just on the label.

**Why 800 Hz?** Below its range a tweeter moves far and can be destroyed quickly. 800 Hz is the lowest corner that the code accepts, **not a
recommendation**. Take the value from the data sheet.

**Why a subsonic filter?** Below its tuning a port no longer holds the cone back. If your sub is ported, check the filter with an engine and
set it yourself: the live system will not notice.

Without hardware, you can see an engine refuse a ported sub whose high-pass is too low. The exit status is 2:

```sh
python3 -m garage_audio.subwoofer_excursion_protection_engine analyze --preset unsafe-ported-hpf-below-floor
```

### A stop stays stopped

[`garage-audio-network.service`](../config/system/garage-audio-network.service) owns the containers and has `Restart=no`:

| Exit status | Meaning | What systemd does |
|---|---|---|
| 1 | A person has to look: security, ownership, device identity or policy | Nothing. It stays stopped |
| 75 | A temporary failure, such as no network yet | With the [recovery drop-in](../config/system/garage-audio-network.service.d-recovery.conf), it tries again after 60 seconds, at most 4 starts in 30 minutes |

A DAC that is unplugged during playback is handled one level lower: the worker stops the sound and stores the reason, and does not resume by
itself. The service can also repeat some failures itself, within fixed bounds. A retry never presses Play.

**Do not "fix" a stopped service with `Restart=always`**
([why](audio-recovery.md#why-systemd-restart-is-not-the-safety-net)). Some other units in `config/`, which do not own the DAC, do restart.

## Add a new engine

An engine answers one question from numbers, such as "will this port chuff?". It plays nothing, applies nothing and opens no device.

### Four files

| File | What goes in |
|---|---|
| `garage_audio/<name>_engine.py` | The calculation, its limits as named constants, and a command line |
| `tests/<name>_engine.py` | A `unittest` suite with synthetic numbers |
| `docs/<name>-engine.md` | What it answers, an example with real output, the formulas, and what it cannot know |
| `scripts/run-synthetic-tests` | **One added line** |

Good examples to copy from: [`subwoofer_excursion_protection_engine.py`](../garage_audio/subwoofer_excursion_protection_engine.py), its
[test](../tests/subwoofer_excursion_protection_engine.py) and its [page](subwoofer-excursion-protection-engine.md).

### Checklist

1. [ ] **Look first.** Search the [documentation index](README.md) and the [open issues](https://github.com/blankenshipz/garage-audio/issues),
       so that you do not build something that exists.
2. [ ] **Write the engine** with the standard library only. The same input gives the same report. Every report says `"applied": false` and
       `"live_sound_changed": false`.
3. [ ] **Refuse unsafe values with exit status 2**, [as described below](#exit-status-2-means-refused).
4. [ ] **Write the test.** Test each limit just inside and just outside, and `True`, NaN, infinity and unknown fields. Compare your limits
       with the constants of the live stack.
5. [ ] **Register the test at the END of `TESTS`** in [`scripts/run-synthetic-tests`](../scripts/run-synthetic-tests).
6. [ ] **Write the page.** Say what the engine only calculates and what the live stack enforces.
7. [ ] **Use no value of a real host:** no address, user name, serial number, card name, local path or token. Use `192.0.2.10`, `<SERIAL>` or
       `/srv/garage-audio`.
8. [ ] **Run the preflight and the tests**, [see below](#run-the-preflight).

### Why the END of the list

```text
    'group_delay_advisor.py',
    'thermal_compression_advisor.py',
    'port_velocity_advisor.py',
```

These three lines have to stay together, in this order: two of the tests look for exactly these neighbours. If you insert a line between them,
tests fail that have nothing to do with your change. The end of the list is always right. Never replace the list with a glob: `tests/` also
holds live checks that contact a real audio host.

### Exit status 2 means refused

| Status | Meaning |
|---|---|
| 0 | Pass. In most engines also a pass with warnings |
| 1 | The input is valid, but the check failed |
| 2 | Refused: an unsafe or invalid value, or wrong arguments |

A script or an agent can then tell "your sub is too small" from "I will not calculate that". Refuse with a message and return no
configuration: never clamp a boost of 3 dB to 0 dB without a word. **This is a convention and not uniform yet.** For example,
`active_speaker_biamp_alignment_engine.py` returns 1 for a warning and 2 for a failure. Write the meaning into the `--help` of your engine.

### Run the preflight

From the root of the clone:

```sh
git add -N .                                                # so that the host-value check sees new files
python3 examples/contributor-kit/verify_engine_pr.py --fast # the lists only, in less than a second
python3 examples/contributor-kit/verify_engine_pr.py --engine garage_audio.<name>_engine
python3 scripts/run-synthetic-tests <name>_engine.py test_inventory.py docs_links.py
```

The preflight checks the test lists, runs the three repository checks, and tries the import and the `--help` of your engine. **It runs no
tests and does not judge your formulas or limits.** All options: [contributor kit](../examples/contributor-kit/README.md). Before you push,
run the [full list of checks](../CONTRIBUTING.md#checks-to-run-before-every-push).

## Build it with us

You do not need a workshop full of speakers. A formula you know well, a test for an edge case or a report from a second installation all move
the project forward.

- **Have an idea or found a mistake?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues). A limit that is wrong or that you
  can get around is a [security report](../SECURITY.md#reporting-a-vulnerability) instead.
- **Have a change?** [Open a pull request](https://github.com/blankenshipz/garage-audio/pulls). Say what you ran and what you could not test.
- **First time here?** Read [CONTRIBUTING.md](../CONTRIBUTING.md), the authority on the rules, and then the
  [contributor and extension guide](CONTRIBUTOR_AND_PLUGIN_GUIDE.md), which goes from a fork to a green pull request.
- **Only want to look around?** [Try it without hardware](TRY_WITHOUT_HARDWARE.md).
