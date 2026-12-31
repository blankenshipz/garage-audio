# Multi-zone garage and patio guide: one DAC, several zones

Music in the garage, at the workbench and out on the patio, from **one multi-channel USB DAC, CamillaDSP and Music Assistant**. This guide
has three channel maps to copy, and a kit that turns each one into a checked CamillaDSP configuration.

**Try it now, without audio hardware.** You need Python 3.13 or newer, and nothing else to install:

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/multi-zone-kit/zone_builder.py --verify
```

If this is useful, [star the repository](https://github.com/blankenshipz/garage-audio) so that other builders find it. Then
[tell us about your zones](https://github.com/blankenshipz/garage-audio/issues).

> **Status: these are designs, not test results.** The kit checks a configuration on paper. The three systems have not been built and
> measured by this project ([status](../README.md#status)). All frequencies, trims and delays are example values.

## Read this first

```mermaid
flowchart LR
  MA["Music Assistant<br/>one player"] --> C["Your CamillaDSP<br/>routing, EQ, delay, limiter last"] --> DAC["Multi-channel<br/>USB DAC"]
  DAC --> A1["Garage amplifier"] --> G["Garage speakers and sub"]
  DAC --> A2["Patio amplifier"] --> P["Outdoor speakers"]
  DAC --> A3["Bench amplifier"] --> B["Workbench monitors"]
