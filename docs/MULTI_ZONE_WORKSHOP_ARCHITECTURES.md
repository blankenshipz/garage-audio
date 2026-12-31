# Multi-zone workshop architectures: four blueprints

Garage and patio, noisy woodshop, active home studio, remote barn: four systems to copy, each with a signal flow, a DAC channel map,
three budget tiers and a safe way to switch it on. An AI agent can run the day-to-day part, inside speaker-safety limits that are
enforced in code.

**Try it now, without audio hardware.** You need Python 3.13 or newer:

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/dac-routing/verify_dac_routing.py --preset four-zone-workshop-on-8-out
```

If this is useful, [star the repository](https://github.com/blankenshipz/garage-audio) so that other builders find it. Then
[report your build](https://github.com/blankenshipz/garage-audio/issues/new/choose), above all if your DAC or layout is not covered yet.

> **Status: these are designs, not test results.** Only stereo playback on a Behringer UMC1820 has been reported to work, on one
> reference system ([status](../README.md#status)). The full stack is still
> [a porting job](../README.md#4-the-full-stack-is-a-porting-job). All numbers here are example values.

## Choose a blueprint

| Your situation | Blueprint | DAC outputs used | What plays it |
|---|---|---|---|
| Music in the garage and outside, with neighbors nearby | [1. Garage and patio](#blueprint-1-two-car-garage-and-patio) | 2 per zone | Docker stack plus a second player, or your own CamillaDSP |
| Music next to a dust collector, several people with phones | [2. Woodshop](#blueprint-2-woodshop-or-metalshop) | 3 | Docker stack, layout `2.1` |
| Critical listening and loud workouts, and you know crossovers | [3. Gym and studio](#blueprint-3-home-gym-and-studio-active-bi-amp-22) | 6 | **Your own CamillaDSP only** |
| A building you do not want to walk to | [4. Detached barn](#blueprint-4-detached-barn-headless-node) | 2 to 4 | Docker stack, managed remotely |

Not sure? Start with stereo in one zone. Every blueprint can grow from there.

### What is built, and what is not

| Label in this guide | Meaning |
|---|---|
| **Runtime** | Implemented in the Docker stack. Most of it is tested with software only, not on real speakers |
| **Planner** | Calculates or checks a plan. It plays nothing and applies nothing |
| **Manual** | You set it up yourself, outside this project |

Four limits shape every design below:

- **One Docker stack is one zone.** It opens one DAC, uses two to four outputs, and plays the same music on all of them.
  [Two zones on one DAC](recipes/README.md#not-supported) need your own CamillaDSP.
- **Bi-amp with subwoofers** is not a layout of the stack either.
- **There is no automatic ducking,** no noise sensor and no automatic source detection. Zones are turned down by a command.
- **The stack plays Spotify Connect only.** Its DAC does not open for AirPlay, Bluetooth, line-in or a Music Assistant library track, even if a
  player shows them as playing. Other sources need [a source hub and a CamillaDSP of your own](STREAMING_AND_SOURCE_INTEGRATION.md#read-this-first-two-routes).

**With your own CamillaDSP, the worker of the stack protects nothing.** The high-pass, the limiter and the 4-hour play cap are then
your job. The planners check your plan, not your running system.

## DAC cheat sheet

| Interface | Analog line outputs | Wiring notes | Garage Audio profile |
|---|---|---|---|
| Behringer UMC404HD | 4 | Use the PLAYBACK OUT jacks 1 to 4 (TRS, with RCA in parallel). The separate MAIN OUT pair (XLR and TRS) is no fifth and sixth output | None built in; [example profile](../examples/hardware-profiles/behringer-umc404hd.example.json) |
| Behringer UMC1820 | 10 | TRS: the main pair is 1 and 2, then 3 to 10. The reference system uses 3 and 4, and 5 for a sub | `behringer-umc1820`, verified |
| MOTU UltraLite-mk5 | 10 | TRS: the main pair, then line outputs 3 to 10. Check the routing in its own mixer | `motu-ultralite-mk5`, community |
| Focusrite Scarlett 18i20 | 10 | TRS line outputs. Check the routing and the monitor controls in its own software, because generations differ | None; falls back to `generic-usb-multichannel` |

- **These are analog jacks, not USB channels.** S/PDIF, ADAT and headphones can add channels. The UMC1820 profile has 12, for example.
  Set the policy to the count that [`--inspect`](hardware-profiles.md#1-inspect-it) shows.
- **An "8-channel" plan leaves the last two jacks of these three larger interfaces free.**
- **CamillaDSP counts from 0, jacks from 1.** Jack 3 is channel 2. The [channel mapping guide](guides/dac-channel-mapping-and-routing-guide.md)
  explains how to prove a map before you trust it.
- **Balanced cable:** TRS to XLR or TRS. For an RCA amplifier, use a cable made for it and keep it short.
- A front-panel volume knob may control only some outputs. In a bi-amp system that would shift the balance between the drivers.

About the **budget tiers**: they are rough planning ranges in US dollars, without speakers you already own, tools or
electrical work. They are not quotes. Check your own parts list with the [BOM advisor](bom-advisor.md).

## Blueprint 1: Two-car garage and patio

**For you if** you want the same music inside and on the driveway or patio, but a different sound and level in each.

### Signal flow

**Route A: one player per zone.** Each zone has its own volume and its own player.

```mermaid
flowchart LR
  S["Spotify app"] --> MA["Music Assistant"]
  MA --> G["Garage Audio stack<br/>cut-only EQ + limiter"] --> D1["USB DAC, outputs 1 and 2"] --> A1["Garage amplifier"] --> GS["Garage speakers"]
  MA -.->|not tested| P["Second player<br/>grouped, own volume"] --> D2["Its own DAC"] --> A2["Patio amplifier"] --> PS["Outdoor speakers"]
