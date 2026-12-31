# Benchmarks and system sizing

Which computer do you need for garage or workshop audio? This page gives sizing tables, budgets for CPU, memory,
USB and power, and a benchmark you can run.

> **The full stack runs on Linux x86_64 only.** A Raspberry Pi 4, a Raspberry Pi 5 or another Arm board **cannot
> run it**. See [hardware compatibility](hardware-compatibility.md) and [amd64 only](operations/porting.md#amd64-only).

**What is measured here:** only the benchmark output below, from one x86_64 computer. It is not one of the tiers
on this page. This project has not benchmarked a Pi, an N100 box or an office PC, and it has no tested minimum.
The other figures are from vendors or are estimates, and each table says which.

## Size your setup

Choose by the outputs you need first. The host matters less than the DAC.

| Setup | DAC outputs | Layout | How far it is tested |
|---|---|---|---|
| **2.0** at a workbench | 2 | `2.0` | The only tier heard on real hardware |
| **2.1** in a shop | 4, 3 used | `2.1` | Not verified on real hardware |
| Stereo with **two subs** | 4 | `2.2` | Software tests only |
| Active **bi-amp**, no sub | 4 | `bi-amp` | Software tests only |
| Bi-amp **and** subs, or **two zones** on one DAC | 8 | Your own CamillaDSP configuration | Beyond the Docker stack |

The Docker stack has **at most four outputs**. With a configuration of your own, nothing enforces the tweeter
high-pass and the limiter for you. See the [three tiers](guides/hardware-buying-guide.md#three-tiers) and
[what is not supported](recipes/README.md#not-supported).

## Choose the host

| Host | Full stack | Use it for | CPU | Memory | Power |
|---|---|---|---|---|---|
| **Intel N100 mini-PC** | Possible, not tested | Any setup above (estimate). Fanless models suit dust | 4 cores, up to 3.40 GHz (vendor) | 8 GB or more (estimate); processor limit 16 GB (vendor) | About 15 W playing (estimate); processor TDP 6 W (vendor) |
| **Repurposed office PC**, x86_64 | Possible, not tested | A clean place, for example behind a wall. Fans collect dust | 4 threads or more (estimate) | 8 GB or more (estimate) | 30 to 70 W (estimate) |
| **Raspberry Pi 4** | **No** | Planners, the benchmark, a separate player, or your own CamillaDSP | 4 x Cortex-A72, 1.5 GHz (vendor) | 2 GB or more (estimate) | 3 A supply (vendor) |
| **Raspberry Pi 5** | **No** | The same | 4 x Cortex-A76, 2.4 GHz (vendor) | 2 GB or more (estimate) | 27 W supply (vendor) |
| **Generic Arm board** | **No** | The same | 64-bit, 4 cores (estimate) | 2 GB or more (estimate) | 5 to 15 W (estimate) |

The sources of the vendor figures are in
[`hardware-tiers.json`](../examples/audio-benchmarks/hardware-tiers.json). This command prints the tiers:

```sh
python3 examples/audio-benchmarks/run_benchmarks.py --tiers
```

What an Arm board can do:

- **Planners and this benchmark.** They need Python 3.13 or newer. Check with `python3 --version`. Nobody has
  reported a run on a Pi yet.
- **A separate player** that Music Assistant groups with the garage. The garage itself still needs an x86_64 host.
- **A CamillaDSP that you install and manage yourself.** CamillaDSP has
  [Arm builds](https://github.com/HEnquist/camilladsp/releases/tag/v4.1.3). This project does not install,
  supervise or protect such a setup.

## CPU budget

This project has no measured figure for CamillaDSP's real-time load, on any host.

The work grows with the sample rate, the number of channels and the number of filters. Long FIR filters cost more
than a few biquads. For example, 4 channels at 48000 Hz with 8 biquads each are
4 x 48000 x 8 = 1,536,000 filter steps in each second. The benchmark's Python loop shows how fast Python does such
steps. CamillaDSP is different software, so do not read a CPU load from that number.

Before you rely on a host, play music through it for an hour. Watch its CPU use and temperature, and listen for
dropouts. Do this with the lid closed and on a warm day.

## Memory budget

| Use | Memory | Basis |
|---|---|---|
| The benchmark process | About 30 to 35 MiB at its peak | Measured in several runs on the computer below |
| The full stack with Music Assistant, on x86_64 | 8 GB or more | Estimate, not measured |
| Planners only | 2 GB or more | Estimate |

## USB bandwidth budget

The audio data for one direction is:

**channels x bytes per sample x sample rate**

At 48000 Hz with 32-bit samples (4 bytes):

| Channels | Bytes per second | Mbit/s | Bytes in each 1 ms |
|---|---|---|---|
| 2 | 2 x 4 x 48000 = 384,000 | 3.1 | 384 |
| 4 | 4 x 4 x 48000 = 768,000 | 6.1 | 768 |
| 8 | 8 x 4 x 48000 = 1,536,000 | 12.3 | 1,536 |
| 1, a microphone | 1 x 4 x 48000 = 192,000 | 1.5 | 192 |

These are calculations of the audio data alone. USB adds overhead.

- A **full-speed** (12 Mbit/s) USB audio stream uses isochronous packets. One packet holds at most 1,023 bytes
  ([Linux USB core](https://github.com/torvalds/linux/blob/master/drivers/usb/core/config.c)), usually one in each
  [1 ms frame](https://github.com/torvalds/linux/blob/master/include/linux/usb.h).
- So eight channels with 3-byte samples (1,152 bytes) or 4-byte samples do not fit in one such stream. Use a
  **high-speed** (480 Mbit/s) DAC for eight channels.
- Four channels fit at full speed on paper. A high-speed DAC leaves far more room.
- Give the DAC its own USB port and avoid a hub.
- A USB isolator must support the speed of your DAC. Check its data sheet.

## Power budget

**Supply at the board.** A Pi feeds USB devices from its own supply. The Raspberry Pi
[power supply documentation](https://github.com/raspberrypi/documentation/blob/master/documentation/asciidoc/computers/raspberry-pi/power-supplies.adoc)
gives 1.2 A for all USB devices together on a Pi 4. On a Pi 5 it gives 1.6 A with a 5 A supply and 600 mA with
another one. A DAC or interface that draws more needs its own supply.

**Load on the wall circuit.** The planner uses typical values for each kind of device, not values of your
products. A mini-PC, a USB DAC, a stereo amplifier and a powered sub:

```console
$ echo '{"circuit":"us_15a_120v","gfci":true,"loads":[{"preset":"mini_pc_streamer"},{"preset":"usb_dac_interface"},{"preset":"class_d_stereo_amp"},{"preset":"powered_sub_12in"}]}' | PYTHONPATH=. python3 -B -m garage_audio.cli power budget -
Circuit: 15 A at 120 V
Running load: 165 W, 2.1 A, 14 % of the breaker; +9.9 A to the 80 % limit
Worst start: powered_sub_12in, 9.3 A, 0.6 times the breaker rating
Voltage drop: 0.4 % running, 1.9 % at the worst start (15 m of AWG 14)
Switch on in this order, and off in the reverse order:
  1. mini_pc_streamer
  2. usb_dac_interface
  3. class_d_stereo_amp
  4. powered_sub_12in
Recommended:
  - Switch on and off in the order of the sequences, with the volume turned down.
Verdict: PASS
Read-only: nothing was switched or applied. These are planning figures, not an inspection. Keep the safety earth of every device connected and ground-fault protection in service. Let a licensed electrician do all work on fixed wiring, and stop using anything that shocks, smells or gets hot.
```

Add your tools and heaters to the list, because they share the breaker. See
[mains power](guides/hardware-buying-guide.md#mains-power).

A host that is always on uses energy all year. At 15 W that is about 131 kWh, and at 50 W about 438 kWh
(watts x 8,760 hours / 1,000).

## Run the benchmark

You need a checkout and Python 3.13 or newer. No audio hardware is needed, and nothing is played.

```sh
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
```

This is one real run. **Your timings will differ**, and they vary from run to run.

```console
$ python3 examples/audio-benchmarks/run_benchmarks.py
Audio benchmarks: Linux x86_64, Python 3.13.5
Median of the repeats. Timings vary from run to run and from computer to computer.

Profile stereo (lint verdict: pass)
  build config             0.014 ms   (min 0.013, max 0.026, n=15)
  lint                     1.011 ms   (min 0.912, max 13.028, n=15)
  frequency response       4.132 ms   (min 2.850, max 8.310, n=15)
Profile 2.1 (lint verdict: pass)
  build config             0.017 ms   (min 0.016, max 0.058, n=15)
  lint                     3.723 ms   (min 3.418, max 4.906, n=15)
  frequency response       6.838 ms   (min 6.767, max 8.902, n=15)
Profile bi-amp (lint verdict: pass)
  build config             0.026 ms   (min 0.025, max 0.042, n=15)
  lint                     4.942 ms   (min 4.568, max 21.697, n=15)
  frequency response       7.858 ms   (min 7.734, max 20.480, n=15)

CamillaDSP --check: skipped, no camilladsp binary on PATH and no --camilladsp option

Pure-Python biquad loop, 48000 samples x 8 sections
  time                    46.000 ms   (min 45.306, max 85.574, n=15)
  throughput                8.35 million sample-sections per second
  This is Python speed. It is not CamillaDSP's real-time load.

Subwoofer alignment, synthetic room: 2 subs, 3 seats, 64 points, up to 2 cuts
  solve                  454.300 ms   (min 448.520, max 457.163, n=5)

Peak memory of this Python process: 34.9 MiB
```

How to read it:

- **median** is the time to compare. A large **max** usually means that the computer did something else.
- **lint** and **frequency response** say how long you wait for a configuration check.
- **CamillaDSP `--check`** is the time to start the binary and read a configuration. It is not playback. The run
  above had no binary, so it says `skipped`.
- **solve** says how long one [multi-sub alignment](multisub-optimizer.md) takes on a small synthetic room. A
  larger room with more seats takes longer.

Check that the results are right, apart from speed:

```sh
python3 examples/audio-benchmarks/run_benchmarks.py --verify
```

The [example's README](../examples/audio-benchmarks/README.md) shows its output and all options.

## Set up a mini-PC

1. Buy an x86_64 mini-PC with a wired network port. See the [host computer](guides/hardware-buying-guide.md#host-computer)
   checklist.
2. Run the benchmark and `--verify` on it.
3. Follow the [install guide](operations/install.md).
4. Before you connect amplifiers, read the
   [pre-power-on checklist](guides/hardware-wiring-and-safety.md#pre-power-on-checklist).
5. Report how it went.

## Share your result

Real reports are what this page lacks. Nobody has to have a success to report.

- **Ran the benchmark or installed on your hardware?** Open an
  [install or hardware report](https://github.com/blankenshipz/garage-audio/issues/new?template=install_report.yml).
  Paste the benchmark output, and name the computer and the DAC. For a Pi or another Arm board, say that you ran
  only the benchmark or the planners.
- **Built a garage or workshop system?** Share a
  [build blueprint](https://github.com/blankenshipz/garage-audio/issues/new?template=garage_build_blueprint.yml).
- **Found a wrong figure?** Open an [issue](https://github.com/blankenshipz/garage-audio/issues) or a
  [pull request](https://github.com/blankenshipz/garage-audio/pulls). Read [contributing](../CONTRIBUTING.md) first.

Remove host names, addresses and serial numbers from everything you post.