```

- **You run this CamillaDSP yourself.** The Docker stack of this project [serves one zone](MULTI_ZONE_WORKSHOP_ARCHITECTURES.md#what-is-built-and-what-is-not)
  with two to four outputs. Do not load these files into it, and never let two programs open the same DAC.
- **So you also own the protection.** The limits that the stack enforces, including its 4-hour play cap, do not reach your own CamillaDSP. The kit builds
  limiters and high-passes into the file; nothing watches it while it runs.
- **All zones play the same music.** The DAC gets one stereo stream. Zones differ in level, EQ, delay and ceiling. If you want different music, or
  a volume slider per zone, use [one player per zone](MULTI_ZONE_WORKSHOP_ARCHITECTURES.md#blueprint-1-two-car-garage-and-patio).
- **One DAC keeps the zones in step.** All outputs share a clock, so they do not drift apart as separate network players can.

To bring Music Assistant into your own CamillaDSP, follow [route B: one hub, one rate, one limiter](STREAMING_AND_SOURCE_INTEGRATION.md#route-b-one-hub-one-rate-one-limiter).

## Choose a template

| You have | Template | DAC | Spare |
|---|---|---|---|
| A garage and a patio or driveway | [`garage-plus-patio-4ch`](#1-garage-stereo-and-mono-patio-4-channels) | 4 outputs | None |
| A garage with a sub, and a bench where you sit close | [`garage-21-plus-workbench-6ch`](#2-garage-21-and-workbench-6-channels) | 6 outputs | Channel 5 |
| A garage, a patio and a shed | [`three-zone-shop-patio-shed-8ch`](#3-garage-21-patio-and-shed-8-channels) | 8 outputs | Channels 6 and 7 |

**Channels count from 0, jacks from 1.** Channel 2 is usually the jack labeled 3, but [prove it](guides/dac-channel-mapping-and-routing-guide.md#channels-from-0-jacks-from-1)
before you connect a speaker. If your DAC shows more channels than the template, raise `dac_channels` and list the extra ones as spare.

In the tables, HPF is a high-pass and LPF a low-pass. All are fourth order: Linkwitz-Riley, except the Butterworth subsonic filter. Every chain ends with its limiter.

### 1. Garage stereo and mono patio, 4 channels

| DAC channel | Zone | Speaker | Processing | Limiter ceiling |
|---|---|---|---|---|
| 0 | Garage | Left | -3 dB at 250 Hz | -1 dBFS |
| 1 | Garage | Right | The same | -1 dBFS |
| 2 | Patio | Outdoor speaker A, L+R | HPF 80 Hz, low shelf -3 dB at 150 Hz, -2 dB at 3 kHz, trim -6 dB, delay 10 ms | **-9 dBFS** |
| 3 | Patio | Outdoor speaker B, L+R | The same | **-9 dBFS** |

**Wiring:** channels 0 and 1 go to the garage amplifier, 2 and 3 to a second stereo amplifier for the patio. Keep both amplifiers indoors and dry.

**The delay** belongs to the closer speakers. If you sit on the patio and the garage is about 3.4 m further away, its sound arrives 10 ms later, so
the patio waits 10 ms. Sound travels about 0.34 m per millisecond. Measure your own distances, or use 0 if you cannot hear one zone from the other.

### 2. Garage 2.1 and workbench, 6 channels

| DAC channel | Zone | Speaker | Processing | Limiter ceiling |
|---|---|---|---|---|
| 0 | Garage | Main left | HPF 80 Hz, -3 dB at 160 Hz | -1 dBFS |
| 1 | Garage | Main right | The same | -1 dBFS |
| 2 | Garage | Ported sub, L+R, port tuned to 30 Hz | **Subsonic HPF 25 Hz**, LPF 80 Hz, -4 dB at 45 Hz, trim -3 dB | -3 dBFS |
| 3 | Workbench | Monitor left | HPF 70 Hz, low shelf -2 dB at 200 Hz, **trim -12 dB**, delay 6.5 ms | -6 dBFS |
| 4 | Workbench | Monitor right | The same | -6 dBFS |
| 5 | Spare | Nothing | Not routed, silent | None |

**Wiring:** channels 0 and 1 to the main amplifier, 2 to the line input of the sub, 3 and 4 to powered monitors or a small amplifier. If the sub
has its own crossover, switch it off or turn it all the way up, so that only one is at work.

**Why -12 dB at the bench:** you sit half a meter to a meter away, so a little level is enough. Near monitors let you keep the whole
garage quieter. They are still loud up close: see [workbench monitoring](guides/headphone-and-workbench-monitoring.md) and [hearing safety](guides/hearing-safety-and-noise-dose-guide.md).

### 3. Garage 2.1, patio and shed, 8 channels

| DAC channel | Zone | Speaker | Processing | Limiter ceiling |
|---|---|---|---|---|
| 0 | Garage | Main left | HPF 80 Hz, -3 dB at 160 Hz, trim -1 dB | -1 dBFS |
| 1 | Garage | Main right | The same | -1 dBFS |
| 2 | Garage | Ported sub, L+R, port tuned to 30 Hz | **Subsonic HPF 25 Hz**, LPF 80 Hz, -4 dB at 45 Hz, trim -3 dB | -3 dBFS |
| 3 | Patio | One output, L+R | HPF 80 Hz, low shelf -3 dB at 150 Hz, -2 dB at 3 kHz, trim -6 dB, delay 8 ms | **-9 dBFS** |
| 4 | Shed | Left | HPF 60 Hz, -2.5 dB at 315 Hz, high shelf -1.5 dB at 8 kHz, trim -4 dB, delay 12 ms | -6 dBFS |
| 5 | Shed | Right | The same | -6 dBFS |
| 6 | Spare | Nothing | Not routed, silent. Free for a second patio speaker | None |
| 7 | Spare | Nothing | Not routed, silent. Free as a test output | None |

**Wiring:** the patio needs only one amplifier channel, or one 70 V amplifier for a chain of small speakers. Read [8 ohm or 70 V](guides/outdoor-patio-and-70v-guide.md#8-ohm-or-70-v)
first: a 70 V line can give a shock. For the shed, a balanced line-level cable to an amplifier there usually beats a long speaker cable. Between two
buildings, plan for ground loops and surges.

## Why the patio is mono

Stereo needs a listener who stays between two speakers. Outdoors, that person does not exist:

- **People move.** Whoever stands next to the left speaker hears the left channel, and misses what was mixed to the right.
- **There is no sweet spot.** Speakers hang where the eave is, often many meters apart, not in a triangle around a chair.

With L+R on every outdoor speaker, each place gets the whole song.

**Mono does not remove comb filtering.** Two speakers with the same signal still cancel at some frequencies wherever their distances differ. A stereo recording
does this too, for everything mixed to the center. What helps is that each listener is clearly closer to one speaker: aim each one at its own
area, with little overlap. See [coverage](guides/outdoor-patio-and-70v-guide.md#coverage-and-neighbors).

### Why each side is 6 dB down

If left and right carry the same signal, adding them doubles the voltage: +6.02 dB. A full-scale vocal in the center would clip. So the mixer takes half of each:

`0.5 × L + 0.5 × R`, and the result can never exceed full scale if neither input does.

In CamillaDSP this is a gain of `-6.0206` dB per source. **Do not round it to -6:** that sums to +0.02 dB, and the linter fails it unless a later cut covers the excess. Two consequences are normal: music
that differs between left and right gets about 3 dB quieter, and sounds that are in opposite phase disappear. The sub uses the same sum.

## Neighbors and late nights

Bass travels furthest and passes through walls, so it is what a neighbor hears. The templates treat outdoor zones differently in three ways:

| Measure | In the kit | What it does |
|---|---|---|
| High-pass | 60 to 80 Hz outdoors; the kit refuses less than 60 Hz | Removes the bass that carries, and which a small outdoor driver cannot play anyway |
| Low shelf | -3 dB at 150 Hz on the patio | Thins out the upper bass. Never fill it in again with a boost |
| Lower limiter ceiling | -9 dBFS on the patio, -1 dBFS in the garage | Peaks end 8 dB lower than in the garage |

**A ceiling in dBFS is not a sound level.** It bounds the signal into the amplifier. How loud that is depends on the amplifier gain and the speakers. Set the
gain once with loud music at the top of your volume range, measure at the property line, and then leave the knob alone. The limiter clips peaks; if it works all the
time, lower the trim instead. Estimate first:

```sh
python3 examples/neighbor-noise/property_line_budget.py --distance-m 15
```

### Mute the outdoor zones at night

Keep a second configuration for the night, with the outdoor outputs muted in the mixer. For `garage-plus-patio-4ch` these are outputs 2 and 3:

```yaml
      - dest: 2
        mute: true
        sources:
          - channel: 0
            gain: -6.0206
          - channel: 1
            gain: -6.0206
