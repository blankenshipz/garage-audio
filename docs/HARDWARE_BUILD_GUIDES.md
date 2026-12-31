# Hardware build guides: four garage systems and a BOM checker

Four shopping lists from about $350 to $1,800, with a channel map for each, and a command that checks your own parts list before you pay for it.

| You want to | Go to |
|---|---|
| Copy a parts list | [Tier 1](#build-tier-1--starter-20-stereo-garage-350), [Tier 2](#build-tier-2--workshop-21-powerhouse-800), [Tier 3](#build-tier-3--enthusiast-active-2-way-bi-amp--dual-sub-1800), [Tier 4](#build-tier-4--indooroutdoor-driveway--patio-dual-zone-1200) |
| Know what to look for on a data sheet | [Hardware compatibility checklist](#hardware-compatibility-checklist) |
| Check a parts list | [Walkthrough of the checker](#live-runnable-walkthrough) |
| Understand a failure | [Issue codes](#issue-codes) |
| Describe your own build | [Build file format](#build-file-format) |

For more depth on single parts, read the [buyer's guide](HARDWARE_BUYERS_GUIDE.md). For other complete systems, see
[hardware compatibility and DIY builds](HARDWARE_COMPATIBILITY_AND_BUILDS.md).

> **These builds are designs on paper.** Only stereo playback through one interface has been used on real hardware
> ([status](../README.md#status)). Prices are approximate US estimates without tax and shipping, not quotes. The checker compares the numbers you
> type with fixed limits. It cannot see your wiring, and a pass is no guarantee.

## Before you choose a computer

- **The full Docker stack needs an x86_64 computer.** A Raspberry Pi is arm64 and [cannot run it](HARDWARE_BUYERS_GUIDE.md#what-a-raspberry-pi-can-do).
  A Pi can suit Tier 1 if you install and manage CamillaDSP yourself.
- **The Docker layouts are 2.0, 2.1, 2.2 and bi-amp, with at most four outputs.** Tier 3 has six outputs and Tier 4 has two zones, so both need a CamillaDSP
  configuration that you manage yourself. The checker prints a starting point.
- **In a CamillaDSP of your own, nothing enforces the limits for you.** Lint again after every edit, and stop playback yourself: the 4-hour play cap belongs
  to the Docker stack.

## Build Tier 1 — Starter 2.0 Stereo Garage (~$350)

Two speakers, one amplifier and one small DAC. Sample build: `tier1_starter_2_0_stereo`.

| Part | What to look for | Approx. USD |
|---|---|---|
| Linux mini-PC or Raspberry Pi | Used x86_64 mini-PC for the full stack; a Pi only for your own CamillaDSP | 120 |
| 2-channel USB DAC | USB Audio Class 2 (UAC2), 48 kHz, line outputs | 40 |
| Compact class D stereo amplifier | About 50 W per channel, volume knob within reach | 70 |
| Passive garage bookshelf speakers, pair | 8 ohm nominal | 100 |
| Speaker wire and interconnects | Copper, thick enough for the run | 20 |
| **Total** | | **350** |

| DAC output (from 0) | Signal | Goes to |
|---|---|---|
| 0 | Main left | Amplifier input left, then left speaker |
| 1 | Main right | Amplifier input right, then right speaker |

## Build Tier 2 — Workshop 2.1 Powerhouse (~$800)

Adds a 12-inch subwoofer on its own output, and a microphone to measure the room. Sample build: `tier2_workshop_2_1`.

| Part | What to look for | Approx. USD |
|---|---|---|
| Linux mini-PC | x86_64, wired Ethernet | 160 |
| 4-channel USB audio interface | Four separate line outputs, UAC2, 48 kHz | 150 |
| Class D stereo amplifier | About 100 W per channel | 90 |
| Passive workshop speakers, pair | 8 ohm nominal | 100 |
| Powered 12-inch subwoofer | Sealed or ported. For a ported one, get the port tuning in Hz | 180 |
| Calibrated USB measurement microphone | UMIK-1 class, with its own calibration file | 90 |
| Cables | Balanced where both ends allow it | 30 |
| **Total** | | **800** |

| DAC output (from 0) | Signal | Goes to |
|---|---|---|
| 0 | Main left, high-pass 80 Hz | Amplifier input left |
| 1 | Main right, high-pass 80 Hz | Amplifier input right |
| 2 | Sub, mono, low-pass 80 Hz | Line input of the powered sub |
| 3 | Unused, silent | - |

- **Ported sub:** the sample has a port tuned to 32 Hz, so its subsonic high-pass must be at least 24 Hz. It uses 26 Hz.
- **Sealed sub:** set `"enclosure": "sealed"`. The subsonic high-pass is then optional.
- **Use one crossover only.** Set the low-pass knob on the sub to its highest value, or bypass it.

## Build Tier 3 — Enthusiast Active 2-Way Bi-Amp + Dual-Sub (~$1,800)

Every driver has its own amplifier channel, and two subs have their own delays. Sample build: `tier3_active_biamp_dual_sub`.

| Part | What to look for | Approx. USD |
|---|---|---|
| Linux mini-PC | x86_64 | 200 |
| 8-channel USB audio interface | Eight line outputs. Do not count headphone or digital ones | 300 |
| 4-channel class D amplifier | For tweeters and woofers. The same gain on all channels, quiet at switch-on | 300 |
| 2-channel class D amplifier | For the two passive subs, rated for their impedance | 200 |
| 2-way speakers with separate driver terminals, pair | Tweeter and woofer that both reach the crossover | 320 |
| Passive 12-inch ported subwoofers, two | The same model, with a known port tuning | 300 |
| Film capacitors in series with the tweeters, two | Non-polarized, for example polypropylene | 20 |
| Calibrated USB measurement microphone | UMIK-1 class, with its own calibration file | 90 |
| Cables and connectors | A connector type for the tweeters that fits nowhere else | 70 |
| **Total** | | **1,800** |

| DAC output (from 0) | Signal | Goes to |
|---|---|---|
| 0 | Tweeter left, high-pass 2400 Hz | Amplifier A channel 1, **series capacitor**, left tweeter |
| 1 | Tweeter right, high-pass 2400 Hz | Amplifier A channel 2, **series capacitor**, right tweeter |
| 2 | Woofer left, 80 to 2400 Hz | Amplifier A channel 3, left woofer |
| 3 | Woofer right, 80 to 2400 Hz | Amplifier A channel 4, right woofer |
| 4 | Sub 1, mono, delay 0 ms | Amplifier B channel 1 |
| 5 | Sub 2, mono, delay 4.5 ms | Amplifier B channel 2 |
| 6 and 7 | Unused, silent | - |

- **The tweeter high-pass is mandatory: at least 800 Hz.** That is the lowest value the software accepts, not a recommendation. Take the real one from the
  tweeter's data sheet; many need 2000 Hz or more.
- **Fit the series protection capacitor.** It is an optional field in the checker, which only prints a note without it. The rest of this project calls it
  mandatory for a bare tweeter, because it also protects against faults after the DSP: [size the capacitor](guides/hardware-wiring-and-safety.md#size-the-capacitor).
- **Remove the metal links** between the tweeter and woofer terminals. Otherwise two amplifier channels are joined.
- **Align the subs with 0 to 20 ms of delay.** Delay the source that arrives first, by about 2.9 ms for each metre. The values in the sample are placeholders for
  [measured ones](guides/phase-and-crossover-alignment-guide.md).

## Build Tier 4 — Indoor/Outdoor Driveway & Patio Dual-Zone (~$1,200)

One interface feeds a pair in the workshop and a pair outdoors, each with its own level. Sample build: `tier4_dual_zone_patio`.

| Part | What to look for | Approx. USD |
|---|---|---|
| Linux mini-PC | x86_64 | 160 |
| 4-to-6-channel USB audio interface | At least four separate line outputs. The sample has six | 230 |
| Class D stereo amplifiers, two | One for each zone, both kept indoors | 220 |
| Indoor workshop speakers, pair | 8 ohm nominal | 180 |
| Weatherproof patio speakers, pair | An outdoor rating, stainless or coated brackets | 220 |
| Outdoor-rated speaker cable, conduit and fittings | Burial-rated if it goes underground | 100 |
| Calibrated USB measurement microphone | UMIK-1 class, with its own calibration file | 90 |
| **Total** | | **1,200** |

| DAC output (from 0) | Signal | Goes to |
|---|---|---|
| 0 | Workshop left, trim -3 dB | Workshop amplifier left |
| 1 | Workshop right, trim -3 dB | Workshop amplifier right |
| 2 | Patio left, trim -6 dB | Patio amplifier left |
| 3 | Patio right, trim -6 dB | Patio amplifier right |
| 4 and 5 | Unused, silent | - |

- **Zone trims only cut.** To make the patio louder than the workshop, turn the workshop down, or turn up the patio amplifier within the rating of its speakers.
- **Both zones play the same program** in the YAML that the checker prints.
- **Keep the amplifiers and the interface indoors**, and think of the neighbors:
  [outdoor and driveway audio](guides/outdoor-and-driveway-audio-guide.md).

## Hardware compatibility checklist

### USB DAC on Linux

- [ ] **Class-compliant with ALSA:** USB Audio Class 2 (UAC2), without a vendor driver. "Works with Linux" in a review is a good sign, not proof.
- [ ] **48000 Hz** on every output at the same time. Some interfaces lose outputs at higher rates; 48 kHz is all you need.
- [ ] **Enough separate line outputs** for the topology, on **one** device. Two interfaces have two clocks and drift apart.
- [ ] After it arrives, it shows up in `aplay -l`.

| Topology | Outputs needed | Channel order in the emitted YAML |
|---|---|---|
| `2.0` | 2 | Left, right |
| `2.1` | 3 | Left, right, sub |
| `2.2` | 4 | Left, right, sub 1, sub 2 |
| `biamp_2way_plus_sub` | 5 | Tweeter left, tweeter right, woofer left, woofer right, sub |
| `biamp_2way_plus_dual_sub` | 6 | Tweeter left, tweeter right, woofer left, woofer right, sub 1, sub 2 |
| `dual_zone_stereo` | 4 | Zone 1 left, zone 1 right, zone 2 left, zone 2 right |

### Speaker load

- [ ] **At least 2.0 ohm at the lowest point** of every load. Parallel speakers divide: four 4 ohm speakers on one channel are 1 ohm, almost a short.
- [ ] **Not below the minimum load of your amplifier.** 2.0 ohm is only the floor of the checker. Many amplifiers need 4 ohm, and a bridged one often 8:
  [amplifier matching](amp-matching.md).

### Garage power: 15 A, 20 A and GFCI

- [ ] **Keep the continuous load at or below 80 % of the breaker.** At 120 V that is **1440 W on 15 A** and **1920 W on 20 A**. Count everything on the circuit, also the
  freezer and the compressor.
- [ ] **A GFCI does not measure load.** It trips on current that leaks to earth. Motors and many power supplies on one GFCI can add up to a trip.
- [ ] **Never bypass a GFCI or lift an earth pin** to cure a trip or a hum. Find the cause: [power and rack safety](guides/power-and-rack-safety.md).

The checker does the 80 % calculation only. Leave work on mains wiring to a licensed electrician.

### Why the limits are hard

Garage Audio is made to be operated by software, also by AI agents, while nobody stands next to the amplifier. So a wrong value should be refused, not played.

| Limit | Value | What it prevents |
|---|---|---|
| **Limiter** | -12 to -0.1 dBFS, last on every output | Digital clipping. It limits the signal, **not the watts** of a too-big amplifier |
| **EQ and trims** | Cut only, 0 dB or less | Boost that uses up headroom and drives a woofer past its limits |
| **Tweeter high-pass** | 800 Hz or higher | Bass in a bare tweeter, which can destroy it in a moment |
| **Ported subsonic high-pass** | At least max(18.0, 0.75 * Fb) Hz | Cone travel below the port tuning *Fb*, where the air in the box no longer holds the cone |
| **Sub delay** | 0 to 20 ms | A typing error, such as seconds for milliseconds |

The subsonic limit here is **stricter than the [DSP linter](dsp-linter.md)**, which fails a filter below 0.65 times the tuning. The Docker stack does not know whether
a sub is ported, so that check is yours. The layers behind each limit: [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

## Live runnable walkthrough

[`bom_check.py`](../examples/hardware-bom-kit/bom_check.py) needs Python 3 and a checkout of this repository, nothing else. It plays nothing, writes no file and
uses no network. Run it from the top directory of the repository.

**1. List the sample builds.** Two are unsafe on purpose.

```console
$ python3 examples/hardware-bom-kit/bom_check.py --list
Build                                     Topology                  Approx.  Expected status
tier1_starter_2_0_stereo                  2.0                       $350     BUILD_COMPATIBLE_AND_SAFE
tier2_workshop_2_1                        2.1                       $800     BUILD_COMPATIBLE_AND_SAFE
tier3_active_biamp_dual_sub               biamp_2way_plus_dual_sub  $1,800   BUILD_COMPATIBLE_AND_SAFE
tier4_dual_zone_patio                     dual_zone_stereo          $1,200   BUILD_COMPATIBLE_AND_SAFE
unsafe_insufficient_dac_channels_biamp    biamp_2way_plus_dual_sub  $1,430   BUILD_INCOMPATIBLE_OR_UNSAFE
unsafe_1ohm_short_and_missing_subsonic    2.1                       $850     BUILD_INCOMPATIBLE_OR_UNSAFE
```

**2. Check a build that passes.** The exit status is 0.

```console
$ python3 examples/hardware-bom-kit/bom_check.py --build tier3_active_biamp_dual_sub
Enthusiast active 2-way bi-amp with dual subs (biamp_2way_plus_dual_sub, about $1,800)
DAC outputs: 8, needed: 6
Status: BUILD_COMPATIBLE_AND_SAFE
```

**3. Check a build that fails.** The exit status is 1, and each problem has a code.

```console
$ python3 examples/hardware-bom-kit/bom_check.py --build unsafe_insufficient_dac_channels_biamp
UNSAFE: bi-amp with dual subs on a stereo DAC (biamp_2way_plus_dual_sub, about $1,430)
DAC outputs: 2, needed: 6
Status: BUILD_INCOMPATIBLE_OR_UNSAFE
  [DAC_CHANNELS_INSUFFICIENT] biamp_2way_plus_dual_sub needs 6 outputs; the DAC has 2.
  [TWEETER_HPF_BELOW_800HZ] Tweeter high-pass at 500 Hz; at least 800 Hz is needed.
  note: No series protection capacitor: a DC fault or thump from the amplifier reaches the tweeter directly.
```

```console
$ python3 examples/hardware-bom-kit/bom_check.py --build unsafe_1ohm_short_and_missing_subsonic
UNSAFE: 1 ohm load and an unprotected ported sub (2.1, about $850)
DAC outputs: 4, needed: 3
Status: BUILD_INCOMPATIBLE_OR_UNSAFE
  [SPEAKER_IMPEDANCE_TOO_LOW] Four 4 ohm speakers in parallel on one channel: 1 ohm; at least 2 ohm is needed.
  [SUBSONIC_HPF_BELOW_FLOOR] Subsonic high-pass at 10 Hz; a port tuned to 32 Hz needs at least 24 Hz.
```

**4. Get the same as JSON** for a script or an agent.

```console
$ python3 examples/hardware-bom-kit/bom_check.py --build unsafe_1ohm_short_and_missing_subsonic --json
{
  "name": "UNSAFE: 1 ohm load and an unprotected ported sub",
  "topology": "2.1",
  "approx_total_usd": 850,
  "status": "BUILD_INCOMPATIBLE_OR_UNSAFE",
  "required_dac_channels": 3,
  "dac_channels": 4,
  "issue_codes": [
    "SPEAKER_IMPEDANCE_TOO_LOW",
    "SUBSONIC_HPF_BELOW_FLOOR"
  ],
  "issues": [
    {
      "code": "SPEAKER_IMPEDANCE_TOO_LOW",
      "message": "Four 4 ohm speakers in parallel on one channel: 1 ohm; at least 2 ohm is needed."
    },
    {
      "code": "SUBSONIC_HPF_BELOW_FLOOR",
      "message": "Subsonic high-pass at 10 Hz; a port tuned to 32 Hz needs at least 24 Hz."
    }
  ],
  "notes": []
}
```

**5. Check all samples.** The exit status is 0 if every build has its expected status, so the two unsafe ones must fail.

```console
$ python3 examples/hardware-bom-kit/bom_check.py --all
ok   tier1_starter_2_0_stereo                  BUILD_COMPATIBLE_AND_SAFE
ok   tier2_workshop_2_1                        BUILD_COMPATIBLE_AND_SAFE
ok   tier3_active_biamp_dual_sub               BUILD_COMPATIBLE_AND_SAFE
ok   tier4_dual_zone_patio                     BUILD_COMPATIBLE_AND_SAFE
ok   unsafe_insufficient_dac_channels_biamp    BUILD_INCOMPATIBLE_OR_UNSAFE
     DAC_CHANNELS_INSUFFICIENT, TWEETER_HPF_BELOW_800HZ
ok   unsafe_1ohm_short_and_missing_subsonic    BUILD_INCOMPATIBLE_OR_UNSAFE
     SPEAKER_IMPEDANCE_TOO_LOW, SUBSONIC_HPF_BELOW_FLOOR
6 of 6 builds have the expected status.
```

**6. Print a CamillaDSP starting point.** This excerpt leaves out some lines, marked `[...]`:

```console
$ python3 examples/hardware-bom-kit/bom_check.py --build tier3_active_biamp_dual_sub --emit-yaml
[...]
devices:
  samplerate: 48000
[...]
  playback: {"type": "Alsa", "channels": 8, "device": "hw:PLAYBACK_PLACEHOLDER", "format": "S32_LE"}
filters:
  tweeter_highpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 2400, "order": 4}}
[...]
  output_limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": true}}
[...]
  sub_subsonic: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 24, "order": 4}}
[...]
  delay_sub_2: {"type": "Delay", "parameters": {"delay": 4.5, "unit": "ms"}}
[...]
pipeline:
  - {"type": "Mixer", "name": "route"}
  - {"type": "Filter", "channels": [0], "names": ["tweeter_highpass", "tweeter_pad", "output_limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["tweeter_highpass", "tweeter_pad", "output_limiter"]}
  - {"type": "Filter", "channels": [2], "names": ["main_highpass", "woofer_lowpass", "eq_cut", "output_limiter"]}
  - {"type": "Filter", "channels": [3], "names": ["main_highpass", "woofer_lowpass", "eq_cut", "output_limiter"]}
  - {"type": "Filter", "channels": [4], "names": ["sub_subsonic", "sub_lowpass", "sub_trim", "delay_sub_1", "output_limiter"]}
  - {"type": "Filter", "channels": [5], "names": ["sub_subsonic", "sub_lowpass", "sub_trim", "delay_sub_2", "output_limiter"]}
dsp_linter: verdict pass, 0 violations, 0 warnings
```

The last line is the result of the project's [DSP linter](dsp-linter.md), run on the YAML that was printed. It goes to stderr, so you can redirect the YAML to a file.
The tool refuses to print a configuration that is not clean. For a build with issues, it prints nothing to stdout, lists the issues on stderr and exits with 1.

- **Replace both device placeholders** with your own devices.
- **`channels` of the playback device is the channel count of your DAC**, because a hardware device often opens only with all its channels. Outputs that the topology
  does not need stay silent.
- **The crossovers are placeholders.** The 80 Hz sub crossover is fixed in the tool. Set the real values from data sheets and measurements, then lint again.

**7. Check your own build.**

```sh
python3 examples/hardware-bom-kit/bom_check.py --input my_build.json
python3 examples/hardware-bom-kit/bom_check.py --input my_build.json --json
python3 examples/hardware-bom-kit/bom_check.py --input my_build.json --emit-yaml > camilladsp.yml
```

| Exit status | Meaning |
|---|---|
| 0 | The build passed. With `--all`: every sample has its expected status |
| 1 | The build has issues. With `--all`: a sample does not have its expected status |
| 2 | Wrong arguments, a missing or wrong field, or an unknown topology |

## Build file format

Copy one build, from its `{` to its `}`, out of [`sample_builds.json`](../examples/hardware-bom-kit/sample_builds.json) into your own file and change it.

| Field | Meaning |
|---|---|
| `name` | One line of text |
| `topology` | One of the six in [the table above](#usb-dac-on-linux) |
| `dac` | `output_channels`, `sample_rates_hz` (a list), and `uac2`. If `uac2` is false you get a note, not an issue |
| `speakers` | A list of loads, each with `name` and `min_impedance_ohm`: the lowest impedance that one amplifier channel sees |
| `biamp` | `enabled`, `tweeter_hpf_hz` and, optional, `series_protection_capacitor` |
| `sub` | `present`, `enclosure` (`sealed` or `ported`), `port_tuning_hz`, `subsonic_hpf_hz` (below the 80 Hz crossover), and `alignment_delay_ms`: one number, or a list with one for each sub |
| `zones` | Only for `dual_zone_stereo`: two entries with `name` and `trim_db` |
| `gains_db` | Optional: `tweeter_pad` and `sub_trim` |
| `limiter_dbfs` | The limit of the output limiter |
| `power` | `circuit_amps` (15 or 20), `mains_volts`, and `total_load_watts` of everything on the circuit |
| `tier`, `description`, `approx_total_usd`, `bom` | For the reader. The checker does not judge parts or prices |
| `expected_status` | Only for the samples, used by `--list` and `--all` |

## Issue codes

The status is `BUILD_COMPATIBLE_AND_SAFE` without issues, otherwise `BUILD_INCOMPATIBLE_OR_UNSAFE`. The codes are stable, so scripts can rely on them.

| Code | Cause | What to do |
|---|---|---|
| `DAC_CHANNELS_INSUFFICIENT` | Fewer DAC outputs than the topology needs | Buy an interface with more line outputs, or choose a simpler topology |
| `SAMPLE_RATE_48K_UNSUPPORTED` | 48000 is not in `sample_rates_hz` | Choose a DAC with 48 kHz |
| `SPEAKER_IMPEDANCE_TOO_LOW` | A load below 2.0 ohm | Use fewer speakers in parallel, or more amplifier channels |
| `TWEETER_HPF_BELOW_800HZ` | A bi-amped tweeter without a high-pass, or below 800 Hz | Raise the crossover to what the tweeter's data sheet asks for |
| `SUBSONIC_HPF_BELOW_FLOOR` | A ported sub without a port tuning or subsonic high-pass, or one below max(18.0, 0.75 * Fb) | Find the tuning of the port, and set the filter to about 0.8 times that |
| `LIMITER_OUT_OF_RANGE` | A limiter outside -12.0 to -0.1 dBFS | Start with -1.0 |
| `SUB_DELAY_OUT_OF_RANGE` | A sub delay below 0 or above 20 ms | If the sub arrives late, delay the main speakers instead |
| `CIRCUIT_LOAD_EXCEEDS_80_PERCENT` | More than 80 % of the breaker rating | Move loads to another circuit |
| `POSITIVE_GAIN_NOT_ALLOWED` | A zone trim, tweeter pad or sub trim above 0 dB | Cut the other channels instead |
| `TOPOLOGY_MISMATCH` | The `biamp`, `sub` or `zones` fields contradict the topology | Correct the topology or the field |

## Check yours, then share it

**Validate your own BOM in five seconds.** Copy a sample, type in your numbers and run `--input`. A missing DAC output costs nothing while it is still a line in a file.

**Then help the next builder:**

- **Share your garage build recipe.** Read [CONTRIBUTING.md](../CONTRIBUTING.md) and [open a pull request](https://github.com/blankenshipz/garage-audio/pulls) with your build file.
- **Ask about a part**, or report one that worked or did not: [open an issue](https://github.com/blankenshipz/garage-audio/issues).

Remove serial numbers, addresses, host names and user names before you post.