```

> **Check the second player before you buy it.** The firewall of the stack admits no player that has to connect back to Music Assistant from the LAN,
> such as Squeezelite, a Snapcast client or a speaker that fetches the stream. Grouping with the stack is untested. A multi-room system
> [of your own](STREAMING_AND_SOURCE_INTEGRATION.md#snapcast-multi-room) avoids this, but then you also run the DSP.

**Route B: one 4-output DAC with your own CamillaDSP.** The zones are always in step and each has its own curve, but you build and
protect it yourself.

### Channel map for route B

Behringer UMC404HD, PLAYBACK OUT jacks:

| Jack | CamillaDSP channel | Zone | Processing | Goes to |
|---|---|---|---|---|
| 1 | 0 | Garage left | -3 dB at 250 Hz, limiter -1 dBFS | Garage amplifier, left |
| 2 | 1 | Garage right | The same | Garage amplifier, right |
| 3 | 2 | Patio left | LR4 high-pass 80 Hz, low shelf -3 dB, trim -6 dB, limiter -3 dBFS | Patio amplifier, left |
| 4 | 3 | Patio right | The same | Patio amplifier, right |

For route A, only jacks 1 and 2 are in use, as layout `2.0`. A UMC1820 normally uses jacks 3 and 4 instead.

Save this plan as `garage-patio.json` and check it from the checkout:

```json
{"capture_channels": 2, "dac_outputs": 4, "play_cap_minutes": 240,
 "outputs": [
  {"dac_channel": 0, "role": "zone", "label": "Garage L", "sources": [{"capture": 0, "gain_db": 0}],
   "filters": [{"type": "peaking", "freq_hz": 250, "q": 1.0, "gain_db": -3}], "delay_ms": 0, "limiter_dbfs": -1},
  {"dac_channel": 1, "role": "zone", "label": "Garage R", "sources": [{"capture": 1, "gain_db": 0}],
   "filters": [{"type": "peaking", "freq_hz": 250, "q": 1.0, "gain_db": -3}], "delay_ms": 0, "limiter_dbfs": -1},
  {"dac_channel": 2, "role": "zone", "label": "Patio L", "sources": [{"capture": 0, "gain_db": 0}],
   "filters": [{"type": "highpass", "freq_hz": 80, "order": 4, "family": "linkwitz_riley"},
               {"type": "lowshelf", "freq_hz": 150, "q": 0.7, "gain_db": -3}], "trim_db": -6, "limiter_dbfs": -3},
  {"dac_channel": 3, "role": "zone", "label": "Patio R", "sources": [{"capture": 1, "gain_db": 0}],
   "filters": [{"type": "highpass", "freq_hz": 80, "order": 4, "family": "linkwitz_riley"},
               {"type": "lowshelf", "freq_hz": 150, "q": 0.7, "gain_db": -3}], "trim_db": -6, "limiter_dbfs": -3}]}
