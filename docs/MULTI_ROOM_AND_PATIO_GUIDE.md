# Multi-room garage, shop and outdoor patio expansion guide

Take the music from the garage to the workbench, the woodshop and the patio with **one multi-channel USB DAC, one CamillaDSP and a small amplifier per zone**.
The kit in this guide plans the zones, estimates the level at your neighbor's property line, and prints a CamillaDSP configuration that has passed
the project's [DSP linter](dsp-linter.md).

## Plan your zones in 10 seconds, without hardware

You need Python 3.13 or newer, and nothing else to install:

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/patio-zone-kit/plan_garage_zones.py --all
```

The kit opens no audio device, uses no network, writes no file and applies nothing.

> **Status: designs, not test results.** The layouts have been checked on paper, not built and measured by this project. Distances, levels and trims are
> examples: replace them with your own.

## The signal chain

```mermaid
flowchart LR
  MA["Music Assistant"] --> MIX
  SP["Spotify Connect"] --> MIX
  MIX["CamillaDSP matrix mixer<br/>stereo in, zones out"] --> BAY["Main bay L/R"]
  MIX --> SUB["Sub<br/>subsonic high-pass"]
  MIX --> BENCH["Workbench L/R<br/>trim, delay"]
  MIX --> PATIO["Outdoor patio L/R<br/>80 Hz high-pass, trim, delay"]
  BAY --> LIM["Limiter, last on every output"]
  SUB --> LIM
  BENCH --> LIM
  PATIO --> LIM
  LIM --> DAC["ALSA multi-channel<br/>UAC2 DAC"]
  DAC --> A1["Bay amplifier"]
  DAC --> A2["Sub amplifier"]
  DAC --> A3["Bench amplifier"]
  DAC --> A4["Patio amplifier"]
