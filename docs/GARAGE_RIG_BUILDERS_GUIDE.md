# Garage rig builder's guide

**Four garage rigs from $350 to $3,200. See the cost, the loudness, the breaker load and a safe CamillaDSP starter before you buy anything.**

> **Illustrative example pricing, not live quotes.** Prices are round example figures for typical parts, without tax or shipping. Loudness and
> current are calculated, not measured. Nobody has built these exact parts lists for this guide; replace the inputs with your data sheets.

- [Pick your tier](#pick-your-tier)
- [Zero-hardware 10-second estimate](#zero-hardware-10-second-bom-and-spl-estimate)
- [Side-by-side comparison](#side-by-side-comparison)
- [The four tiers](#the-four-tiers)
- [Get your CamillaDSP starter](#get-your-camilladsp-starter)
- [Autonomous agent and MCP readiness](#autonomous-agent-and-mcp-readiness)
- [Safety refusals](#safety-refusals)
- [Share your rig](#share-your-rig)

## Pick your tier

```mermaid
flowchart TD
    A[Budget and garage size] --> B{Do you want a subwoofer?}
    B -->|No, 1-car garage or a bench corner| T1["$350: weekend stereo retrofit"]
    B -->|Yes| C{More than one zone?}
    C -->|Yes, bay plus bench or patio| T4["$3,200: bay, bench and patio"]
    C -->|No| D{Active crossover, one amp channel per driver?}
    D -->|No, 2-car garage| T2["$900: two-bay 2.1"]
    D -->|Yes, treated studio| T3["$1,800: active bi-amp studio"]
    T1 --> H[UAC2 DAC + amplifier + speakers]
    T2 --> H
    T3 --> H
    T4 --> H
    H --> S[Garage Audio + CamillaDSP cut-only safety stack]
    S --> P["Cut-only EQ, high-passes, limiter last, 4-hour play cap"]
```

In doubt, start one tier lower and buy a DAC with spare outputs: a second amplifier is easy to add later, a third DAC channel is not.
The [hardware buyer's guide](HARDWARE_BUYERS_GUIDE.md) helps with the parts themselves.

## Zero-hardware 10-second BOM and SPL estimate

You need Python and a checkout, but no audio hardware and no packages:

```sh
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
python3 examples/rig-bom-kit/build_rig_bom.py --all
```

Real output, trimmed to one tier and the refusals:

```text
Illustrative example pricing, not live quotes.

== workshop_900_two_bay_2_1: Two-bay workshop 2.1
   1 x Mini-PC, 8 GB                                              $  140.00
   1 x 4-channel UAC2 USB DAC                                     $  120.00
   1 x Class-D stereo amplifier, 2 x 75 W                         $  110.00
   1 x Mono subwoofer amplifier, 300 W                            $  120.00
   1 x Two-way main speakers, pair                                $  140.00
   1 x Passive 12 inch ported subwoofer, tuned to 28 Hz           $  140.00
   1 x Calibrated USB measurement microphone                      $   75.00
   1 x 12 AWG speaker cable and connectors                        $   25.00
   1 x Wall brackets and isolation pads                           $   35.00
   By category: host $140.00, dac $120.00, amplifier $230.00, speakers $140.00, subwoofer $140.00, measurement $75.00, cabling $25.00, mounting $35.00
   Total: $905.00, $301.67 per used channel (example pricing)
   DAC: 3 of 4 channels used, 1 spare
   Safety: limiter -1.0 dBFS, play cap 240 min, subsonic high-pass 21 Hz
   SPL at 2.5 m: 99.8 dB one speaker, 102.8 dB stereo
   AC at full rated output: 4.66 A at 120 V; 15 A breaker +7.34 A to the 12 A budget; 20 A breaker +11.34 A to the 16 A budget
   CamillaDSP starter config: 0 violations, 0 warnings

Refused, as they should be:
   unsafe_dac_channels_exceeded: channels_used 6 exceeds the 2 output channels of the DAC
   unsafe_biamp_tweeter_hpf_too_low: tweeter_hpf_hz 400.0 is not from 800 to 10000 Hz: a lower high-pass destroys tweeters
   unsafe_play_cap_over_240min: max_play_minutes 300 is not a whole number from 1 to 240, the 4-hour play cap
```

Check one tier against your budget, or get everything as JSON:

```sh
python3 examples/rig-bom-kit/build_rig_bom.py --sample workshop_900_two_bay_2_1 --max-budget-usd 850
python3 examples/rig-bom-kit/build_rig_bom.py --all --json
```

A rig over your budget says `OVER BUDGET` and still exits with 0: that is your decision, not a safety problem. To price your own parts, edit
[`sample_rigs.json`](../examples/rig-bom-kit/sample_rigs.json) in your checkout.

## Side-by-side comparison

All prices are illustrative example pricing, not live quotes.

| | Weekend stereo | Two-bay 2.1 | Active bi-amp studio | Bay, bench and patio |
|---|---|---|---|---|
| **Tier** | $350 | $900 | $1,800 | $3,200 |
| **Example BOM total** | $350.00 | $905.00 | $1,830.00 | $3,260.00 |
| **Cost per used channel** | $175.00 | $301.67 | $366.00 | $543.33 |
| **DAC channels, used of available** | 2 of 2 | 3 of 4 | 5 of 8 | 6 of 8 |
| **Bass extension, assumed** | 55 Hz, no sub | 28 Hz, ported 12 inch | 30 Hz, two sealed 12 inch | 25 Hz, ported 15 inch |
| **Clean SPL at the 2.5 m workbench, one speaker** | 96.0 dB | 99.8 dB | 100.0 dB | 105.8 dB |
| **Clean SPL at the 2.5 m workbench, stereo** | 99.0 dB | 102.8 dB | 103.0 dB | 108.8 dB |
| **AC draw at full rated output, 120 V** | 1.12 A | 4.66 A | 9.20 A | 10.18 A |
| **Breaker and its 80 % budget** | 15 A, 12 A | 15 A, 12 A | 20 A, 16 A | 20 A, 16 A |
| **Measurement mic** | Not included | Calibrated USB | UMIK-1 | UMIK-1 |
| **Play cap** | 180 min | 240 min | 240 min | 240 min |

### How the numbers are made

- **SPL** = sensitivity at 1 m + 10 log10(amplifier watts) - 20 log10(metres), and 3 dB more for a stereo pair. Twice the distance costs
  6 dB; ten times the power gives 10 dB. Room gain and voice coil heating are left out, and your speakers must be rated for that power.
- **AC draw** = all amplifier channels at full rated output / 85 % efficiency + host + DAC, divided by 120 V. Music draws far less on
  average. A power supply with a poor power factor draws more current than this.
- **Breaker budget** = 80 % of the breaker, the NEC rule for loads of 3 hours or more: 12 A on 15 A and 16 A on 20 A. **Everything else
  on the circuit counts too.** A compressor or a table saw needs its own circuit. Ask an electrician before you change wiring.

**These rigs get loud enough to hurt you.** NIOSH recommends at most 8 hours at 85 dBA, and half the time for every 3 dB more: about 15
minutes at 100 dBA. The table shows the limit of the equipment, not a listening level. See [hearing safety](hearing-safety-advisor.md).

## The four tiers

### $350: weekend stereo retrofit

Host, 2-channel DAC, 2 x 50 W amplifier, bookshelf speakers and cable. If you already own a mini-PC, set its price to 0 and the example total
drops by $85. No sub, so the starter has a 45 Hz high-pass that spares small woofers. **Next upgrade:** a measurement microphone.

### $900: two-bay 2.1

Stereo mains and a ported 12 inch sub that is tuned to 28 Hz. Below the tuning, the port no longer holds the cone back, so the subsonic
high-pass is mandatory: at least 18 Hz, and at least 0.75 x the tuning. That is 21 Hz here. **Next upgrade:** absorbers at the first reflections.

### $1,800: active bi-amp studio

Each tweeter and woofer has its own amplifier channel, and both sealed subs share one mono output. The crossover is LR4 at 1800 Hz; the
kit refuses anything below 800 Hz. Check the data sheets of both drivers, and check every output **without the tweeters** first: one swapped
cable sends a tweeter full bass. **Next upgrade:** a second sub output for separate delays.

### $3,200: bay, bench and patio

A 2.1 system in the bay, stereo nearfields at the bench, and an IP65 pair outdoors that plays mono from one output. The bench starts at -3 dB and
the patio at -6 dB, for you and for your neighbors. Use outdoor-rated cable. **Next upgrade:** your own trim and limiter for each zone. The
[multi-zone guide](MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md) goes deeper.

## Get your CamillaDSP starter

```sh
python3 examples/rig-bom-kit/build_rig_bom.py --sample workshop_900_two_bay_2_1 --emit-safe-yaml > ../my-rig.yml
python3 examples/starter-presets/validate_presets.py ../my-rig.yml
```

Every starter passes the [DSP linter](dsp-linter.md) with 0 violations and 0 warnings. Before you use it:

1. Replace `hw:AudioInterface,0` and the sample format with those of your DAC. If the DAC only opens with all its channels, add silent
   outputs that end in the limiter too.
2. Check the crossover points against the data sheets of your drivers.
3. Validate again after every edit, and start with the amplifiers turned down.
4. Measure, then cut peaks. Never fill dips: the starter has no EQ, because nobody has measured your garage.

## Autonomous agent and MCP readiness

Every tier gets the same autonomous on-platform agent and the same MCP control surface. A $350 rig is not a lesser citizen:

| Surface | Tools | Use it for |
|---|---|---|
| [Garage Audio MCP](guides/mcp.md) | 116 Garage Audio MCP tools | Playback, rooms, scenes and EQ on a running system |
| [Ops MCP](ops-mcp.md) | 197 Ops MCP tools, 136 of them read-only | Planning, diagnosis, measuring and DSP checks |
| [Remote MCP](remote-mcp.md) | 3 Remote MCP tools | Access over OAuth. Source only, not deployed |

The speaker-safety bounds are the same for you, for a script and for an [agent](agents.md):

| Bound | Limit |
|---|---|
| Limiter | From -12 to -0.1 dBFS, last on every output |
| EQ | Cut-only, never above 0 dB |
| Bi-amp tweeter high-pass | At least 800 Hz |
| Ported subsonic high-pass | At least 18 Hz and at least 0.75 x the port tuning |
| Play cap | 4 hours, at most 240 minutes |

**What to expect today:** the Docker stack makes its own configuration for the layouts 2.0, 2.1, 2.2 and bi-amp, and its device worker enforces the
play cap. The sub of the $1,800 rig and the extra zones of the $3,200 rig go beyond those layouts: run them with your own CamillaDSP and
set a stop yourself, because CamillaDSP has no play cap. See the [status](../README.md#status) and the
[speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

A first prompt for an agent that is connected to the Ops MCP server:

```text
I have a two-car garage and about $900. Read examples/rig-bom-kit/sample_rigs.json, run build_rig_bom.py for the
$900 tier, and tell me which part limits the loudness at my bench. Change nothing and play nothing.
```

## Safety refusals

Three samples are unsafe on purpose. Each is refused with exit code 2 and a reason on stderr:

```console
$ python3 examples/rig-bom-kit/build_rig_bom.py --sample unsafe_dac_channels_exceeded; echo "exit $?"
REFUSED: unsafe_dac_channels_exceeded: channels_used 6 exceeds the 2 output channels of the DAC
exit 2
$ python3 examples/rig-bom-kit/build_rig_bom.py --sample unsafe_biamp_tweeter_hpf_too_low; echo "exit $?"
REFUSED: unsafe_biamp_tweeter_hpf_too_low: tweeter_hpf_hz 400.0 is not from 800 to 10000 Hz: a lower high-pass destroys tweeters
exit 2
$ python3 examples/rig-bom-kit/build_rig_bom.py --sample unsafe_play_cap_over_240min; echo "exit $?"
REFUSED: unsafe_play_cap_over_240min: max_play_minutes 300 is not a whole number from 1 to 240, the 4-hour play cap
exit 2
```

`--allow-positive-eq`, `--allow-exceed-play-cap` and `--bypass-limiter` exist only to be refused, also with exit code 2. `--all` lists the unsafe
samples and exits with 0, because reporting them is its job.

## Share your rig

The best parts list is one that somebody has built. Yours helps the next person with the same garage:

- **[Open an issue](https://github.com/blankenshipz/garage-audio/issues)** with your garage rig BOM, a speaker pairing that worked, one that did
  not, or your upgrade story. Numbers from your own meter are worth more than any table here.
- **[Send a pull request](https://github.com/blankenshipz/garage-audio/pulls)** that adds your rig to
  [`sample_rigs.json`](../examples/rig-bom-kit/sample_rigs.json) or corrects a price. [CONTRIBUTING.md](../CONTRIBUTING.md) shows how.
- **[Star the repository](https://github.com/blankenshipz/garage-audio)** if this saved you a wrong purchase, so that other builders find it.

Leave out serial numbers, addresses and anything else that identifies your home. A copy-paste start:

```text
Garage: 2-car, detached, about 6 x 6 x 2.7 m
Tier I started from: $900
DAC / amplifier / speakers / sub:
What I paid in total:
Loudness at the bench, and how I measured it:
What I would buy differently:
```