```

```sh
python3 examples/dac-routing/verify_dac_routing.py --plan-file garage-patio.json
python3 examples/dac-routing/verify_dac_routing.py --plan-file garage-patio.json --emit-yaml
```

The first command must end with `Status: PASS`. The second prints mixer, filters and pipeline for CamillaDSP, without the devices.

### Outdoor curve and quiet hours

Outside there are no walls to support the bass. **Do not fill it in with a boost:** it costs excursion and annoys the neighbors.
Check coverage, spill and the property line instead:

```sh
python3 examples/outdoor-zone/plan_patio_zone.py --preset covered-eave-patio
python3 examples/neighbor-noise/property_line_budget.py --distance-m 15
```

| Zone | How to keep it quiet at night |
|---|---|
| Garage | **Runtime:** a [quiet-hours rule](playback-schedules.md) caps the volume, applies a scene or stops playback |
| Patio, route A | **Manual:** its own schedule, for example an automation that lowers or stops that player. The garage rule does not touch the patio volume |
| Patio, route B | **Manual:** a second CamillaDSP configuration, or the amplifier knob |

This is a rule for `schedule_save`. Another rule can be stricter on school nights:

```json
{"id": "garage-night", "name": "Garage night", "days": "all",
 "start_hhmm": "22:00", "end_hhmm": "07:00", "max_volume_pct": 25, "scene_id": "late_night"}
```

**A rule does nothing by itself.** Something must call `schedule_evaluate` with `apply: true` regularly, for example every minute. See
[when you want the rules to act](guides/scenes-and-automation-recipes.md#when-you-want-the-rules-to-act).

### Turn a zone down at once

There is no automatic trigger, but one request to your agent, or one button, is enough:

| You want | Tool | Server |
|---|---|---|
| Garage quieter, or silent | `audio_volume_set`, `audio_mute_set` | Garage Audio MCP |
| Patio quieter, or silent (route A) | `ma_set_volume`, `ma_set_mute` with the id of the patio player | [Ops MCP](ops-mcp.md) |
| Everything off | `playback_stop` | Garage Audio MCP |

The ops server caps player volumes at `limits.ma_volume_max`, and `music_assistant.players` can limit which players it may control. Note the
old level first if you want to go back to it: nothing restores it for you.

Zones on separate players also need timing. The planner `garage-audio sync` calculates the delay;
[you set it yourself](guides/hardware-setups.md#blueprint-4-garage-and-patio-in-step).

### Budget

| Tier | Range | What you get |
|---|---|---|
| Starter | $250 to $500 | Garage only: 2-output DAC, used stereo amplifier, bookshelf speakers |
| Solid | $700 to $1,400 | Second player and amplifier, two weather-resistant speakers |
| Full | $1,800 to $3,500 | A garage subwoofer, wired network to both players, 70 V line for a long driveway |

### A Saturday

- **10:00** You wash the car. The agent joins the patio player, which you tested before, to the garage with `playback_group_set`.
- **14:00** A neighbor comes over. "Turn the patio down": one call, and the garage keeps playing.
- **20:30** Barbecue is over. The agent sends `playback_group_set` with an empty list, and the patio leaves the group.
- **22:00** Your scheduler calls `schedule_evaluate`, and the garage drops to 25 %. The volume does not come back up by itself in the morning.

**Commissioning extras:** use a GFCI (RCD) outlet outdoors and outdoor-rated speakers. Walk to the property line and listen before the first party.
A 70 V line [can give a shock](guides/outdoor-patio-and-70v-guide.md#safety-first).

## Blueprint 2: Woodshop or metalshop

**For you if** machines run for hours, sawdust is everywhere, and everybody wants to connect a phone.

### Signal flow

```mermaid
flowchart LR
  SP["Spotify Connect<br/>built in"] --> MA["Music Assistant"]
  MA --> DSP["Garage Audio stack<br/>shop scene, LR4 80 Hz, limiter"]
  DSP --> DAC["UMC1820"]
  DAC -->|OUT 3 and 4| AMP["Amplifier"] --> M["Two main speakers"]
  DAC -->|OUT 5| SUB["Powered subwoofer"]
  AB["AirPlay or Bluetooth<br/>your own receiver"] -.->|manual, not through the stack| H["Your own hub, CamillaDSP<br/>and a separate DAC"]
  R["Routing rules"] -.->|advice only| AG["You or your agent"] -.-> DSP
