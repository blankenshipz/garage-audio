# Hardware buying guide

What to look for in each part of a garage audio system, what to avoid, and which check of this project tells you whether it fits **before**
you pay for it. The parts are classes of devices, not products.

| You want to | Go to |
|---|---|
| Know how much to buy | [Three tiers](#three-tiers) |
| Choose a part | [Host](#host-computer), [DAC](#usb-dac-or-audio-interface), [microphone](#measurement-microphone), [amplifier](#amplifiers), [speakers and subs](#speakers-and-subwoofers), [cables, mounts and power](#cables-mounts-and-power) |
| Check a whole parts list | [Check the list before you order](#check-the-list-before-you-order) |
| Find the check for a part | [All checks in one table](#all-checks-in-one-table) |

Not sure that you want this system at all? [Compare it with the alternatives](comparing-garage-audio.md) first.

## Safety first

- **Work on mains wiring is for a licensed electrician**: a new circuit, an outlet, a breaker, a GFCI. Never fit a larger breaker.
- **Never lift the safety earth.** No "cheater" plug, no cut or taped pin, not even for a test. No hum is worth a life.
- **Never bypass a GFCI or RCD.** If it trips, find out why.
- **Wear hearing protection near loud tools**, and do not turn the music up to drown them out. Long exposure from 85 dBA on can harm
  your hearing.
- **An active tweeter needs a high-pass of at least 800 Hz in the DSP, and a series capacitor.** Many tweeters need a much higher corner.
- **A check that passes is not an approval.** It says that your numbers fit together, not that they are right.

Before the first power-up: the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist).

## What is verified

Only stereo playback, on one reference system with one model of DAC, has been reported to work ([status](../../README.md#status)). Subs, bi-amp, the
limiter and measuring are tested in software only. The advice on this page is general practice, and the numbers come from the planners. It
is not a report on tested products.

## How to run the checks

You need a checkout, Python 3.13 or newer and a shell such as bash, but no audio hardware. Run this once in the root of the checkout. All later
blocks need it:

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }
```

There are three ways to a check, and not every check has all of them:

| Way | What you need |
|---|---|
| **Command** `garage-audio ...` | The checkout |
| **Ops MCP tool** | An agent connected to the [ops MCP server](mcp.md#ops-mcp). All tools named here are read-only |
| **Dashboard panel** such as `#bom` | The [dashboard](../dashboard.md#page-layout), page **Measure** · Measurements. The panels are hidden in native mode |

The checks buy, play and apply nothing. They look up no prices or data sheets: **you** enter the values.

## Three tiers

| | Starter: 2.0 | Mid: 2.1 | Full: bi-amp, two subs or zones |
|---|---|---|---|
| **For** | Music while you work | Real bass, less strain on small speakers | Loud or large rooms, and people who have built before |
| **Host** | Used mini-PC or NUC, x86_64 | The same, fanless | The same |
| **DAC** | 2 channels | 4 channels, 3 used | 8 channels, balanced |
| **Amplifier** | Class D stereo with a volume knob | The same; the sub has its own | One channel per driver, all of the same model |
| **Speakers** | Two passive bookshelf speakers | The same, and one powered sealed 12 inch sub | Two 2-way speakers without passive crossover, two equal subs |
| **Microphone** | Later | USB, with 0° and 90° files | The same; an XLR microphone with a loopback if you need exact timing |
| **Can the Docker stack play it?** | Yes. The only tier heard on real hardware | Yes, not verified on real hardware | **Only in part**, see below |

> **The Docker stack has at most four outputs.** It has layouts for bi-amp without a sub, and for stereo with two subs. For bi-amp
> **and** subs, or for two zones on one DAC, you need a CamillaDSP configuration of your own. Nothing then enforces the tweeter
> high-pass and the limiter for you. See [what is not supported](../recipes/README.md#not-supported).

For an idea of the cost: the [budget 2-car garage](garage-build-blueprints.md#budget-2-car-garage-21-shop) blueprint is a mid tier system for
879 USD, with plausible but made-up prices. The starter tier costs less, because it has no sub. The full tier can cost several times as much.

**Where to spend and where to save:**

- Speakers come first. A pair that is 6 dB more sensitive does as much as four times the amplifier power.
- Buy a 4-channel DAC at once if you may want a sub later.
- Leave money for cable, capacitors and a microphone. They are what most lists forget.
- Host and amplifier are good parts to buy used. For subs and tweeters, look at the cone, the surround and the voice coil first.

## Host computer

**Buy:** a small x86_64 computer with a wired network port, such as a fanless mini-PC or a spare NUC. The full stack is an audio player, not a
workstation, so an older model is a reasonable start. This project has no benchmark for a minimum.

| Look for | Why |
|---|---|
| **x86_64** | The Docker stack [does not run on arm64](../operations/porting.md#amd64-only) |
| **No fan, metal case** | A fan pulls sawdust and metal dust inside. A fanless case needs free air around it instead |
| **SSD, no spinning disk** | A disk dislikes vibration and cold |
| **Wired network** | The stack needs a LAN port that accepts a second MAC address and gets [a second DHCP lease](../hardware-compatibility.md#what-else-you-need) |
| **Operating temperature on the data sheet** | Many consumer devices are specified for 0 to 35 or 40 °C. An unheated garage can go beyond both ends |
| **A USB port for the DAC alone** | Avoid a hub |

**A Raspberry Pi** cannot run the full stack. It can run the planners if it has Python 3.13, or be a separate player that Music Assistant
groups with the garage. Give it a proper power supply and an SSD instead of an SD card.

**A NUC or laptop with a fan** is fine if you can put it in a clean place, for example behind the wall, or in a vented box with a filter that
you clean.

**Moisture matters more than cold.** Cold equipment in warm, humid air collects water. If frost or dew can form, leave it off.

| Check | Command | Ops MCP tool | Dashboard |
|---|---|---|---|
| Is the climate safe for the equipment? | `garage-audio environment evaluate` | `environment_endurance_assess` | None |
| Winter against summer | `garage-audio environment seasons` | `environment_drift_analyze` | None |
| Is this Linux host ready? | `garage-audio doctor --phase preinstall` | None | None |

A shop at 36 °C with sawdust, and a device with a fan and no sealing:

```sh
echo '{"ambient_temp_c": 36, "relative_humidity_pct": 60, "amp_max_ambient_c": 40, "dust_class": "woodshop",
  "equipment_ip_rating": "IP20", "has_fan_or_filter": true, "ventilation_clearance_cm": 15}' \
  | garage-audio environment evaluate -
```

The result is a warning: 4 dB less output, and an inspection every 14 days. Metal dust on such a device fails, because it conducts.

## USB DAC or audio interface

**Buy enough outputs on one device.** The system opens exactly one DAC, and two DACs do not share a clock.

| Outputs | Good for | On the Docker stack |
|---|---|---|
| **2** | 2.0. No way to add a sub with its own crossover later | Layout `2.0` |
| **4** | 2.1 (3 used), stereo with two subs, or active 2-way | Layouts `2.1`, `2.2` and `bi-amp` |
| **8** | Bi-amp with one or two subs, or more than one zone | It can use up to four of them. The rest needs a CamillaDSP configuration of your own |

| Look for | Why |
|---|---|
| **Class-compliant USB** | It should work on Linux without a driver of the maker |
| **Real, separate playback channels** | A headphone socket that repeats outputs 1 and 2 does not count |
| **48000 Hz with all channels** | Measuring needs 48000 Hz. Some interfaces have fewer channels at higher rates |
| **Balanced outputs, TRS or XLR** | They reject hum on long runs and near motors, but only if the amplifier has balanced inputs too |
| **A serial number** | It identifies your DAC safely. Without one, you tie it to a [fixed USB port](../hardware-profiles.md#serial-number-or-usb-port) |
| **An output level on the data sheet** | You need it to match the amplifier |

**Balanced or unbalanced?** Unbalanced RCA is fine for about 2 m between devices on the same power strip. For anything longer, or next to a
compressor or welder, take balanced. **Better still:** put the DAC next to the amplifiers, and make the speaker cable the long one.

**Level.** A studio interface can be far too hot for a consumer amplifier. Plan for inline pads: they lower the hiss too, and a digital trim
does not.

| Check | Command | Ops MCP tool | Dashboard |
|---|---|---|---|
| Does it overdrive the amplifier? | `garage-audio gain-staging analyze` | `gain_staging_analyze` | `#sync-gain` |
| Are there enough channels, and which plays what? | `garage-audio gain-staging matrix` | `dac_channel_matrix` | `#sync-gain` |
| Do channels, level and connectors fit the rest? | `garage-audio bom chain` | `bom_check_compatibility` | `#bom` |
| Treble loss and hum risk of the line cable | None | `cabling_interconnect_run` | None |

```sh
garage-audio gain-staging analyze --dac-preset studio_interface_16dbu --amp-sensitivity 1.4
garage-audio gain-staging matrix --topology 2.1 --dac-channels 4
garage-audio gain-staging matrix --topology biamp_2way_sub --dac-channels 8
```

The first one finds 10.86 dB too much. **The matrix contains no high-pass and no limiter.**

Read next: [what to look for when buying](../hardware-compatibility.md#what-to-look-for-when-buying). When the DAC arrives,
[inspect it](../hardware-profiles.md#1-inspect-it) while you can still return it.

## Measurement microphone

**Buy:** an omnidirectional USB measurement microphone with calibration files **for its own serial number**, one for 0° and one for 90°. Add a stand
and a USB extension cable.

| File | Point the microphone | Typical use |
|---|---|---|
| **0°** | At the speaker | One speaker at a time |
| **90°** | Straight up at the ceiling | Several speakers, the whole room. The default here |

The two differ in the treble. A sweep with the wrong file gives a wrong treble curve, and an EQ built on it is wrong as well.

**Why not a phone?** Its microphone is made for speech. Many roll off the bass, often from somewhere below 200 Hz, and by an amount you do not
know. That is exactly where the room modes of a garage are. The phone may also apply automatic gain and noise suppression, and it has
no calibration file of its own. Measuring with a phone is [not implemented](../ops-mcp-measurement.md#phone-microphone-design-only) here.

**An XLR microphone** on an input of the interface also works, and allows a loopback for exact timing. It needs phantom power. A USB
microphone runs on its own clock, so use it for levels and EQ, not for fine delays.

**You do not need one to start.** But do not build an EQ without one.

| Check | Command | Ops MCP tool | Dashboard |
|---|---|---|---|
| Is the calibration file complete, and for the right angle? | `garage-audio mic-check calibration` | `mic_calibration_audit` | `#mic-check` |
| Is a sweep clean? | `garage-audio mic-check sweep` | `sweep_quality_audit` | `#mic-check` |
| Do repeated sweeps agree? | `garage-audio mic-check session` | `measurement_session_audit` | `#mic-check` |

With the file of your microphone, saved under any name:

```text
garage-audio mic-check calibration --file mic-90deg.txt --expected-orientation 90deg
```

A clean sweep looks like this. One above -12 dBFS always fails:

```sh
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

More: [measurement QA](../measurement-qa.md).

## Amplifiers

| | Class D | Class AB |
|---|---|---|
| **Efficiency** | High, also at normal listening level | Low at normal listening level |
| **Heat in summer** | Little. Often works without a fan | A lot. Needs free air, or a fan with a filter |
| **Dust** | Easier to protect, because it needs less air | Open heatsinks and fans collect sawdust |
| **Choose it if** | It stands in a cabinet, or the garage gets hot | You already own it, and can give it air |

**For a garage, start with class D.** The difference is not small. Here is a 400 W amplifier at the average level of music, in a closed cabinet of
60 x 50 x 45 cm on a 38 °C day:

```sh
echo '{"devices": [{"kind": "amp_class_d", "rated_output_w": 400}], "ambient_c": 38,
  "cabinet_width_mm": 600, "cabinet_height_mm": 500, "cabinet_depth_mm": 450}' \
  | garage-audio rack-thermal heat-load -
echo '{"devices": [{"kind": "amp_class_ab", "rated_output_w": 400, "efficiency": 0.27}], "ambient_c": 38,
  "cabinet_width_mm": 600, "cabinet_height_mm": 500, "cabinet_depth_mm": 450}' \
  | garage-audio rack-thermal heat-load - || echo "needs ventilation"
```

The class D amplifier gives off about 17 W and passes. The class AB one gives off about 150 W, the cabinet loses only 56 W, and the check fails.
It needs vents or a fan: `garage-audio rack-thermal ventilation` works out how much air. The 0.27 is the
[realistic efficiency](../rack-thermal-advisor.md#kinds-and-defaults) of class AB at that level; the default is optimistic.

| Look for | Why |
|---|---|
| **A stated minimum load, 4 ohm or lower** | A load below it always fails the check. An "8 ohm" speaker can dip to 6.4 ohm or less, and a "4 ohm" one to 3.2 |
| **Continuous power at 8 and 4 ohm** | "Peak" and "max" watts say nothing. The distortion at that power should be stated too |
| **Protection against short circuit, overheating and direct current** | It saves the amplifier. Direct current protection also saves the speaker |
| **No loud thump at power-on** | It does not pass through the DSP, so no limiter stops it. Critical for tweeters |
| **Input sensitivity and gain in dB** | Without the gain, a limiter can only be guessed |
| **Balanced inputs** | For long lines, together with a balanced DAC |
| **A volume knob or mute you can reach** | The fastest way to stop the sound |

**How much power?** Less than most people think. It depends on the sensitivity of the speaker and the distance.

| Check | Command | Ops MCP tool | Dashboard |
|---|---|---|---|
| Load, power and level of one channel | None | `amp_match_evaluate` | `#amp-match` |
| Is it loud enough at the seat? | `garage-audio loudness budget` | `spl_headroom_budget` | `#loudness-schedules` |
| Heat in a cabinet | `garage-audio rack-thermal heat-load` and `ventilation` | None | None |
| Limiter ceiling for the driver | `garage-audio limiter design` | `limiter_design` | `#limiter` |

```sh
garage-audio loudness budget --sensitivity 88 --amp-watts 60 --thermal-watts 60 --distance-m 3 --target-spl 80
```

More: [amplifier matching](../amp-matching.md) and the [rack thermal advisor](../rack-thermal-advisor.md).

## Speakers and subwoofers

### Passive or active

| | Passive bookshelf | Passive PA top | Active monitor |
|---|---|---|---|
| **Sensitivity** | About 84 to 89 dB | About 94 to 100 dB | Does not matter, the amplifier is inside |
| **Good for** | A workbench, 1 to 3 m | A large or loud shop | Nearfield on a bench |
| **Watch out for** | Small woofers near their limit without a sub | Loud with very little power, more audible hiss | Electronics inside the box, in the dust and cold. Mains and a line cable to each one |
| **What you connect** | Speaker cable | Speaker cable | A line output, never a speaker output |

Look for rubber or cloth surrounds; foam ages faster in heat and damp. An active monitor often has its own crossover and protection,
so do not try to bi-amp it. The checks see only the line level.

### Sealed or ported sub

| | Sealed | Ported |
|---|---|---|
| **Size** | Smaller | Larger |
| **Deep bass** | Falls off gently | Louder down to its tuning, then falls off quickly |
| **Below the tuning** | The air in the box still holds the cone | **Nothing holds the cone.** It needs a subsonic high-pass |
| **In a concrete garage** | Easy to place, forgiving. A good first sub | More output for a large room or an open door. More things to get right |

Concrete walls keep the bass in, so the room lifts it, unevenly. A gentle roll-off often fits that better. An open garage door lets it out again.
**The Docker stack does not know that a sub has a port.** For a ported one, write down the tuning in Hz, and set the high-pass yourself. The
[limiter advisor](../limiter-advisor.md) says where.

Two equal subs even out the bass between several places better than one large sub. For a powered sub, check that it has a line or LFE
input, a level control, and an auto-standby that you can turn off.

### Bi-amp: budget for tweeter protection

In an active 2-way system, the tweeter is connected directly to an amplifier. Put one capacitor per tweeter on the shopping list:

- **Type:** polypropylene film is best. **Never a polarized electrolytic.**
- **Voltage:** at least twice the peak voltage of the amplifier.
- **Size:** `C = 1000000 / (2 x pi x R x f)`, in microfarads, with *R* in ohms and *f* the corner in Hz.

For a crossover at 2500 Hz, the [passive crossover advisor](../passive-crossover-advisor.md) gives these standard values:

| Corner of the capacitor | 4 ohm | 8 ohm | What it means |
|---|---|---|---|
| Half the crossover, 1250 Hz (its default) | 33 uF | 16 uF | More protection. Changes the crossover by about 1 dB, so measure with it |
| A quarter, 625 Hz, two octaves below | 62 uF | 33 uF | Hardly audible, less protection. The [wiring guide](hardware-wiring-and-safety.md#size-the-capacitor) uses this |

**The capacitor does not replace the high-pass in the DSP.** Use both. The impedance of a real tweeter varies, so ask its maker if in doubt.

### Check them

| Check | Command | Ops MCP tool | Dashboard |
|---|---|---|---|
| Design a cabinet, or compare several | `garage-audio enclosure design`, `compare` | `enclosure_design`, `enclosure_compare` | `#enclosure` |
| Limiter, subsonic and tweeter high-pass | `garage-audio limiter design` | `limiter_design` | `#limiter` |
| Crossover plan for the drivers | None | `crossover_plan_generate`, `crossover_plan_audit` | `#room-crossover` |
| Size of the tweeter capacitor | `garage-audio bom chain`, for the corner you state | `bom_check_compatibility` | `#bom` |
| Type and voltage of the capacitor | None, [from Python](../passive-crossover-advisor.md#examples) | None | None |
| Would a second sub help? | `garage-audio multisub optimize` | `multisub_optimize` | `#decay-multisub` |
| Room modes, before you decide on a sub | `garage-audio room-modes analyze` | `room_modes_analyze` | `#room-crossover` |
| High-pass and limiter in the finished configuration | `garage-audio lint-dsp check` | `dsp_lint_check` | None |

```sh
echo '{"goal": "compact", "candidates": [{"name": "sealed 12", "preset": "sealed_sub_12in"},
  {"name": "ported 15", "preset": "ported_sub_15in"}]}' | garage-audio enclosure compare -
garage-audio limiter design --driver-preset ported_sub_15 --port-tuning-hz 32 --amp-power 500 --amp-gain-db 32
garage-audio room-modes analyze --length 6 --width 6 --height 2.7 --subs 2
```

## Cables, mounts and power

### Speaker cable

**Buy 12 to 14 AWG oxygen-free copper (OFC), and avoid CCA.** What matters is that it is copper; "oxygen-free" is mostly a sign that it
is not aluminum. Copper-clad aluminum (CCA) has 58 % more resistance and breaks more easily at the terminals. The advisor
warns about it at any length.

Common copper gauges that pass the [cabling advisor](../cabling-advisor.md), rounded up to a common size where needed, for the nominal impedance and the length **one way**:

| Length | 8 ohm | 4 ohm |
|---|---|---|
| 5 m | 18 AWG | 16 AWG |
| 10 m | 16 AWG | 14 AWG |
| 15 m | 16 AWG | 12 AWG |
| 20 m | 14 AWG | 10 AWG |

Speakers dip below their nominal impedance, and a run over the garage door is longer than it looks, so 14 AWG is a sensible minimum to buy, and 12 AWG
for long runs or 4 ohm. **In a wall or ceiling, use a rated jacket** such as CL2 or CL3. The advisor only warns about an unrated one, but
treat that as a no.

### Line cables

- Balanced XLR or TRS for long runs. Both ends must be balanced.
- Short, shielded RCA for the rest.
- Keep 30 cm away from mains cables and motors, and cross them at a right angle.

### Hum: what to buy and what never to buy

| Buy | Never |
|---|---|
| Balanced cables | A "cheater" plug, or an adapter that drops the earth pin |
| An **audio** isolation transformer, in the **line** cable | Anything that opens the earth of a mains plug |
| A galvanic USB isolator between host and DAC. Check that it supports the USB speed of your DAC | |
| One grounded power strip for all audio devices, within its rating | A chain of power strips |

An audio isolation transformer sits in the signal cable. A mains isolation transformer is something else, and a decision for an electrician.

### Mains power

- An outlet with GFCI or RCD protection, installed by an electrician. Many local codes require it in a garage.
- A circuit without the compressor, the saw or a heater. **List everything on the breaker**, also what is on the other side of the wall.
- A trip of a shared GFCI also switches off the refrigerator. Give it a circuit of its own if you can.

```sh
echo '{"circuit": "us_15a_120v", "gfci": true, "loads": [{"preset": "class_d_stereo_amp"}, {"preset": "powered_sub_12in"},
  {"preset": "usb_dac_interface"}, {"preset": "mini_pc_streamer"}]}' | garage-audio power budget -
```

This small system draws 2.1 A and passes. Add `{"preset": "air_compressor"}` or `{"preset": "space_heater_1500w"}` to see the difference.

### Decoupling pads and mounts

Pads of Sorbothane or neoprene under a sub reduce what goes **through the floor**. They do nothing against sound in the air, which is what
usually rattles the garage door. On a thick concrete slab, expect little.

- **Buy by weight.** A pad works only if the sub presses it far enough, and not too far. One that is too stiff does nothing. If its resonance
  is within the bass, it makes things worse.
- Ask for the load per pad, and the deflection at that load.
- A tall cabinet on soft pads can tip. Use a wide base and a strap.
- For speakers on a wall or ceiling, use brackets rated for the weight, fixed to the structure, with a safety cable overhead.

### Check cables, mounts and power

| Check | Command | Ops MCP tool | Dashboard |
|---|---|---|---|
| Gauge, loss and jacket of a speaker run | None | `cabling_speaker_run` | None |
| Cable loss alone | None | `amp_match_cable_loss` | `#amp-match` |
| Treble loss and hum risk of a line cable | None | `cabling_interconnect_run` | None |
| Load on the circuit, and switching order | `garage-audio power budget` | `power_circuit_budget` | `#power` |
| Cause of a hum, and is a fix safe? | `garage-audio power ground-loop` | `ground_loop_diagnose` | `#power` |
| Do the pads isolate, or make it worse? | None, [from Python](../vibration-advisor.md#examples) | None | None |
| Tool noise and hearing | `garage-audio noise-floor floor` and `exposure` | `noise_floor_assess`, `noise_exposure_plan` | None |
| Where do the speakers go? | `garage-audio coverage evaluate` | `coverage_evaluate`, `placement_evaluate` | `#placement` |

A speaker run without an agent, in Python:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio.cabling_advisor import evaluate_speaker_run

report = evaluate_speaker_run({'awg': 14, 'length_m': 12, 'nominal_impedance_ohm': 8, 'min_impedance_ohm': 6,
                               'routing': 'overhead_garage', 'jacket_rating': 'cl2'})
print(report['status'], report['loss_db_min'], 'dB, copper from', report['recommended_copper_awg'], 'AWG')
EOF
```

## Check the list before you order

Two checks look at the whole system. `bom chain` says whether the parts fit together, and `bom budget` what is missing and what could wait. For
an agent they are `bom_check_compatibility` and `bom_budget_plan`, and on the dashboard `#bom`. The easiest start is a file of the
[blueprints](garage-build-blueprints.md):

```sh
payload() {
  python3 -c 'import json, sys
checks = json.load(open(sys.argv[1]))["checks"]
print(json.dumps(next(c["payload"] for c in checks if c["name"] == sys.argv[2]), indent=2))' \
    "examples/garage-builds/$1.json" "$2"
}
payload budget-2car-21-shop signal_chain | garage-audio bom chain -
payload budget-2car-21-shop parts_budget | garage-audio bom budget -
```

To use your own parts, save a payload outside of the checkout, change the numbers, and give the file instead of `-`. The budget check compares
each category with a [usual share](../bom-advisor.md#budget) of the cost:

| Category | Usual share |
|---|---|
| Host and DAC | 5 to 30 % |
| Amplifiers | 10 to 40 % |
| Speakers and subs | 25 to 60 % |
| Cables and wiring | 3 to 15 % |
| Microphone and calibration | 3 to 20 % |
| Acoustic treatment | 0 to 25 % |

The shares are only a hint. **`compatible` does not mean safe to switch on**: read the warnings.

Before you press "order":

- [ ] Every value comes from a data sheet or a nameplate, not from an advertisement.
- [ ] The DAC has enough separate outputs, on one device, and the shop takes returns.
- [ ] No load is below the minimum of its amplifier.
- [ ] Bi-amp: one non-polarized capacitor per tweeter is on the list, and you know the lowest crossover its maker allows.
- [ ] Ported sub: you know its tuning.
- [ ] Cable, connectors, pads and brackets are on the list.
- [ ] The amplifier and the host may be used at the coldest and the hottest temperature of your garage.
- [ ] You know what else is on the breaker. Work on the mains is planned with an electrician.

## All checks in one table

| Part | Command | Ops MCP tool | Dashboard | Guide |
|---|---|---|---|---|
| **Whole list** | `bom chain`, `bom budget`, `bom audit` | `bom_check_compatibility`, `bom_budget_plan`, `bom_audit` | `#bom` | [BOM](../bom-advisor.md) |
| **Host** | `environment evaluate`, `environment seasons`, `doctor` | `environment_endurance_assess`, `environment_drift_analyze` | None | [Environment](../environment-advisor.md) |
| **DAC** | `gain-staging analyze`, `gain-staging matrix` | `gain_staging_analyze`, `dac_channel_matrix` | `#sync-gain` | [Gain staging](../gain-staging.md) |
| **Microphone** | `mic-check calibration`, `sweep`, `session` | `mic_calibration_audit`, `sweep_quality_audit`, `measurement_session_audit` | `#mic-check` | [Measurement QA](../measurement-qa.md) |
| **Amplifier, load** | None | `amp_match_evaluate` | `#amp-match` | [Amplifier matching](../amp-matching.md) |
| **Amplifier, heat** | `rack-thermal heat-load`, `rack-thermal ventilation` | None | None | [Rack thermal](../rack-thermal-advisor.md) |
| **Speakers, protection** | `limiter design`, `lint-dsp check` | `limiter_design`, `dsp_lint_check` | `#limiter` | [Limiter](../limiter-advisor.md), [linter](../dsp-linter.md) |
| **Cabinet** | `enclosure design`, `enclosure compare` | `enclosure_design`, `enclosure_compare` | `#enclosure` | [Enclosure](../enclosure-advisor.md) |
| **Several subs** | `multisub optimize` | `multisub_optimize` | `#decay-multisub` | [Multi-sub](../multisub-optimizer.md) |
| **Tweeter capacitor** | `bom chain` | `bom_check_compatibility` | `#bom` | [Passive crossover](../passive-crossover-advisor.md), Python |
| **Cables** | None | `cabling_speaker_run`, `cabling_interconnect_run`, `cabling_audit` | `#amp-match`, speaker cable only | [Cabling](../cabling-advisor.md) |
| **Mains and hum** | `power budget`, `power ground-loop` | `power_circuit_budget`, `ground_loop_diagnose` | `#power` | [Power and grounding](../power-grounding-advisor.md) |
| **Decoupling pads** | None | None | None | [Vibration](../vibration-advisor.md), Python |

Commands start with `garage-audio`. Some advisor pages still say that there is no command for rack heat or climate; the commands in this table
exist.

## Where next

- [Garage build blueprints](garage-build-blueprints.md): five example garages with numbers to change
- [Hardware blueprints](hardware-setups.md): four systems with parts lists and signal flow
- [Hardware compatibility](../hardware-compatibility.md): what is known about each DAC
- [Hardware wiring and safety](hardware-wiring-and-safety.md): when the parts have arrived
- [Recipes](../recipes/README.md): one page per speaker layout
- [Agent prompts for buying](agent-prompt-library.md#buy-the-right-hardware): let an agent run these checks
- [Safety invariants](safety-invariants.md): every limit in one table
- [Compare Garage Audio with the alternatives](comparing-garage-audio.md)