```

Do the same for `dest: 3`, lint the file, and load it at ten. Something of your own has to do that, for example a systemd timer, or simply the patio amplifier on a
switched outlet. **Switch amplifiers off first and on last.** No tool in this project mutes one zone of your own CamillaDSP for you. More: [neighbor noise and the
open door](guides/neighbor-noise-and-open-door.md).

## The subsonic rule for a ported sub

Below its port tuning, `Fb`, the air no longer holds the cone back. It moves further and further with little sound to show for it, until something breaks. A subsonic
high-pass is therefore **mandatory** for a ported sub. The kit asks for:

**corner ≥ max(18.0 Hz, 0.7 × Fb)**

| Port tuning | 0.7 × Fb | Lowest corner allowed |
|---|---|---|
| 20 Hz | 14 Hz | **18 Hz** |
| 25 Hz | 17.5 Hz | **18 Hz** |
| 30 Hz (templates) | 21 Hz | **21 Hz** |
| 40 Hz | 28 Hz | **28 Hz** |

The templates use 25 Hz, above their floor of 21 Hz. The [DSP linter](dsp-linter.md#high-pass-filters) accepts 0.65 × Fb, so the kit is stricter. Put the tuning from your
data sheet in `port_tuning_hz`. A sealed sub has no port and needs no such filter: delete `ported_sub_channels` and `port_tuning_hz`, and give the sub the role `main`. Background: [why a ported sub
unloads](guides/subwoofer-enclosure-and-subsonic-protection.md#why-a-ported-sub-unloads).

## Run the kit

The [kit](../examples/multi-zone-kit/README.md) has two files: [`zones.json`](../examples/multi-zone-kit/zones.json) with the templates and
[`zone_builder.py`](../examples/multi-zone-kit/zone_builder.py), which builds and checks them. It writes no file, opens no audio device and plays nothing.
The output below is copied from real runs.

### List the templates

```console
$ python3 examples/multi-zone-kit/zone_builder.py --list
Multi-zone templates:
  garage-plus-patio-4ch
      Garage stereo + mono patio, 4 outputs
      Stereo inside, the same mono signal on two outdoor speakers with a low ceiling.
  garage-21-plus-workbench-6ch
      Garage 2.1 + nearfield workbench, 6 outputs
      A ported sub behind a subsonic high-pass, and two small monitors at the bench.
  three-zone-shop-patio-shed-8ch
      Garage 2.1 + mono patio + stereo shed, 8 outputs
      Three zones, each with its own cuts, delay and limiter ceiling.