```

### Channel map

Behringer UMC1820, layout `2.1`:

| Jack | CamillaDSP channel | Role | Goes to |
|---|---|---|---|
| 1, 2 | 0, 1 | Unused | Nothing |
| 3 | 2 | Main left, above 80 Hz | Amplifier, left |
| 4 | 3 | Main right, above 80 Hz | Amplifier, right |
| 5 | 4 | Subwoofer, mono, below 80 Hz | Line or LFE input of the powered sub |
| 6 to 10 | 5 to 9 | Unused | Nothing |

On a UMC404HD, use jacks 1, 2 and 3 and leave 4 open. The [2.1 recipe](recipes/sub-2.1.md) has the wiring and the configuration.

### A clarity curve for tool noise

Fans and motors make steady noise that covers part of the music, and turning up to win only adds dose. **Cut bass and lower midrange
instead,** so that voices stand out at the same volume setting. These are arguments for `scene_save`:

```json
{"id": "shop-clarity", "name": "Shop clarity", "description": "Less bass and mud while machines run",
 "filters": {"mains": [{"type": "Lowshelf", "freq": 120, "q": 0.7, "gain": -6},
                       {"freq": 350, "q": 0.8, "gain": -3}],
             "sub": []},
 "sub_trim_db": -6, "max_volume_pct": 45, "duration_minutes": 120}
```

- Apply it with `scene_apply` when the collector starts, and undo it with `scene_revert`. **Nothing listens to the machines** and switches it for you.
- It replaces your room correction while it is active. `scene_revert` brings that back.
- A change of EQ stops playback. Press Play again.
- In a metalshop, compare it with the built-in `speech_podcast` scene. It is a starting point, not a measured curve.

### Who gets to play

**Planner:** routing rules write down which source has priority and with what limits. The lowest number wins:

```sh
export PYTHONPATH="$PWD"
garage-audio() { python3 -B -m garage_audio.cli "$@"; }
garage-audio routing add --id shop-spotify --name "Shop Spotify" --source spotify --priority 10 \
  --window-start 08:00 --window-end 18:00 --scene shop-clarity --max-volume 45 --state-dir ../shop-rules
garage-audio routing add --id shop-airplay --name "Shop AirPlay" --source airplay --priority 20 \
  --scene shop-clarity --max-volume 40 --cut-only-trim-db -3 --state-dir ../shop-rules
garage-audio routing add --id shop-bluetooth --name "Guest Bluetooth" --source bluetooth --priority 30 \
  --max-volume 35 --max-play-minutes 60 --cut-only-trim-db -6 --state-dir ../shop-rules
garage-audio routing conflicts --state-dir ../shop-rules
garage-audio routing evaluate --source bluetooth --time 10:00 --day tue --state-dir ../shop-rules
```

**These rules only give an answer. Nothing applies them,** and no source interrupts another one. **The number ranks rules, not live
streams:** you name the source that is playing, and `evaluate` returns its scene and limits. An agent can then carry them out with
`scene_apply` and `audio_volume_set`.

`playback_source_switch` changes the input of the player, if Music Assistant offers more than one, but the stack still opens its DAC for Spotify
Connect only. The source names in the rules do not install a receiver: see [streaming and source integration](STREAMING_AND_SOURCE_INTEGRATION.md).

### Protect your hearing first

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset woodshop-dust-collector-warn
```

