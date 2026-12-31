# 5 Complete Weekend Garage Audio Build Blueprints

**Pick a tier. Run the 60-second offline check before you spend a dollar. Then build, and show us what you built.**

1. **Pick a tier** from the table below. Start with the smallest one that covers your garage.
2. **Run the [60-second BOM and safety pre-flight](#the-60-second-pre-flight).** It needs Python 3.13, and no audio hardware.
3. **[Star the repository](https://github.com/blankenshipz/garage-audio)** and share the link, so that the next builder finds it. Then
   [share your build](#share-your-build).

| Tier | Build | Rough cost | Outputs | On the Docker stack |
|---|---|---|---|---|
| [1](#tier-1-budget-20-workbench-stereo) | Budget 2.0 workbench stereo | $250 | 2 | Layout `2.0` |
| [2](#tier-2-classic-2-car-garage-21-with-a-ported-sub) | Classic 2-car garage 2.1, ported sub | $600 | 3 | Layout `2.1` |
| [3](#tier-3-loud-and-clean-bi-amp-rig) | Loud and clean bi-amp rig | $950 | 4 | Layout `bi-amp`, without a sub |
| [4](#tier-4-multi-zone-shop-and-patio-rig) | Shop plus driveway or patio | $1,200 | 2 + 2 | Garage zone only. The second zone is planning only |
| [5](#tier-5-vintage-receiver-and-old-laptop) | Vintage receiver and old laptop | $0 to $100 | 2 | Layout `2.0` |

**How this page differs:** it sorts builds by budget and adds agent prompts. The
[garage build blueprints](guides/garage-build-blueprints.md) sort by room and problem, as JSON files that you can edit and check.

## What one weekend gets you

Be realistic before you order parts:

- **This weekend:** the plan, the parts check, the wiring, and configuration files that pass the offline pre-flight.
- **Sound through the full stack can take longer.** Installing it is still
  [a porting job](guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job). No images are published, and nobody but the author
  has reported a complete installation.
- **What has played on real hardware:** Spotify stereo on one Behringer UMC1820, as reported by the author. The layouts 2.1, 2.2 and
  bi-amp, the limiter and room correction are tested in software only. See the [status](../README.md#status).

If you get further than that, your report is news.

## The 60-second pre-flight

In a Bourne-like shell such as bash:

```sh
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
```

Define this helper once per terminal, in the root of the checkout. With the package installed, you do not need it:

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }
```

Check a sample parts list and its signal chain:

```sh
for check in signal_chain:chain parts_budget:budget; do
  python3 -c 'import json, sys
checks = json.load(open("examples/garage-builds/budget-2car-21-shop.json"))["checks"]
print(json.dumps(next(c["payload"] for c in checks if c["name"] == sys.argv[1])))' "${check%%:*}" \
    | garage-audio bom "${check##*:}" -
done
```

Then check the shape of the host files and a DSP profile:

```sh
python3 examples/commissioning/preflight_check.py \
  --device-policy examples/deploy/docker-device.example.json \
  --boot-config examples/deploy/audio-boot.example.json \
  --dsp-profile examples/dsp-profiles/21-bookshelf-sealed-sub.yml
```

These templates pass with placeholder warnings. Before the first sound, run it again with **your** three files:
[commissioning runbook](guides/commissioning-runbook.md#1-offline-pre-flight).

**Everything in the pre-flight blocks on this page is offline.** The commands calculate from the numbers you type. They buy, play, write
and apply nothing. Exit status 0 means pass or warn, so read the warnings. A pass is not an approval of your wiring.

## The safety envelope of every tier

| Limit | Value |
|---|---|
| Protection limiter | -12.0 to -0.1 dBFS, last on every output, no "off" |
| Correction EQ | Cut-only: -12 to 0 dB, never a boost |
| Speaker trim | -24 to 0 dB |
| Playback cap | 4 hours (240 minutes), then `playback_cap_reached`. Nothing extends it |
| Bi-amp tweeter high-pass | Mandatory, 800 to 8000 Hz |
| Ported sub high-pass | Good at 0.75 to 0.85 x the port tuning. **You set it:** the software does not know your port |
| Test signals | Measurement sweeps at most -12 dBFS, identification tones at most -20 dBFS |

- **The device worker of the Docker stack enforces these limits, except the match to your port.** If you run a CamillaDSP of your own,
  nothing enforces them, and they are your job.
- **They bound the digital signal, not the loudness.** Amplifier gain can still overload a speaker or hurt your ears.
- **Amplifiers go on last and off first.** Do the [pre-power-on checklist](guides/hardware-wiring-and-safety.md#pre-power-on-checklist).
- **Never lift the safety earth or bypass a GFCI.** Leave fixed mains wiring to a licensed electrician.

More: [safety invariants](guides/safety-invariants.md).

## Before you use the prompts

The prompts need a running stack and a [connected MCP client](guides/mcp.md). There are two servers, and each prompt says which one it
needs:

- **Garage Audio MCP** controls the running system. **Its changes apply directly, without a confirmation step.**
- **Ops MCP** has the planners, such as `limiter_design`. The planners change nothing, and you can use them before you have hardware.

**The owner decides what agents may do.** The shipped tuning policy example has `hardware_apply` and `measurement` set to `false`. Then DSP
changes, sweeps and `speaker_identify` are refused, and that is not a fault. See the
[tuning policy](operations/install.md#10b-tuning-policy).

Prompts marked **audible** make sound. Stay in the room, start with the amplifiers low, and keep a hand near the power switch.

## Tier 1: budget 2.0 workbench stereo

**About $250. For a first system at one bench.** Two speakers, one small amplifier and no crossover to get wrong.

### Parts

All prices on this page are rough estimates, not quotes. Used parts are fine.

| Item class | Qty | Rough price |
|---|---|---|
| Used x86_64 mini-PC with wired Ethernet | 1 | $80 |
| Class-compliant 2-channel USB DAC, 48 kHz | 1 | $25 |
| Compact Class-D stereo amplifier with a volume knob | 1 | $45 |
| Passive bookshelf speaker, 8 ohm | 2 | $40 each |
| Speaker cable and interconnects | 1 set | $20 |
| **Total** | | **$250** |

arm64 boards such as a Raspberry Pi [are not supported](hardware-compatibility.md#what-else-you-need).

### Channel map

| DAC output | Amplifier | Driver |
|---|---|---|
| 1 | Channel 1 (left) | Left bookshelf |
| 2 | Channel 2 (right) | Right bookshelf |

### Offline pre-flight

```sh
garage-audio bom chain - <<'JSON'
{"topology": "2.0",
 "dac": {"channels": 2, "output_type": "unbalanced", "max_output_vrms": 2.0, "sample_rate_hz": 48000},
 "amps": [{"name": "Class-D stereo amplifier", "channels": 2, "rated_watts_8ohm": 50, "rated_watts_4ohm": 80,
           "min_load_ohm": 4, "input_sensitivity_vrms": 1.0, "input_type": "unbalanced"}],
 "speakers": [
   {"name": "Left", "role": "main", "nominal_ohm": 8, "rms_watts": 60, "sensitivity_db_1w1m": 87},
   {"name": "Right", "role": "main", "nominal_ohm": 8, "rms_watts": 60, "sensitivity_db_1w1m": 87}],
 "cables": {"interconnect_length_m": 1.5, "speaker_run_m": 4, "speaker_awg": 16},
 "bringup_accessories": {"measurement_mic": false, "gfci_circuit": true},
 "distance_m": 1.5}
JSON
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.0 --speaker-sensitivity 87 --distance-m 1.5
```

The second command warns that this DAC overdrives this amplifier, and names the pad or trim that solves it.

### Safety envelope

Limiter -12.0 to -0.1 dBFS. EQ cut-only, at most 0 dB. Play cap 240 minutes. No high-pass is mandatory for 2.0, so do not push small
woofers with loud bass.

### First 3 AI agent / MCP prompts after booting

1. *Garage Audio MCP, read-only:* "Call `system_status`, `health_check` and `hardware_inspect`. Tell me in plain words whether the DAC is
   ready and what to fix first. Change nothing."
2. *Garage Audio MCP, **audible**:* "Set the volume to 10 %. Use `speaker_identify` for `main_left`, wait for me to say which speaker
   played, then do `main_right`."
3. *Garage Audio MCP, **audible**:* "Find a quiet acoustic album with `playback_search` and play it. Then show me `play_cap` from
   `playback_status`, and set `playback_sleep_timer_set` to 60 minutes."

Build it with the [stereo recipe](recipes/stereo-2.0.md).

## Tier 2: classic 2-car garage 2.1 with a ported sub

**About $600. For a whole two-car garage.** The sub takes the low bass, and the mains stay clean.

### Parts

| Item class | Qty | Rough price |
|---|---|---|
| N100-class x86_64 mini-PC with wired Ethernet | 1 | $130 |
| USB interface with 4 or more balanced outputs | 1 | $120 |
| Stereo Class-D amplifier | 1 | $80 |
| Bookshelf speaker, 8 ohm | 2 | $50 each |
| Powered ported sub with a line or LFE input | 1 | $140 |
| Speaker cable and line cables | 1 set | $30 |
| **Total** | | **$600** |

A **passive** ported sub works too, but needs its own amplifier channel. Add that to the budget. The interface needs at least three
separate USB playback channels. A headphone socket that repeats outputs 1 and 2 does not count.

### Channel map

| DAC output | Amplifier | Driver |
|---|---|---|
| 1 | Stereo amplifier, left | Left bookshelf |
| 2 | Stereo amplifier, right | Right bookshelf |
| 3 | Plate amplifier in the sub, or a separate channel | Ported sub |
| 4 | Not used | None |

### Offline pre-flight

```sh
garage-audio bom chain - <<'JSON'
{"topology": "2.1",
 "dac": {"channels": 4, "output_type": "balanced", "max_output_vrms": 2.0, "sample_rate_hz": 48000},
 "amps": [
   {"name": "Stereo amplifier", "channels": 2, "rated_watts_8ohm": 60, "rated_watts_4ohm": 100,
    "min_load_ohm": 4, "input_sensitivity_vrms": 1.4, "input_type": "balanced"},
   {"name": "Sub plate amplifier", "channels": 1, "rated_watts_8ohm": 150, "rated_watts_4ohm": 250,
    "min_load_ohm": 4, "input_sensitivity_vrms": 1.0, "input_type": "balanced"}],
 "speakers": [
   {"name": "Left", "role": "main", "nominal_ohm": 8, "rms_watts": 60, "sensitivity_db_1w1m": 87},
   {"name": "Right", "role": "main", "nominal_ohm": 8, "rms_watts": 60, "sensitivity_db_1w1m": 87},
   {"name": "Ported sub", "role": "sub", "nominal_ohm": 4, "rms_watts": 250, "sensitivity_db_1w1m": 89}],
 "cables": {"interconnect_length_m": 3, "speaker_run_m": 8, "speaker_awg": 14},
 "bringup_accessories": {"measurement_mic": false, "gfci_circuit": true},
 "distance_m": 3}
JSON
garage-audio limiter design --driver-preset ported_sub_15 --rms-power 300 --port-tuning-hz 25 --amp-power 300 \
  --amp-gain-db 32 --subsonic-hpf-hz 20
garage-audio room-modes analyze --length 6.1 --width 6.1 --height 2.7
```

The sub in the second command is a 15 inch example, driven from 2 V at 0 dBFS. Enter the driver, tuning and amplifier of yours, and the
real output of your interface with `--dac-vrms`: many balanced ones give more. For a box that you build, use
`garage-audio enclosure design` ([enclosure advisor](enclosure-advisor.md)).

### Safety envelope

Limiter -12.0 to -0.1 dBFS. EQ cut-only, at most 0 dB. Play cap 240 minutes.

**The subsonic high-pass is mandatory: 0.75 to 0.85 x the port tuning, before the sub gets any power.** Below its tuning, nothing holds
the cone.

| Port tuning | Good range | Aim for (0.8 x) |
|---|---|---|
| 25 Hz | 18.75 to 21.25 Hz | 20 Hz |
| 30 Hz | 22.5 to 25.5 Hz | 24 Hz |
| 35 Hz | 26.25 to 29.75 Hz | 28 Hz |

- **The Docker stack puts a 20 Hz high-pass on the sub by default.** That suits a tuning near 25 Hz and is **too low** for 30 Hz or more.
- **You change it in the root-owned tuning policy:** `protection.sub_highpass_hz`, from 10 to 40 Hz
  ([tuning policy](operations/install.md#10b-tuning-policy)). No agent can change that file.
- **It is a second-order filter, 12 dB per octave.** The planners calculate with 24, so the real protection is weaker than their
  excursion figures suggest. Keep the level modest, and prefer a powered sub whose maker states a built-in subsonic filter.

### First 3 AI agent / MCP prompts after booting

1. *Ops MCP, planner:* "My sub is ported and tuned to `<port-tuning>` Hz, with a `<watts>` W driver. Run `limiter_design` and
   `room_modes_analyze` for a room of 6.1 x 6.1 x 2.7 m. Tell me the subsonic high-pass I need and where to try the sub first."
2. *Garage Audio MCP, read-only:* "Call `dsp_status`. Show me the layout, the crossover, the limiter and any sub high-pass it reports. If
   the high-pass is missing or below 0.75 x my port tuning, tell me to keep the sub off."
3. *Garage Audio MCP, **audible**:* "Use `speaker_identify` for `main_left`, `main_right` and `sub_1`, one at a time, at -30 dBFS. Wait
   for my answer after each. Stop if the wrong speaker plays."

Build it with the [2.1 recipe](recipes/sub-2.1.md) and the
[guide to subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md).

## Tier 3: loud and clean bi-amp rig

**About $950. For a detailing bay or a garage gym.** Each driver gets its own amplifier channel, and the DSP is the crossover.

> **This is the one tier where a wiring mistake destroys a driver in a moment.** The maintainers have not tested bi-amp on real hardware.
> If you are new to this, build Tier 2 first.

### Parts

| Item class | Qty | Rough price |
|---|---|---|
| N100-class x86_64 mini-PC with wired Ethernet | 1 | $130 |
| USB interface with 4 or more balanced outputs | 1 | $150 |
| Stereo Class-D amplifier, same model twice | 2 | $90 each |
| 2-way speaker with separate woofer and tweeter terminals | 2 | $160 each |
| Non-polarized series capacitor, one per tweeter | 2 | $15 each |
| Labelled speaker and line cables | 1 set | $60 |
| Measurement microphone | 1 | $80 |
| **Total** | | **$950** |

The internal passive crossover must be out of the way: each terminal pair has to reach one driver directly.

### Channel map

| DAC output | Amplifier | Driver |
|---|---|---|
| 1 | Amplifier A, channel 1, then the series capacitor | **Left tweeter** (`high_left`) |
| 2 | Amplifier A, channel 2, then the series capacitor | **Right tweeter** (`high_right`) |
| 3 | Amplifier B, channel 1 | Left woofer (`low_left`) |
| 4 | Amplifier B, channel 2 | Right woofer (`low_right`) |

**The tweeters come first.** Some planners list the woofers first, so compare by role and never by position.

**The optional sub is not a Docker layout.** The stack has at most four outputs and refuses bi-amp together with a sub. Adding one means
a CamillaDSP configuration of your own, where nothing enforces the limiter, the tweeter high-pass or the play cap:
[six outputs or more](guides/active-biamp-guide.md#six-outputs-or-more-your-own-camilladsp). A sub also costs extra.

### Offline pre-flight

```sh
garage-audio bom chain - <<'JSON'
{"topology": "biamp",
 "dac": {"channels": 4, "output_type": "balanced", "max_output_vrms": 2.0, "sample_rate_hz": 48000},
 "amps": [
   {"name": "Tweeter amplifier", "channels": 2, "rated_watts_8ohm": 60, "rated_watts_4ohm": 100,
    "min_load_ohm": 4, "input_sensitivity_vrms": 1.4, "input_type": "balanced"},
   {"name": "Woofer amplifier", "channels": 2, "rated_watts_8ohm": 60, "rated_watts_4ohm": 100,
    "min_load_ohm": 4, "input_sensitivity_vrms": 1.4, "input_type": "balanced"}],
 "speakers": [
   {"name": "Left tweeter", "role": "tweeter", "nominal_ohm": 8, "rms_watts": 40, "sensitivity_db_1w1m": 106},
   {"name": "Right tweeter", "role": "tweeter", "nominal_ohm": 8, "rms_watts": 40, "sensitivity_db_1w1m": 106},
   {"name": "Left woofer", "role": "woofer", "nominal_ohm": 8, "rms_watts": 100, "sensitivity_db_1w1m": 95},
   {"name": "Right woofer", "role": "woofer", "nominal_ohm": 8, "rms_watts": 100, "sensitivity_db_1w1m": 95}],
 "cables": {"interconnect_length_m": 3, "speaker_run_m": 8, "speaker_awg": 14},
 "bringup_accessories": {"tweeter_protection_cap_uf": 25, "measurement_mic": true, "gfci_circuit": true},
 "distance_m": 3}
JSON
garage-audio limiter design --driver-preset compression_tweeter_1in --rms-power 40 --amp-power 60 --amp-gain-db 26 \
  --tweeter-hpf-hz 1600
python3 examples/active-biamp/verify_biamp_crossover.py --preset pa-horn-12in-three-car-shop
```

Then run the [bi-amp pre-flight](guides/commissioning-runbook.md#bi-amp) with four outputs.

### Safety envelope

Limiter -12.0 to -0.1 dBFS. EQ cut-only, at most 0 dB. Play cap 240 minutes. Tweeter high-pass 800 to 8000 Hz.

- **800 Hz is the software floor, and too low for many tweeters.** Use the lowest crossover that the tweeter's maker allows, and
  [raise the floor](hardware-profiles.md#set-the-tweeter-floor) to match.
- **You need the capacitor and the high-pass.** Neither replaces the other. [Size the capacitor](guides/hardware-wiring-and-safety.md#size-the-capacitor)
  for your tweeter; 25 uF is only the value of this example.
- **One limiter level holds for all outputs.** Use the lowest ceiling that any of your drivers needs.
- **Loud has a cost.** From 85 dBA, long exposure can harm your hearing.

### First 3 AI agent / MCP prompts after booting

1. *Ops MCP, planner:* "My tweeter allows a lowest crossover of `<maker-minimum>` Hz at 24 dB per octave. Run `crossover_plan_generate`
   and `crossover_plan_audit`, then `limiter_design` for each driver. List every violation and warning. Apply nothing."
2. *Garage Audio MCP, read-only, tweeters still disconnected:* "Call `dsp_status`. Confirm that the layout is bi-amp, that both tweeter
   outputs have a high-pass at or above my minimum, and that the limiter is on. If you cannot confirm all three, say so and stop."
3. *Garage Audio MCP, **audible**:* "Follow the bi-amp recipe with me. Use `speaker_identify` for `low_left`, `low_right`, `high_left` and
   `high_right`, one at a time, at -40 dBFS. Wait for my answer each time."

Follow the order in the [bi-amp recipe](recipes/bi-amp.md#identify-each-output) for connecting the tweeters.

## Tier 4: multi-zone shop and patio rig

**About $1,200. For a shop plus a driveway or patio.** You wire two zones, but read the next table first.

### What runs, and what is planning only

| Part | Status |
|---|---|
| Garage stereo on two outputs of the DAC | A Docker layout, `2.0` |
| Patio on two more outputs of the **same** DAC | **Not supported.** The outputs of a layout [always play the same music](recipes/README.md#not-supported), so do not misuse `2.2` or `bi-amp` for a second zone |
| The same music on a **separate player** outdoors | Possible through Music Assistant: an agent can [join players](guides/agent-workflows.md#play-in-two-rooms). The limiter and the play cap of the garage do not cover that player |
| Delays between zones | Planning only: the [zone sync planner](zone-sync.md) applies nothing |
| Outdoor coverage, 70 V lines, spill | Planning only: the [outdoor zone advisor](outdoor-zone-advisor.md) and its [guide](guides/outdoor-patio-and-70v-guide.md) |
| Quiet hours | Rules are stored, but [nothing runs by itself](playback-schedules.md): something has to call `schedule_evaluate` regularly |

[docker-install.md](docker-install.md) describes packaging and installation gates. It adds no second zone.

### Parts

| Item class | Qty | Rough price |
|---|---|---|
| N100-class x86_64 mini-PC with wired Ethernet | 1 | $130 |
| USB interface with 8 balanced outputs | 1 | $230 |
| Stereo amplifier for the garage | 1 | $100 |
| Stereo amplifier for the patio, kept indoors | 1 | $100 |
| Garage speaker, 8 ohm | 2 | $90 each |
| Weather-rated outdoor speaker, 8 ohm, IP54 or better | 2 | $90 each |
| Separate network player for the patio | 1 | $70 |
| Outdoor-rated cable, conduit and line cables | 1 set | $130 |
| Measurement microphone | 1 | $80 |
| **Total** | | **$1,200** |

**Want to save money?** A 2-channel DAC is enough for the supported part. Eight outputs only pay off for a later 2.1 or bi-amp garage, or
for a CamillaDSP of your own.

### Channel map

| Source | Amplifier | Driver | Status |
|---|---|---|---|
| DAC output 1 | Garage amplifier, left | Left garage speaker | Docker layout `2.0` |
| DAC output 2 | Garage amplifier, right | Right garage speaker | Docker layout `2.0` |
| Patio player, left (or DAC output 3) | Patio amplifier, left | Left outdoor speaker | Separate player. Output 3 only with your own CamillaDSP |
| Patio player, right (or DAC output 4) | Patio amplifier, right | Right outdoor speaker | Separate player. Output 4 only with your own CamillaDSP |

### Offline pre-flight

```sh
garage-audio gain-staging matrix --topology multi_zone --multi-zone-count 2 --dac-channels 8 --index-base 1
garage-audio sync plan --preset-demo
PYTHONPATH=. python3 -B examples/outdoor-zone/plan_patio_zone.py --preset covered-eave-patio
PYTHONPATH=. python3 -B examples/neighbor-noise/property_line_budget.py --distance-m 15
```

The first command previews a channel plan for a CamillaDSP of your own. It does not make a second zone on the Docker stack. For the
garage amplifier and speakers, use the `bom chain` check of [Tier 1](#tier-1-budget-20-workbench-stereo).

### Safety envelope

Garage zone: limiter -12.0 to -0.1 dBFS, EQ cut-only at most 0 dB, play cap 240 minutes.

- **The patio player has none of these limits.** Set its amplifier gain low by hand.
- **A 70 V or 100 V line can give a shock, and needs a high-pass** of about 50 to 70 Hz before the transformers. This parts list uses
  8 ohm speakers, which avoids that line.
- **Outdoors, use only GFCI-protected outlets** with a weatherproof cover, and add a safety cable to every overhead speaker.

**Plan for the neighbors.** In the example above, the patio at full power reaches 55 dBA about 123 m away. With the property line at 15 m
and the door open, the second script allows about 78.5 dBA indoors by day. These are estimates. Measure at the line, and let the local
rules win. The [neighbor noise guide](guides/neighbor-noise-and-open-door.md) has the rest.

### First 3 AI agent / MCP prompts after booting

1. *Garage Audio MCP, read-only:* "Call `playback_players_list` and `system_status`. Which players are available, and which one is the
   garage? Change nothing."
2. *Garage Audio MCP:* "Create a quiet-hours rule with `schedule_save`: every day, 22:00 to 07:00, volume at most 30 %. Then run
   `schedule_evaluate` without `apply` and show me what it would do. Remind me what has to call it for the rule to work."
3. *Ops MCP, planner:* "Ask me for the distance and the buffer of each zone. Then run `zone_sync_plan` in `open_doorway` mode, and explain
   which zone waits and for how long. Apply nothing."

## Tier 5: vintage receiver and old laptop

**$0 to $100. For a receiver and speakers you already like.** Keep both. Add a small DAC and an old laptop, and gain cut-only room
correction, a limiter, the play cap and agent control.

### Parts

| Item class | Qty | Rough price |
|---|---|---|
| Old x86_64 laptop with wired Ethernet | 1 | $0, owned |
| Vintage stereo receiver or AVR with a free line input | 1 | $0, owned |
| Existing passive speakers | 2 | $0, owned |
| Class-compliant 2-channel USB DAC, 48 kHz | 1 | $25 |
| Stereo line cable, usually to RCA | 1 | $10 |
| Measurement microphone, optional | 1 | $65 |
| **Total** | | **$35, or $100 with the microphone** |

### Channel map

| DAC output | Amplifier | Driver |
|---|---|---|
| 1 | Receiver, left **line** input (AUX, CD or TAPE) | Left speaker |
| 2 | Receiver, right **line** input | Right speaker |

### Limits of an old receiver

- **Use a line input, never PHONO.** A phono input is far too sensitive and changes the tone.
- **Its controls sit after the DSP.** Bass, treble and "loudness" can boost what the limiter has already passed. Set them flat and off, or
  use a "direct" mode.
- **The volume knob decides the real power.** The software cannot see or limit it. Mark a safe position. If you move it, old measurements
  no longer match the level.
- **On an AVR, choose plain stereo.** Surround modes and its own room correction would work against yours.
- **Age matters.** Hum, crackle, a hot case or a burnt smell means: switch off, unplug and have it serviced. Capacitors inside can hold a
  charge.
- **Check the speaker load.** On many receivers, "A+B" connects both pairs in parallel:
  [amplifier matching](guides/amp-matching-and-speaker-load.md).

### Limits of the project

- **It does not replace an AVR.** There is no HDMI, eARC or surround decoding: [why not an AVR](guides/why-not-an-avr.md).
- **The laptop needs Linux with systemd, Docker and wired Ethernet** that accepts a second MAC address. Wi-Fi alone is not enough. Turn off
  sleep on lid close.
- **The stack plays through a USB DAC**, not the laptop's headphone socket. See [hardware compatibility](hardware-compatibility.md).
- **Room correction is not proven on real hardware yet.** Measure before and after, and keep it only if it helps.

### Offline pre-flight

```sh
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 0.2 --amp-gain-db 40 \
  --speaker-sensitivity 88 --distance-m 3
garage-audio limiter design --driver-preset bookshelf_6in --rms-power 60 --amp-power 50 --amp-gain-db 40
garage-audio room-modes analyze --length 6.1 --width 6.1 --height 2.7
```

Old line inputs are often very sensitive. This example uses 0.2 V for full power, and the first command says that a 2 V DAC overdrives it by
20 dB. The limiter stops at -12 dBFS, so it cannot fix that alone, and the second command warns about exactly this. Use an analog pad or the receiver's volume knob. The 40 dB gain is an
example too, with the knob fully up.

### Safety envelope

Limiter -12.0 to -0.1 dBFS. EQ cut-only, at most 0 dB. Play cap 240 minutes. No high-pass is mandatory for 2.0. All of it acts **before** the
receiver, so the volume knob stays your last line of defence.

### First 3 AI agent / MCP prompts after booting

1. *Garage Audio MCP, read-only:* "Call `hardware_inspect`, `alsa_status` and `pipewire_status`. Is my USB DAC the output, and not the
   laptop's own sound chip? If something is wrong, run `diagnostics_analyze` and explain the first thing to fix."
2. *Garage Audio MCP, **audible**:* "The receiver is set flat, with its volume low. Check `calibration_status`, tell me where to put the
   microphone, and ask me before you call `measurement_start`."
3. *Garage Audio MCP:* "From that measurement, run `room_correction_propose` and explain each cut in one sentence. Do not call
   `room_correction_apply` until I say yes. Afterwards, tell me how `dsp_revert` undoes it."

## Going from plan to sound

1. Replace every example number with a value from **your** data sheets, and run the pre-flight again.
2. Wire with everything off: [hardware wiring and safety](guides/hardware-wiring-and-safety.md).
3. Install: [quickstart](guides/quickstart.md), then the [commissioning runbook](guides/commissioning-runbook.md).
4. Measure, cut, and measure again: [measure, improve, verify](guides/measure-improve-verify.md).

## Share your build

**Nobody has reported a complete build on a second system yet. Yours could be the first.** A failed attempt helps too.

- **Send your rig as a pull request.** Read [CONTRIBUTING.md](../CONTRIBUTING.md), then
  [add a blueprint](guides/garage-build-blueprints.md#contribute-your-own-garage-build-blueprint).
- **No pull request?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues/new/choose) with the **Garage build blueprint** or
  the **Install or hardware report** form.
- **Tell us:** the tier, the room size, the classes of parts, the DAC model, the layout, what you paid, and how far you got.
- **Add measurements** as a few numbers, before and after. Say what is measured, what comes from a data sheet and what is a guess.
- **Leave out** serial numbers, IP and MAC addresses, host names, user names, tokens, and calibration files.

Did the pre-flight save you from a bad purchase? [Star the repository](https://github.com/blankenshipz/garage-audio), and send this page to a
friend with an empty garage.