```

- **One DAC, one clock.** All zones stay in step. Separate network players can drift; see the [zone sync planner](zone-sync.md) for those.
- **Every zone plays the same music.** Zones differ in level, delay, filters and limiter ceiling.
- **You run this CamillaDSP yourself.** The Docker stack of this project [serves one zone](MULTI_ZONE_WORKSHOP_ARCHITECTURES.md#what-is-built-and-what-is-not).
  Never let two programs open the same DAC. To feed your own CamillaDSP, follow
  [route B: one hub, one rate, one limiter](STREAMING_AND_SOURCE_INTEGRATION.md#route-b-one-hub-one-rate-one-limiter).

## The sample layouts

All layouts are in [`sample_layouts.json`](../examples/patio-zone-kit/sample_layouts.json). Outputs count from 0; the jacks on your DAC usually count from 1.

| Layout | Zones and DAC outputs | Patio trim | Patio delay | At the property line | Play time |
|---|---|---|---|---|---|
| `two_bay_plus_driveway_4ch` | Main bay 0, 1; driveway 2, 3 at 4.5 m | -4 dB | 13.12 ms | 62.9 dBA at 18 m, limit 65 | 180 min |
| `workbench_bay_sub_patio_5ch` | Bay 0, 1 and ported sub 2; back patio 3, 4 at 5.2 m | -6 dB | 15.16 ms | 62.5 dBA at 15 m, limit 65 | 240 min |
| `three_zone_shop_woodbay_patio_6ch` | Garage 0, 1; woodshop bench 2, 3 at 3.2 m; covered patio 4, 5 at 5.8 m | -5 dB | 16.91 ms | 61.0 dBA at 20 m, limit 65 | 240 min |
| `evening_curfew_patio_quiet_4ch` | Main bay 0, 1; evening patio 2, 3 at 4.5 m | -9 dB | 13.12 ms | **51.9 dBA** at 16 m, limit 55 | 120 min |

Three more layouts exist to be refused. Each one ends with a reason and exit status 2:

| Layout | What it asks for | The bound |
|---|---|---|
| `unsafe_patio_positive_boost` | +3.5 dB on the patio | Trims at most 0 dB |
| `unsafe_delay_over_20ms` | 28 ms of delay | 0 to 20 ms |
| `unsafe_play_cap_over_240min` | 360 minutes of music | At most 240 minutes |

## Use the planner

[`plan_garage_zones.py`](../examples/patio-zone-kit/plan_garage_zones.py) runs from any directory:

| Option | What it does |
|---|---|
| none, or `--all` | Plans the four safe layouts |
| `--list` | Lists all layouts, also the refused ones |
| `--sample NAME` | Plans one layout |
| `--json` | Prints the plan, the configuration and the linter result for scripts and agents |
| `--emit-safe-yaml` | Prints the linted CamillaDSP YAML |

```sh
python3 examples/patio-zone-kit/plan_garage_zones.py --sample two_bay_plus_driveway_4ch --emit-safe-yaml
```

Use `--sample` with `--emit-safe-yaml`: without it you get four YAML documents, and CamillaDSP loads one. Then replace `hw:CAPTURE_PLACEHOLDER` and
`hw:PLAYBACK_PLACEHOLDER` in your copy, and lint that copy again.

**To plan your own zones,** copy a layout in `sample_layouts.json`, give it a new name, and change the numbers. The planner refuses it, with the reason, if any of these fail:

- **Channels:** every DAC output exists and is used once. Spare outputs stay unrouted and silent.
- **Trims:** at most 0 dB. **Limiter:** -12 to -0.1 dBFS, the last filter on every output.
- **Delays:** 0 to 20 ms.
- **Outdoor zones:** a high-pass of 60 to 200 Hz, at least 80 Hz with a limit of 55 dBA or less, and a level at the property line within the limit.
- **Ported sub:** a subsonic high-pass of at least `max(18.0, 0.75 * Fb)` Hz, with `Fb` the port tuning. For 28 Hz that is 21 Hz.
- **Play time:** 1 to 240 minutes. CamillaDSP has no timer, so stop the player yourself, for example with an automation.

`--allow-positive-trim`, `--allow-delay-over-20ms`, `--allow-exceed-play-cap` and `--bypass-limiter` are always refused, with exit status 2.

## Delay: why the patio waits

If you stand near the patio speakers, their sound reaches you before the sound from the garage, and you hear the garage as a smear or an echo. Delaying the
nearer speakers brings both together:

```text
delay_ms = 1000 * distance_offset_m / 343
```

343 m/s is the speed of sound at 20 °C. An offset of 4.5 m gives 13.12 ms. The offset is how much further away the main speakers are than the zone speakers,
**measured from where people sit**. The alignment holds around that spot only.

**The cap is 20 ms, or 6.86 m.** Up to roughly that difference the ear tends to merge two arrivals into one sound, which is the Haas effect. Beyond it, the planner treats the
zone as an independent one: it says so and uses 0 ms. Keep such zones from overlapping by aiming and level. An explicit `delay_ms` above 20, or
any negative delay, is refused.

## The property-line budget

Outdoors, without reflections, the level falls by 6 dB each time the distance doubles:

```text
spl_at_boundary = zone_spl_1m - 20 * log10(boundary_distance_m) - barrier_attenuation
```

A patio at 88 dBA, measured 1 m from the speakers, arrives at a line 18 m away with 88 - 25.1 = 62.9 dBA.

- **`zone_spl_1m_dba` is the level with the trim already applied.** The planner does not subtract the trim again. Measure it with everything in the zone playing.
- **55 dBA for the evening and 65 dBA for the day are examples, not law.** Look up your local limits.
- **Leave the barrier at 0 dB** unless you measured it. Hedges do little.
- **It is an estimate.** Walls, hard ground and wind change it, and dBA hides bass. The music from the open garage door is not included: use the
  [neighbor noise guide](guides/neighbor-noise-and-open-door.md) for that. Then measure at the line.

## Patio and driveway wiring tips

- **Speakers:** choose IP65 where rain and sun reach them. Under an eave less can do; see [IP ratings](guides/outdoor-patio-and-70v-guide.md#choose-the-ip-rating).
- **Cable:** 12 AWG copper is a good default for long 4 and 8 ohm runs. Use **direct-burial** cable underground and **CL3** cable inside walls. CL3 alone does
  not mean that a cable may be buried or left in the sun: read the jacket, and check the local code.
- **Drip loops:** let the cable hang below [each terminal and wall entry](guides/outdoor-patio-and-70v-guide.md#make-a-drip-loop), so water drips off.
- **Power:** keep the amplifiers indoors and dry, use GFCI (RCD) outlets outdoors, and leave mains wiring to an electrician.
- **Overhead speakers:** add a safety cable to a separate anchor.
- **Order:** switch amplifiers on last and off first. Test one output at a time, at low volume.

### Keep the 80 Hz high-pass

Bass travels far, passes through walls, and is what neighbors complain about. Small outdoor drivers cannot play it well anyway, and below their range they only move
further. An 80 Hz high-pass helps both.

### Never boost to replace the missing walls

Indoors, walls and corners reinforce the bass. Outside they are gone, so the patio sounds thin and a boost is tempting. **Do not do it:**

- **+3 dB takes twice the amplifier power, and +6 dB four times.** That becomes heat in the voice coil and driver movement, not much more bass.
- **It uses up the headroom**, so the limiter works all the time and the music distorts.
- **It reaches the neighbors too.**

Move the speakers closer to the listeners, place them against a wall, or add a second pair. Then cut the other zones to match.

## Autonomous agent and MCP zone control

**The agent can just make changes.** By default the on-platform agent and MCP clients act directly, with no confirmation wall. "Patio down 3 dB, it is getting late"
is one request.

| Server | Tools | Use it for |
|---|---|---|
| Garage Audio MCP | 116 | Playback, levels, scenes and quiet hours of the Docker stack |
| [Ops MCP](ops-mcp.md) | 197, of which 136 read-only | Planning, linting and diagnosis, and DSP changes on the stack or your own CamillaDSP |
| [Remote MCP](remote-mcp.md) | 3 | Access from outside. Source only, not deployed |

### What an agent can change

| You want | On the Docker stack (its one zone) | On your own multi-zone CamillaDSP |
|---|---|---|
| **A lower trim** | `audio_speaker_align_set`, `audio_sub_trim_set` | `dsp_set_channel_gain` of the Ops server |
| **Another delay** | `audio_speaker_align_set` | `dsp_set_channel_delay` of the Ops server |
| **A curfew profile** | `scene_apply`, with quiet hours from `schedule_save` | No scene tool. The agent lowers the patio channels, or a script with shell access loads your evening YAML |
| **A check** | `dsp_lint_check` | `dsp_lint_check`, and this kit with `--json` |

**To reach the patio of your own CamillaDSP,** run the Ops server in [legacy mode](ops-mcp.md#two-modes-worker-docker-stack-and-legacy) and map its channels to the patio
outputs, for example `left` to 2 and `right` to 3. It knows three channels: `left`, `right` and `sub`. Two things to know:

- **The value adds to the file.** A patio trim of -4 dB in the YAML and -3 dB from the tool make -7 dB. Delays add up as well, so keep the total within 20 ms.
- **The new filter is placed after the limiter.** A cut there is safe, but the linter then warns. For a lasting change, edit the layout and emit the YAML again.

### The bounds that stay

An agent needs no permission within these bounds, and gets a refusal outside them:

| Bound | This planner | Docker stack | Your own CamillaDSP, while it runs |
|---|---|---|---|
| **Limiter from -12 to -0.1 dBFS, last** | Refuses | Always on | In the YAML. The Ops server refuses to remove or weaken it |
| **Cut-only EQ and trims, at most 0 dB** | Refuses (trims only, no EQ) | Refuses | The Ops server refuses boosts by default |
| **Delays from 0 to 20 ms** | Refuses | Refuses | The Ops server refuses more than 20 ms per change by default |
| **Ported subsonic protection** | Refuses | General sub high-pass; it does not know the port | In the YAML. Nothing watches it |
| **4-hour play cap, at most 240 minutes** | Refuses the plan | Stops the music | **Not enforced: add your own stop** |

Know which column you are in. The [agent and MCP integration guide](AGENT_AND_MCP_INTEGRATION_GUIDE.md#hard-speaker-safety-bounds) has the details, and the owner can
turn on `require_approval` or switch writing off.

## Build it, then share it

- **Star the repository:** a [star](https://github.com/blankenshipz/garage-audio) helps other garage builders find it.
- **Show your layout:** [open an issue](https://github.com/blankenshipz/garage-audio/issues) with your zones, DAC, channel map and distances. Tell us what did not work, too.
- **Recommend an outdoor speaker:** say how long it has been outside, in what weather, and how you mounted it. An [issue](https://github.com/blankenshipz/garage-audio/issues) is enough.
- **Contribute a layout:** add it to `sample_layouts.json`, run `--all`, and send a [pull request](https://github.com/blankenshipz/garage-audio/pulls).
  [CONTRIBUTING](../CONTRIBUTING.md) explains how.

**Leave out** serial numbers, addresses, host names and tokens.

## Where next

- [Multi-zone garage and patio guide](MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md): mono patios, a shed, and more channel maps.
- [Outdoor patio and 70 V guide](guides/outdoor-patio-and-70v-guide.md): long cable runs and many small speakers.
- [Room blueprints](CASE_STUDIES_AND_ROOM_BLUEPRINTS.md): complete configurations for other garages.