```

### Look at a channel map

```console
$ python3 examples/multi-zone-kit/zone_builder.py --template garage-21-plus-workbench-6ch
garage-21-plus-workbench-6ch: Garage 2.1 + nearfield workbench, 6 outputs
6 DAC channels, 2 capture channels, 48000 Hz

  ch 0  garage_left   L                 trim 0 dB, delay 0 ms, limiter -1 dBFS
        HPF 80 Hz, peaking 160 Hz -3 dB
  ch 1  garage_right  R                 trim 0 dB, delay 0 ms, limiter -1 dBFS
        HPF 80 Hz, peaking 160 Hz -3 dB
  ch 2  garage_sub    L+R at -6.02 dB   trim -3 dB, delay 0 ms, limiter -3 dBFS
        HPF 25 Hz, LPF 80 Hz, peaking 45 Hz -4 dB
  ch 3  bench_left    L                 trim -12 dB, delay 6.5 ms, limiter -6 dBFS
        HPF 70 Hz, lowshelf 200 Hz -2 dB
  ch 4  bench_right   R                 trim -12 dB, delay 6.5 ms, limiter -6 dBFS
        HPF 70 Hz, lowshelf 200 Hz -2 dB
  ch 5  spare: Not routed, so silent. Free for a second sub or a test output.

Subsonic floor: max(18, 0.7 x 30) = 21 Hz
```

### Verify everything

```console
$ python3 examples/multi-zone-kit/zone_builder.py --verify
PASS  garage-plus-patio-4ch: 4 outputs, linter pass, YAML read back pass, 0 violations, 0 warnings, 0 kit problems
PASS  garage-21-plus-workbench-6ch: 5 outputs, linter pass, YAML read back pass, 0 violations, 0 warnings, 0 kit problems
PASS  three-zone-shop-patio-shed-8ch: 6 outputs, linter pass, YAML read back pass, 0 violations, 0 warnings, 0 kit problems

