# Hardware compatibility and DIY builds

Choose hardware that fits Garage Audio, then start from one of four builds between about $250 and $2,000.

| You want to | Go to |
|---|---|
| See quickly what works | [Compatibility at a glance](#compatibility-at-a-glance) |
| Choose a part | [Computer](#host-computer), [audio interface](#usb-audio-interface), [microphone](#measurement-microphone) |
| Copy a whole system | [The four builds](#the-four-builds) |
| Help others choose | [Share what you know](#share-what-you-know) |

> **What has really been tested:** stereo playback through a Behringer UMC1820, on one system. Subwoofers, bi-amp, measuring and every
> other interface are tested in software only ([status](../README.md#status)). The builds below are designs on paper.

## Compatibility at a glance

| Part | Fits | Does not fit |
|---|---|---|
| **Computer** | Linux on x86_64, with systemd, root access, Docker with Compose and wired Ethernet | arm64, such as a Raspberry Pi, for the full stack |
| **Audio interface** | USB class-compliant, 48000 Hz, 2 to 32 output channels | Devices that need a vendor driver, or two interfaces used as one |
| **Layouts on the Docker stack** | 2.0, 2.1, 2.2 and bi-amp, with at most four outputs | Bi-amp with a subwoofer, or a second zone on the same interface |
| **Microphone** (optional) | USB microphone with its own calibration files, or an XLR microphone on the interface | A phone |

## Host computer

A used x86_64 mini-PC with an SSD is a good start. Prefer one without a fan if the air is dusty. The network port must accept a second
MAC address; the [full requirements](hardware-compatibility.md#what-else-you-need) explain why.

**Raspberry Pi and other arm64 computers:** the full container stack is not built for them yet. The images contain
[amd64 binaries](operations/porting.md#amd64-only). The offline command-line planners and DSP calculations are portable Python (3.13 or
newer), so you can still plan a system on a Pi. An arm64 port would be a valuable contribution.

## USB audio interface

Count the outputs first. You need one playback channel for each speaker or driver with its own signal.

| Separate outputs | Good for | On the Docker stack |
|---|---|---|
| **2** | Stereo | 2.0 |
| **4** | One or two subwoofers, or an active two-way pair | 2.1, 2.2 or bi-amp |
| **8 or more** | Room to grow, or several zones | Up to four outputs. More need your own CamillaDSP configuration |

A headphone socket often repeats outputs 1 and 2, so it does not count. If you may want a subwoofer later, buy four outputs now. The
[list of models with a profile](hardware-compatibility.md#built-in-profiles) says which one was used on real hardware.

### Keep ALSA stable

- **Inspect the interface on the first day**, while you can return it. This plays and changes nothing:

  ```sh
  python3 scripts/bootstrap-container-audio.py --inspect
  ```

- **Use a card name, not a number.** In a CamillaDSP configuration of your own, write `hw:CARD=<NAME>,DEV=0`. Card numbers can change
  after a restart. The Docker stack finds your interface through its [device policy](hardware-profiles.md#set-up-your-dac) instead.
- **Prefer `hw:` to `plughw:`.** `plughw:` converts silently and can hide a wrong channel count.
- **Use a mode that the interface really offers.** Channels, format and rate belong together. Some have fewer channels at higher rates.
- **Let one program open it.** Desktop sound servers must release the interface first.
- **Plug it straight into the computer**, always into the same port, and not through a hub.

Never send a test signal straight to the interface while a tweeter is connected. It bypasses the high-pass and the limiter.

## Measurement microphone

You can start without one, but do not set up an EQ without measuring.

| Microphone | Good to know |
|---|---|
| **miniDSP UMIK-1** | Calibrated USB microphone. Enough for these builds |
| **miniDSP UMIK-2** | Also a calibrated USB microphone. Choose it for its specifications, not because these builds need it |
| **XLR measurement microphone** | Needs phantom power and an input on the interface. Allows a loopback for exact timing |

- Download **both** calibration files, 0° and 90°, for the serial number of your own microphone.
- **With the 90° file, point the microphone straight up.** This is the default here, and suits a room with several speakers.
- **With the 0° file, point it at the speaker.** The wrong pairing gives a wrong treble curve.
- Keep the serial number and the calibration file out of issues and pull requests.
- A USB microphone runs on its own clock. Use it for levels and EQ, and be careful with fine delays.

Next: the [measurement workflow](ops-mcp-measurement.md#recommended-microphone).

## The four builds

The recipes are in [`examples/diy-builds/`](../examples/diy-builds/README.md). To check and compare them:

```sh
python3 examples/diy-builds/verify_builds.py
```

```text
ok    01-budget-2.0-workshop.json
ok    02-two-car-garage-2.1.json
ok    03-active-biamp-woodshop.json
ok    04-dual-sub-gym-driveway.json

Build                    Budget   Parts   Outputs  Stack layout    Limiter dBFS  Tweeter HPF  Sub delay ms  Play cap
-----------------------  -------  ------  -------  --------------  ------------  -----------  ------------  --------
Budget 2.0 workshop      ~$250    $250    2/2      2.0             -1.0          -            -             240 min
Two-car garage 2.1       ~$600    $600    3/4      2.1             -1.0          -            0.0           240 min
Active bi-amp woodshop   ~$1,200  $1,188  4/8      bi-amp          -6.0..-1.0    2000 Hz      -             180 min
Dual-sub gym + driveway  ~$2,000  $1,968  6/8      2.2 (gym only)  -10.0..-1.0   -            0.0, 4.5      180 min

4 of 4 recipes passed. Prices are approximate estimates.
Paper checks only: nothing was applied, played or measured.
```

**Outputs** are used and available channels. The verifier reads JSON files only. It changes nothing on a running system, and the recipes
cannot be loaded as configuration. To set up a real system, follow the [recipe for your layout](recipes/README.md).

### Budget 2.0 workshop, about $250

**For:** Spotify at the workbench, controlled from a phone.

A used mini-PC, a stereo USB DAC, a small class D amplifier and used bookshelf speakers. This layout is the closest to what has run on
real hardware. If you already own speakers or a computer, it costs much less. The DAC has no output left for a subwoofer.

[Parts and values](../examples/diy-builds/01-budget-2.0-workshop.json) · [Set up 2.0](recipes/stereo-2.0.md)

### Two-car garage 2.1, about $600

**For:** music with real bass while you work on a car.

A four-output interface, two bookshelf speakers and one powered subwoofer, crossed over at 80 Hz. The budget includes a UMIK-1 class
microphone, because subwoofer level, delay and polarity need a measurement. The fourth output is free for a second subwoofer.

[Parts and values](../examples/diy-builds/02-two-car-garage-2.1.json) · [Set up 2.1](recipes/sub-2.1.md)

### Active bi-amp woodshop, about $1,200

**For:** experienced builders who want DSP instead of a passive crossover.

One amplifier drives the tweeters and another the woofers. The electronics sit in a cabinet with filtered vents, away from the saws.

> **A wiring mistake can destroy a tweeter at once.** Every tweeter needs a high-pass of **at least 800 Hz**. That is only the floor: the
> recipe uses 2000 Hz as an example, and you must use a frequency that the maker of your tweeter allows. The series capacitor is a second
> line of defence and does not replace the high-pass.

[Parts and values](../examples/diy-builds/03-active-biamp-woodshop.json) · [Set up bi-amp](recipes/bi-amp.md)

### Dual-sub gym and driveway, about $2,000

**For:** even bass across a home gym, and quieter music outside.

Two subwoofers can even out the bass between training spots. Each has its own delay within 0 to 20 ms. The 4.5 ms in the recipe is a
placeholder: find yours by [measuring](guides/multi-sub-walkthrough.md).

**The Docker stack can play only the gym part**, as layout 2.2. The driveway needs outputs 5 and 6, and so your own CamillaDSP
configuration for all six outputs, instead of the stack. The stack's limiter and other safeguards then do not protect you.

**The limiter does not promise quiet neighbors.** The driveway outputs stop at -10 dBFS, but that is a digital level. How loud it is at
the property line depends on the amplifier, speakers, distance and surroundings. Measure there, turn the amplifier down, and check the
local rules. The [neighbor noise guide](guides/neighbor-noise-and-open-door.md) helps with the estimate.

[Parts and values](../examples/diy-builds/04-dual-sub-gym-driveway.json) · [Set up 2.2](recipes/dual-sub-2.2.md)

## Before you buy

- **Prices are approximate US estimates**, without tax and shipping. Used prices vary most.
- **Replace the example ratings** with those from the data sheets, and run the verifier on your copy.
- **Check it in more depth** with the [garage build blueprints](guides/garage-build-blueprints.md), which feed the project's planners.
- **Read the [wiring and safety guide](guides/hardware-wiring-and-safety.md)** before the first power-up. Leave mains wiring to a
  licensed electrician.

## Share what you know

**You can make this project useful to more people today, without writing code.** So far, only one interface is confirmed on real hardware.
Your report could be the second.

| You have | Do this |
|---|---|
| **A USB interface** that worked, or did not | [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the model, channels, format, rate and the last step you reached |
| **A finished garage, shop or gym** | [Open a pull request](https://github.com/blankenshipz/garage-audio/pulls) with [your build recipe](../examples/diy-builds/README.md#share-your-build) |
| **A question about a part** | [Ask in an issue](https://github.com/blankenshipz/garage-audio/issues) before you buy |
| **An arm64 computer and some patience** | [Open an issue](https://github.com/blankenshipz/garage-audio/issues) about the port, and read [what it needs](operations/porting.md#amd64-only) |

Failed attempts help too. Remove serial numbers, IP and MAC addresses, host names and user names before you post.

If this guide saved you a wrong purchase, star the repository and pass it on to someone with a quiet garage.