In that example the collector alone, at 85 dBA for four hours, uses 50 % of the daily NIOSH dose, before any music. No volume setting
fixes that. Quieten the machine or wear protection, and **never turn the music up to drown out a tool**.

This is a **planner** with typical values. The project does not measure your dose while you work. More: [hearing safety guide](guides/hearing-safety-and-noise-dose-guide.md).

### Budget

| Tier | Range | What you get |
|---|---|---|
| Starter | $300 to $600 | 2-output DAC, amplifier, two efficient speakers above the dust line |
| Solid | $800 to $1,500 | UMC1820 or UMC404HD, powered sub, filtered and ventilated cabinet |
| Full | $2,000 to $4,000 | High-efficiency PA speakers, measurement microphone, separate circuit for the audio |

### A Tuesday

- **08:00** Hand work. Spotify plays with the normal room correction.
- **10:00** The collector starts. Ear protection on, then "shop clarity, please": the agent applies the scene, and you press Play.
- **13:00** A guest wants to play music. With Spotify, their phone picks the same speakers. For Bluetooth you need your own hub: the agent runs `evaluate`, and you set the 35 % there by hand.
- **17:00** Machines off. `scene_revert`, and a sleep timer of 60 minutes.

**Commissioning extras:** keep the DAC and amplifiers out of the dust but [ventilated](guides/amp-rack-thermal-and-power-guide.md). Add up the
circuit with `garage-audio power budget` before audio and machines share it. Secure speakers overhead with a
[safety cable](mounting-advisor.md#safety-rules).

## Blueprint 3: Home gym and studio, active bi-amp 2.2

**For you if** you have built systems before and your two-way speakers have separate terminals for woofer and tweeter.

> **The Docker stack cannot play this layout.** You run your own CamillaDSP, and nothing enforces the limits for you. If you want them
> enforced, build the four-output [bi-amp recipe](recipes/bi-amp.md) without subs, or the [2.2 recipe](recipes/dual-sub-2.2.md) with
> passive speakers.

### Signal flow

```mermaid
flowchart LR
  IN["Player, L and R"] --> EQ["Cut-only EQ"]
  EQ --> W["LR4 80 to 2000 Hz"] --> LW["Limiter"] --> O12["OUT 1, 2"] --> AW["Amplifier"] --> WO["Woofers L, R"]
  EQ --> T["LR4 HIGH-PASS 2000 Hz<br/>never below 800 Hz"] --> LT["Limiter"] --> O34["OUT 3, 4"] --> AT["Amplifier"] --> C["Series capacitors"] --> TW["Tweeters L, R"]
  EQ --> S["L+R at -6.02 dB each<br/>LR4 low-pass 80 Hz"] --> LS["Limiter per sub"] --> O56["OUT 5, 6"] --> SU["Two powered subs,<br/>opposite walls"]
```

### Channel map

MOTU UltraLite-mk5, or another interface with at least six analog outputs:

| Jack | CamillaDSP channel | Role | Filters | Goes to |
|---|---|---|---|---|
| 1 (main left) | 0 | Woofer left | LR4 80 to 2000 Hz | Amplifier A, left |
| 2 (main right) | 1 | Woofer right | LR4 80 to 2000 Hz | Amplifier A, right |
| 3 | 2 | **Tweeter left** | **LR4 high-pass 2000 Hz**, trim -4 dB | Amplifier B, left, then capacitor |
| 4 | 3 | **Tweeter right** | **LR4 high-pass 2000 Hz**, trim -4 dB | Amplifier B, right, then capacitor |
| 5 | 4 | Sub 1 | L+R, LR4 low-pass 80 Hz | Powered sub, left wall |
| 6 | 5 | Sub 2 | L+R, LR4 low-pass 80 Hz | Powered sub, right wall |
| 7 to 10 | 6 to 9 | Unused | None | Nothing |

The woofers are on 1 and 2 because many programs send full-range sound there. **The `bi-amp` layout of the stack has the
tweeters first.** Never carry a cable map from one to the other.

Save this as `studio-biamp-22.json`:

```json
{"capture_channels": 2, "dac_outputs": 10, "play_cap_minutes": 240, "unused_outputs": [6, 7, 8, 9],
 "outputs": [
  {"dac_channel": 0, "role": "woofer_left", "sources": [{"capture": 0, "gain_db": 0}], "limiter_dbfs": -1,
   "filters": [{"type": "highpass", "freq_hz": 80, "order": 4, "family": "linkwitz_riley"},
               {"type": "lowpass", "freq_hz": 2000, "order": 4, "family": "linkwitz_riley"}]},
  {"dac_channel": 1, "role": "woofer_right", "sources": [{"capture": 1, "gain_db": 0}], "limiter_dbfs": -1,
   "filters": [{"type": "highpass", "freq_hz": 80, "order": 4, "family": "linkwitz_riley"},
               {"type": "lowpass", "freq_hz": 2000, "order": 4, "family": "linkwitz_riley"}]},
  {"dac_channel": 2, "role": "tweeter_left", "sources": [{"capture": 0, "gain_db": 0}], "trim_db": -4, "limiter_dbfs": -3,
   "filters": [{"type": "highpass", "freq_hz": 2000, "order": 4, "family": "linkwitz_riley"}]},
  {"dac_channel": 3, "role": "tweeter_right", "sources": [{"capture": 1, "gain_db": 0}], "trim_db": -4, "limiter_dbfs": -3,
   "filters": [{"type": "highpass", "freq_hz": 2000, "order": 4, "family": "linkwitz_riley"}]},
  {"dac_channel": 4, "role": "subwoofer", "label": "Sub 1", "sources": [{"capture": 0, "gain_db": -6.02}, {"capture": 1, "gain_db": -6.02}],
   "limiter_dbfs": -2, "filters": [{"type": "lowpass", "freq_hz": 80, "order": 4, "family": "linkwitz_riley"}]},
  {"dac_channel": 5, "role": "subwoofer", "label": "Sub 2", "sources": [{"capture": 0, "gain_db": -6.02}, {"capture": 1, "gain_db": -6.02}],
   "limiter_dbfs": -2, "filters": [{"type": "lowpass", "freq_hz": 80, "order": 4, "family": "linkwitz_riley"}]}]}
```

```sh
python3 examples/dac-routing/verify_dac_routing.py --plan-file studio-biamp-22.json
# A tweeter high-pass that is too low must fail:
python3 examples/dac-routing/verify_dac_routing.py --plan-file studio-biamp-22.json --tweeter-hpf-hz 600
```

The first command ends with `Status: PASS`, the second with `Status: FAIL`. This plan is for **sealed** subs. For ported ones, set `ported` and
`port_tuning_hz` and add a subsonic high-pass, or the verifier fails the plan.

### Rules that protect the tweeters

1. **Use the highest of three limits:** 800 Hz, twice the resonance of the tweeter, and the lowest crossover its maker allows. 800 Hz alone is too
   low for many tweeters.
2. **Add a series capacitor to each tweeter.** It guards against direct current and helps against thumps. It does not replace the high-pass.
3. **Remove the metal links** between the speaker terminals, and bypass the passive crossover.
4. **EQ only cuts.** A dip caused by the room is not filled with a boost: move the sub or the seat.

Check your own drivers with [`verify_biamp_crossover.py`](guides/active-biamp-crossover-guide.md), and the finished configuration with the
[DSP linter](dsp-linter.md).

### Two opposing subs

Subs halfway along opposite walls even out the bass between the bench and the desk. This calculates an example room:

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli multisub optimize --preset living_room_opposing
```

In that room the plan evens out the seats but makes the overall response slightly less flat, and it says so. Do not copy its delays: measure each sub
at each seat and use [your own data](multisub-optimizer.md#input-files). Opposing placement is not the same as wiring one sub with reversed polarity.

### Budget

| Tier | Range | What you get |
|---|---|---|
| Starter | $500 to $900 | The 4-output bi-amp recipe on a UMC404HD: two stereo amplifiers, no subs |
| Solid | $1,500 to $2,800 | UMC1820, two powered subs, calibrated USB microphone |
| Full | $3,500 to $7,000 | UltraLite-mk5 or 18i20, matching amplifiers, room treatment |

### A Thursday

- **06:30** Workout. The volume stays where the [loudness planner](loudness-planner.md) said there is headroom. Rubber mats do not stop bass, so the subs are turned down.
- **19:00** Mixing. You load your flat, cut-only configuration and listen at a moderate level.
- **21:00** You want to try a 1600 Hz crossover. You change the plan, run both verifiers, compare with `garage-audio profile-diff`, and only then load it, with the amplifiers off.

**Commissioning extras:** the tweeters stay disconnected until every jack has been proven with a cheap speaker. Then follow the
[checklist before the first power-on](guides/active-biamp-crossover-guide.md#before-the-first-power-on).

## Blueprint 4: Detached barn, headless node

**For you if** the audio host is in another building, without a screen, and you want to look after it from the house or from the road.

### Signal flow

```mermaid
flowchart LR
  subgraph H["You, anywhere"]
    C["MCP client"]
    B["Browser"]
  end
  subgraph N["Barn host, services on loopback"]
    O["Ops MCP server"]
    D["Dashboard :8098"]
    W["Device worker<br/>limits enforced here"]
  end
  C ==>|"VPN: MCP over SSH stdio"| O
  B ==>|"VPN: tunnel or private HTTPS"| D
  O --> D --> W --> DAC["USB DAC"] --> A["Amplifier"] --> SP["Barn speakers"]
  O -.->|status, logs, bounded recovery| W
```

### Channel map

Focusrite Scarlett 18i20, layout `2.2` for a long building. Any DAC with four outputs works, and for plain stereo you use jacks 1 and 2 only:

| Jack | CamillaDSP channel | Role | Goes to |
|---|---|---|---|
| 1 | 0 | Main left | Main amplifier, left |
| 2 | 1 | Main right | Main amplifier, right |
| 3 | 2 | Sub 1 | Powered sub at one end |
| 4 | 3 | Sub 2 | Powered sub at the other end |
| 5 to 10 | 4 to 9 | Unused | Nothing |

The 18i20 has no built-in profile. Run `--inspect`, enter its real channel count, format and rate, and please
[tell us what you found](https://github.com/blankenshipz/garage-audio/issues/new/choose).

### Connect the agent

The project does not install a VPN. Set up Tailscale, WireGuard or another private network yourself. Then:

1. **On the barn host,** start with an ops configuration that can only read. Its state directory must be private (mode 0700) and owned by the account that runs the server:

   ```json
   {"allow_write": false, "allow_playback": false, "allow_measure": false,
    "state_dir": "/absolute/path/to/ops-state",
    "worker": {"url": "http://127.0.0.1:8098", "token_file": "/absolute/path/to/dashboard-token"}}
   ```

2. **Check it:** `python -m garage_audio.ops_mcp --config /absolute/path/to/ops-config.json --check-config`
3. **On your computer,** use the [ready template](../examples/mcp-clients/tailscale-ssh-stdio.json) and follow
   [remote over SSH or Tailscale](guides/mcp-client-setup.md#remote-over-ssh-or-tailscale).
4. **Turn on writes later,** when you trust the setup. The speaker-safety limits hold either way.

**What "zero SSH" means here:** you need no interactive shell for daily operations. The recommended MCP connection still uses SSH underneath, as an encrypted pipe
without any open MCP port. If you want no SSH at all, use the dashboard through
[Tailscale Serve](guides/deployment-and-operations.md#tailscale-serve-never-funnel), which needs some preparation.

**Never** use a public port forward or Tailscale Funnel, and never publish the CamillaDSP websocket.

### Day-2 operations without a shell

| Question or task | Ops MCP tool | Needs writes |
|---|---|---|
| Is everything all right? | `get_status`, `get_heartbeat` | No |
| Why is there no sound? | `diagnose`, `diagnostics_analyze` | No |
| What do the logs say? | `get_recent_logs` | No |
| What would a recovery do? | `plan_recovery` | No |
| Recover the stack | `recover_audio_stack` | Yes |
| Which sound settings are active? | `dsp_get_config`, `tuning_status` | No |
| Undo the last correction | `room_revert_correction` | Yes |
| Has the sound drifted since spring? | `acoustic_history_drift` | No |

**You still need a shell or a visit for** operating system and image updates, root-owned policies, changes to the device policy, and everything
physical. A recovery cannot repair a cable, a blown fuse or a dead network link. Plan a second way in before you lock the door.

For more than one building, [fleet profiles](fleet-profiles.md) keep a list of systems and plan which one a setup suits. They do not
push anything to a remote host.

### Budget

| Tier | Range | What you get |
|---|---|---|
| Starter | $350 to $700 | Used x86-64 mini PC, 2-output DAC, amplifier, two speakers |
| Solid | $900 to $1,800 | 4-output DAC, two powered subs, wired link, small UPS for host and network |
| Full | $2,500 to $5,000 | 18i20 or UltraLite-mk5, PA speakers, fiber link, ventilated and dry rack |

The Docker stack needs x86-64; a Raspberry Pi [is not supported](hardware-compatibility.md#what-else-you-need). Between two buildings,
fiber avoids an electrical connection and its surge and ground-loop risk.

### A cold Monday

- **07:00** From the kitchen: "Is the barn all right?" The agent calls `get_status` and reports a fault.
- **07:02** `diagnose` says that the DAC is missing. The agent does not guess: it asks you to check its power.
- **07:20** You switch the DAC on. The agent shows `plan_recovery`, you agree, and it runs `recover_audio_stack`.
- **07:25** It confirms with `get_status`. **You** confirm that you hear something: software cannot prove that.

**Commissioning extras:** do the first start on site, never remotely. Test a power cut and a network outage. If the equipment is colder than the air and wet
with condensation, [leave it off](environment-advisor.md).

## Safe commissioning for every blueprint

1. **Check the plan offline.** Run the verifier of your blueprint. A `PASS` judges the plan, not your cables.
2. **Wire with the power off,** and label both ends of every cable.
3. **Switch amplifiers on last and off first,** at minimum volume. Starting the service [can make sound](operations/install.md#9-first-start).
4. **Prove every jack, one at a time.** On the stack, `speaker_identify` plays tones at -20 dBFS or lower. With your own CamillaDSP, use a quiet
   signal and a cheap speaker. Connect tweeters last.
5. **Read the configuration back.** On the stack, `dsp_status` must show your layout, outputs and tweeter high-pass.
6. **Play quietly, then raise slowly.** Stop at hum, distortion or a hot smell.
7. **Measure, then cut.** Keep measurement signals at or below -12 dBFS, and never boost.
8. **Practice the way back** before the first party: `playback_stop`, `dsp_revert`, and the amplifier switch.

What the Docker stack enforces: correction EQ from -12 to 0 dB, a limiter that cannot be removed, a bi-amp tweeter high-pass of at least 800 Hz, and a
[4-hour play cap](../README.md#hard-speaker-safety-guarantees). These bound the signal, not the loudness. The full procedure is in the
[commissioning runbook](guides/commissioning-runbook.md).

## Build it, then tell us

This project has one verified installation. **Yours could be the second.** The most useful things you can do:

- **Try it:** the [five-minute sandbox](guides/open-source-adoption.md#five-minute-sandbox-without-hardware) needs no hardware. The
  [quickstart](guides/quickstart.md) shows what comes next.
- **Star it:** a [star](https://github.com/blankenshipz/garage-audio) helps other garage builders find the project.
- **Report your build or DAC:** [open an issue](https://github.com/blankenshipz/garage-audio/issues/new/choose), also if it did not work. Include the DAC model,
  channels, format, rate, layout and the last step you reached. **Leave out** serial numbers, addresses, host names and tokens.
- **Contribute:** send a DAC profile, a channel map or a fix as a [pull request](https://github.com/blankenshipz/garage-audio/pulls). Start with
  [CONTRIBUTING](../CONTRIBUTING.md).

Next: [streaming and source integration](STREAMING_AND_SOURCE_INTEGRATION.md), [hardware wiring and safety](guides/hardware-wiring-and-safety.md),
or [connecting an AI agent](guides/agent-integration.md).