PASS: 3 of 3 templates passed. Nothing was written, applied or played.
```

Each line covers two runs of the [DSP linter](dsp-linter.md): on the configuration itself, and on its YAML text after reading it back. Both must pass without a single
warning. The kit then checks its own rules: the subsonic corner, delays from 0 to 20 ms, limiters from -12 to -0.1 dBFS, mono sums at -6 dB or lower per source, the
outdoor high-pass, and that every DAC channel is routed or listed as spare. The exit status is 0 only if all templates pass.

### Generate the CamillaDSP configuration

```console
$ python3 examples/multi-zone-kit/zone_builder.py --template garage-plus-patio-4ch --emit-dsp
# garage-plus-patio-4ch: Garage stereo + mono patio, 4 outputs
# Generated by examples/multi-zone-kit/zone_builder.py. Example values, not applied.
# Replace both hw: placeholders, and the formats if your devices need others.
# Channels count from 0. The limiter is the last filter of every routed output.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 4
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  garage_main_eq_1:
    type: Biquad
    parameters:
      type: Peaking
      freq: 250
      q: 1.0
      gain: -3.0
  garage_main_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: true
  patio_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 80
      order: 4
  patio_eq_1:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 150
      q: 0.7
      gain: -3.0
  patio_eq_2:
    type: Biquad
    parameters:
      type: Peaking
      freq: 3000
      q: 1.0
      gain: -2.0
  patio_trim:
    type: Gain
    parameters:
      gain: -6.0
  patio_delay:
    type: Delay
    parameters:
      delay: 10.0
      unit: ms
  patio_limiter:
    type: Limiter
    parameters:
      clip_limit: -9.0
      soft_clip: true
mixers:
  route:
    channels:
      in: 2
      out: 4
    labels: [garage_left, garage_right, patio_a, patio_b]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: -6.0206
          - channel: 1
            gain: -6.0206
      - dest: 3
        sources:
          - channel: 0
            gain: -6.0206
          - channel: 1
            gain: -6.0206
pipeline:
  - type: Mixer
    name: route
  - type: Filter
    channels: [0, 1]
    names: [garage_main_eq_1, garage_main_limiter]
  - type: Filter
    channels: [2, 3]
    names: [patio_highpass, patio_eq_1, patio_eq_2, patio_trim, patio_delay, patio_limiter]
```

`volume_limit: 0.0` keeps the volume control of CamillaDSP from adding gain. Add `--json` to any command for machine-readable output.

### Make it yours

1. **Edit** `zones.json`: your channels, crossovers, port tuning and distances. Only cuts, never boosts.
2. **Check** it: `python3 examples/multi-zone-kit/zone_builder.py --verify`
3. **Save** it outside the checkout: `python3 examples/multi-zone-kit/zone_builder.py --template garage-plus-patio-4ch --emit-dsp > ../zones.yml`
4. **Replace** both `hw:` placeholders, and the sample formats if your devices need others. If capture and DAC have separate clocks, add rate adjustment as in
   [the hub example](STREAMING_AND_SOURCE_INTEGRATION.md#the-hub).
5. **Lint** the edited file: `python3 examples/dsp-linter/lint_dsp_config.py --config ../zones.yml`. With a ported sub, add `--ported-sub-channel garage_sub --port-tuning-hz 30`.
6. **Start with the amplifiers off.** Then test one output at a time, at low volume, as in [safe commissioning](MULTI_ZONE_WORKSHOP_ARCHITECTURES.md#safe-commissioning-for-every-blueprint).

## Let an agent help

There are two MCP servers, and [the cookbook](AGENT_MCP_COOKBOOK.md#which-server) explains both. **Changes apply directly by default,** without a confirmation, inside limits that are
enforced in code. What an agent can reach depends on who runs the DSP:

| | A zone on the Docker stack | The zones of this guide, on your own CamillaDSP |
|---|---|---|
| Check a configuration | `dsp_lint_check` (Ops) | `dsp_lint_check` (Ops) |
| Volume and mute | `audio_volume_set`, `audio_mute_set` | `ma_set_volume`, `ma_set_mute` (Ops) on your player: **all zones at once** |
| EQ, trims, delays | `dsp_eq_set`, `audio_sub_trim_set`, `audio_speaker_align_set` | Edit `zones.json`, verify, and load it yourself |
| Stop | `playback_stop` | `ma_stop_playback` (Ops) |
| 240-minute play cap | **Enforced by the device worker** | **Not enforced** |

### Check a plan before it is loaded

> "Generate the 6-channel template and lint it. The sub is ported and tuned to 30 Hz."

The agent runs `zone_builder.py --template garage-21-plus-workbench-6ch --emit-dsp --json` and passes the result as `config` to `dsp_lint_check`, together with:

```json
{"speaker_mode": "2.1", "ported_sub_channels": [2], "port_tuning_hz": 30}
```

This is read-only. It judges the argument, not what is running. An unsafe configuration is a normal answer with `safe: false`.

### Turn the garage down for the evening

> "It's nine. Garage to 25 percent, 3 dB less sub, and stop in an hour."

On a garage zone that the Docker stack plays, these calls to the Garage Audio MCP server change the sound at once:

| # | Tool | Arguments | Limit in code |
|---|---|---|---|
| 1 | `dsp_status` | none | Read-only. Shows the present trim |
| 2 | `audio_volume_set` | `{"level": 25}` | Headroom and limiter stay at every level |
| 3 | `audio_sub_trim_set` | `{"trim_db": -3}` | Cut-only. The value is absolute, so step 1 matters |
| 4 | `playback_sleep_timer_set` | `{"minutes": 60}` | 0 to 240, and it cannot extend the play cap |

A trim, EQ or delay change stops playback: press Play again, and set the timer after that. `dsp_revert` undoes the last sound change.

### Cut a boomy note, or line up two speakers

```json
{"channel": "mains", "filters": [{"type": "Peaking", "freq": 160, "q": 1.4, "gain": -3}]}
```

```json
{"speakers": {"left": {"delay_ms": 0.4, "trim_db": -1}}}
```

The first goes to `dsp_eq_set`, which **replaces** the whole correction EQ of that channel. The second goes to `audio_speaker_align_set`.

### Limits an agent cannot talk its way past

On the Docker stack, a value outside these limits is refused, not rounded:

| Setting | Allowed |
|---|---|
| Limiter | Always on and last, -12 to -0.1 dBFS. No tool switches it off |
| Correction EQ | Cut-only, -12 to 0 dB |
| Trims | -24 to 0 dB |
| Delays | 0 to 20 ms |
| Playback | **240 minutes (4 hours) from Play.** No tool, timer or scene extends it |

The kit uses the same ranges for its templates, so a zone that you later move to the stack fits. For your own CamillaDSP, set a stop yourself, for example an
automation that stops the player after four hours. The owner can make both servers stricter: see [ops MCP](ops-mcp.md#security-model) and
[safety invariants](guides/safety-invariants.md#the-table).

## Before the first evening outside

- Outdoor-rated speakers, a GFCI (RCD) outlet, and a [drip loop](guides/outdoor-patio-and-70v-guide.md#make-a-drip-loop) in every cable.
- A safety cable on every speaker that hangs above people.
- `--verify` passes, and so does the linter on the file you really load.
- Every output tested alone, at low volume, with the right speaker playing.
- You walked to the property line and listened, once by day and once at night.

## Build it, then share it

- **Try it with zero hardware:** run `python3 examples/multi-zone-kit/zone_builder.py --verify`, change a number in `zones.json`, and see what the checks say.
- **Star it:** a [star](https://github.com/blankenshipz/garage-audio) helps other garage builders find the project.
- **Share your multi-zone setup:** [open an issue](https://github.com/blankenshipz/garage-audio/issues), also if it did not work. Include the DAC model, the channel map, the
  zones, and what you had to change. **Leave out** serial numbers, addresses, host names and tokens.
- **Contribute a template:** add your zones to `zones.json`, run `--verify`, and send a [pull request](https://github.com/blankenshipz/garage-audio/pulls). Start with
  [CONTRIBUTING](../CONTRIBUTING.md).

Next: [multi-zone workshop architectures](MULTI_ZONE_WORKSHOP_ARCHITECTURES.md) for budgets and more layouts, the [outdoor zone advisor](outdoor-zone-advisor.md) for
coverage and weatherproofing, or the [zone sync planner](zone-sync.md) for zones on separate players.
