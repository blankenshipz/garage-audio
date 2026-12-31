# FAQ and architecture decision guide

The questions people ask before they star or install Garage Audio, with short answers first and links to the details.

> **Where the project stands:** version 0.1.0, with one reference installation. Stereo playback through Spotify Connect is the only
> path reported to work on real hardware. Subwoofers, bi-amp, the limiter, and measuring and applying a correction are tested **in
> software only**. See the [status table](../README.md#status).

| Question | Short answer |
|---|---|
| [Does a Raspberry Pi 4/5 work?](#do-i-need-a-dedicated-linux-pc-or-does-a-raspberry-pi-45-work) | Not for the full stack, which needs Linux on x86_64. A Pi can run the planners |
| [Can I try it on macOS or Windows?](#can-i-use-the-safety-linter-and-acoustic-engines-offline-on-macoswindows-without-docker-or-a-dac) | No Docker or DAC needed. macOS should work; on Windows, use WSL2 |
| [Why CamillaDSP?](#why-camilladsp-instead-of-minidsp-equalizerapo-or-pulseeffects) | It is scriptable, runs without a desktop, and its whole configuration can be checked |
| [Can an agent tune my room safely?](#can-an-ai-agent-really-tune-my-room-without-blowing-my-tweeters-or-waking-my-neighbors) | Its digital limits are in code. Tweeters also need a capacitor, and neighbors need you |
| [Do I need a measurement mic on day one?](#do-i-need-a-calibrated-usb-measurement-mic-on-day-one) | No |
| [What if the DAC is unplugged?](#what-happens-if-my-usb-dac-gets-bumped-or-unplugged-mid-playback) | The music stops. Reconnecting the DAC does not restart it |
| [2.0, 2.1, 2.2 or bi-amp?](#how-do-i-decide-between-20-21-22-and-active-2-way-bi-amp) | Start with 2.0. Add one sub next |

## Try it now

You need `git` and Python 3.13 or newer on Linux, macOS or WSL2. There is nothing to install, and nothing plays:

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 -B examples/dsp-linter/lint_dsp_config.py --preset missing-tweeter-hpf-fail
PYTHONPATH=. python3 -B -m garage_audio.cli room-modes analyze --length 6 --width 4 --height 3
```

The first `python3` command **fails on purpose**: it shows how the linter catches a tweeter without a high-pass. The second
calculates the bass resonances of a 6 × 4 × 3 m garage; put in your own dimensions.

Next: [more planners](guides/quickstart.md#try-the-offline-planners), or the [three quickstart paths](guides/quickstart.md).

## Do I need a dedicated Linux PC, or does a Raspberry Pi 4/5 work?

**For the full stack, you need Linux on x86_64, with systemd, root access and Docker. A Raspberry Pi 4 or 5 does not work**, not even
with a 64-bit system: the image build checks for `amd64` and unpacks an amd64 CamillaDSP. An arm64 port needs
[more than a rebuild](operations/porting.md#amd64-only).

The PC does not have to be new or used for nothing else, but a dedicated one is the calmer choice: the stack takes sole control of
the DAC, and a busy host can interrupt the music. A used fanless mini-PC with wired Ethernet is a reasonable start. There is
[no benchmark for a minimum](guides/hardware-buying-guide.md#host-computer). To prepare the host for months of uptime, see
the [Linux host tuning guide](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md).

| You have | What you can do |
|---|---|
| An x86_64 mini-PC, NUC or old desktop with Linux | Everything, including the full stack. That is still [a porting job](guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job), not a one-command install |
| A Raspberry Pi 4 or 5 | Run the planners, if it has Python 3.13. Or use it as a separate player that Music Assistant groups with the garage |
| A laptop | Plan the system today and choose the host later |

## Can I use the safety linter and acoustic engines offline on macOS/Windows without Docker or a DAC?

**Without Docker, a DAC or a network connection: yes. The operating system matters more.** The planners and the
[linter](dsp-linter.md) use only the Python 3.13 standard library.

| System | Planners and linter | Full stack |
|---|---|---|
| **Linux** | Yes; this is where they are tested | x86_64 only |
| **macOS** | Expected to work, but nobody has reported it yet | No |
| **Windows with WSL2** | Expected to work, since it is a Linux environment; also not reported yet | Not supported |
| **Windows, native Python** | **Mostly no.** The linter, `room-modes` and many others stop with `No module named 'fcntl'`, a module that only Unix has | No |

If you try macOS or WSL2, [tell us how it went](https://github.com/blankenshipz/garage-audio/issues). Two lines are enough.

**Already have a CamillaDSP configuration?** Check it with the example script, which reads YAML and JSON (`garage-audio lint-dsp`
reads JSON only). Name the tweeter outputs, counted from 0, or their high-pass is not checked:

```sh
python3 -B examples/dsp-linter/lint_dsp_config.py --config active.yml --speaker-mode biamp --tweeter-channel 0 --tweeter-channel 1
```

More: [safety linting guide](guides/camilladsp-safety-linting-guide.md). A pass is not a permission to play loud.

## Why CamillaDSP instead of miniDSP, EqualizerAPO, or PulseEffects?

Garage Audio needs an engine that runs on Linux without a desktop, routes and filters each output separately, and takes its whole
configuration as data that code can check before it plays. CamillaDSP does that. The others are good at different jobs:

| Tool | What it is | Choose it if |
|---|---|---|
| **CamillaDSP, inside Garage Audio** | DSP engine for Linux, here with fixed limits, planners and agent tools | You want an agent to operate the system and accept an early project |
| **CamillaDSP alone** | The same engine, configured by you | You need FIR filters, a three-way system or more than four outputs, and will handle the safety yourself |
| **miniDSP** | A hardware box that needs no computer after setup | You want a proven, measured 2.1 or active system now |
| **EqualizerAPO** | A system-wide equalizer for Windows | You want to EQ a Windows PC |
| **PulseEffects**, now EasyEffects | Desktop effects for Linux | You want to improve the sound of a Linux desktop |

**CamillaDSP does not make a system safe by itself.** It also plays a boost, or a tweeter without a high-pass. Garage Audio adds the
checks, and in return allows less: at most four outputs, and no FIR on the Docker stack.

For most people who want a measured active system today, REW with a miniDSP is the safer choice. The
[full comparison](guides/comparing-garage-audio.md) also covers AVRs and smart speakers.

## Can an AI agent really tune my room without blowing my tweeters or waking my neighbors?

**It can work inside limits that it cannot raise.** They are in the code, not in the prompt, and the worker that opens the DAC checks
them again. That lowers the risk. It is not a guarantee, and the tuning loop has not been verified on real speakers yet.

| Limit on the Docker stack | Value |
|---|---|
| Correction EQ | Cuts only, -12 to 0 dB. A boost is refused |
| Limiter | Last step on every routed output, -12 to -0.1 dBFS. There is no "off" |
| Measurement sweeps | Peak at -12 dBFS or lower |
| Speaker-identify tones | -20 dBFS or lower |
| Bi-amp tweeter high-pass | Required, at 800 Hz or higher. You can raise that floor, not lower it |
| Music playback | Stops after 4 hours. A pause does not extend it |
| After a security, identity or policy stop | The audio service has `Restart=no`: a person has to start it again |

Each limit with its place in the code: [safety invariants](guides/safety-invariants.md).

**Your tweeters.** 800 Hz is the lowest value the software accepts, **not a safe crossover for your tweeter**. Many need 2 kHz or
more, so use the data sheet. Software cannot stop a swapped cable or an amplifier thump: fit a
[capacitor in series with each tweeter](guides/active-biamp-guide.md#2-fit-the-capacitor) too.

**Your neighbors.** dBFS is a digital level, not loudness in the room. A sweep at -12 dBFS can wake the street if the amplifier is
turned up. Set the amplifier low, do not sweep at night, and work out a
[property-line budget](guides/neighbor-noise-and-open-door.md). The `late_night` [scene](listening-scenes.md) reduces the bass and
sets a volume ceiling when it is applied, but somebody can turn the volume up again.

**How much may the agent do?** By default, changes inside the limits apply **directly, without an approval step**. For a first
look, [connect it read-only](guides/agent-prompt-library.md#connect-read-only-first).

These limits belong to the Docker stack. A native CamillaDSP behind the ops MCP server has
[different ones](ops-mcp.md#speaker-protection-limits).

## Do I need a calibrated USB measurement mic on day one?

**No.** You can play music, plan the room, place the speakers and lint a configuration without one. Placement and wiring come first
anyway, because EQ cannot repair them.

| Stage | Microphone |
|---|---|
| Planning, wiring, first sound | None |
| Setting subwoofer level and crossover by ear | None, but a measurement shows more |
| Measured room correction, or comparing before and after | **Yes:** a USB measurement mic with a calibration file for its own serial number |

A phone is no substitute: [phone measurement is not implemented](ops-mcp-measurement.md#phone-microphone-design-only). Already use
REW? [Import its EQ](guides/rew-and-autoeq-interop.md).

When you buy one, read the [microphone and sweep guide](guides/measurement-mic-calibration-and-sweep-guide.md) before the first
sweep.

## What happens if my USB DAC gets bumped or unplugged mid-playback?

**The music stops, and reconnecting the DAC does not bring it back.** That is deliberate: sound should not return while you are holding a
loose cable. Restarting the service is different: Spotify can then resume by itself.

On the Docker stack:

1. The worker checks the DAC about ten times a second. If the check fails, it kills the audio processes and releases the device.
2. It records a reason, usually `device_missing`. You may see `owned_child_exited` instead, if CamillaDSP stops first.
3. It does not switch to another sound card.

**To get the music back:**

1. Turn the amplifier down.
2. Reconnect the DAC, to the same USB port if your policy identifies it by port.
3. Run `sudo systemctl restart garage-audio-network.service`.
4. Press Play, if Spotify has not resumed already.

| Case | What happens |
|---|---|
| **DAC missing while the service starts** | It waits as `waiting_for_device` and tries again after 5, 30, 60 and 120 seconds, then every 300 seconds. Once it is up, Spotify may resume by itself, so keep the amplifier down |
| **A different device, or wrong permissions** | An error that needs you, not a wait |
| **`child_unreaped`** | A process is stuck, perhaps in the USB driver. Play is refused until it is gone; you may need to reboot |

**What software cannot prevent** is a pop at the moment of the disconnect. Secure the cable, avoid a hub, and
[turn off USB power saving for the DAC](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md#keep-the-usb-dac-awake). This behavior is
implemented and documented, but a real unplug and replug is [not yet recorded as tested](container-audio.md). All codes:
[playback faults](guides/troubleshooting.md#playback-fault-codes).

## How do I decide between 2.0, 2.1, 2.2, and active 2-way bi-amp?

**Start with 2.0 unless you have a reason not to.** You can add a sub later, if the DAC has a spare output.

| | [2.0](recipes/stereo-2.0.md) | [2.1](recipes/sub-2.1.md) | [2.2](recipes/dual-sub-2.2.md) | [Active 2-way bi-amp](recipes/bi-amp.md) |
|---|---|---|---|---|
| **Choose it if** | You want music soon, or this is your first build | You miss deep bass | Bass is uneven between several seats | You have separate access to each driver, and enjoy the work |
| **DAC outputs** | 2 | 3 | 4 | 4 |
| **Amplification** | 2 channels | 2 channels and a powered sub | 2 channels and two powered subs | 4 channels |
| **Main benefit** | Simple | Deeper bass; the mains can do less | More even bass, if placed and aligned well | Crossover, level and delay for each driver |
| **Main risk** | Low | Wrong level or phase | Two subs that cancel each other | **A wiring mistake can destroy a tweeter in a moment** |
| **Effort** | Low | Moderate | Higher | Highest |
| **Measurement mic** | Optional | Helpful | Strongly recommended | Strongly recommended |
| **Tested by the project** | Playback on real hardware | Software only | Software only | Software only |

**Decide in four steps:**

1. First build, or not sure how the speakers are wired inside? **2.0.**
2. Placement is sorted out and you still miss bass? **2.1.**
3. One sub sounds good at the bench and bad at the couch? Try [moving it](guides/room-modes-and-standing-waves-guide.md) first, then
   **2.2**.
4. You have tweeter data sheets, four amplifier channels and series capacitors? **Bi-amp**, after the
   [crossover check](guides/active-biamp-crossover-guide.md).

**Not supported:** bi-amp together with a sub, three-way active speakers, surround sound, and two zones from one DAC.
[Check your DAC](hardware-compatibility.md) before you buy: only the Behringer UMC1820 has been used on real hardware.

## Three ways people can use it

These are examples of intended use, not customer reports.

- **The weekend woodworker** has two bookshelf speakers and a boomy concrete garage. Before buying anything, they run `room-modes`
  and `treatment` on a laptop, move the speakers and hang two panels. They may never need the full stack.
- **The CamillaDSP owner** already runs an active two-way system. They keep it, and lint every new configuration, so that a lost
  minus sign or a missing high-pass is found in a file and not in a tweeter.
- **The tinkerer with a spare mini-PC** ports the stack in 2.0, connects an agent read-only, and asks why there is no sound. Only
  when that works do they add a sub and allow changes.

More: [use-case cookbook](guides/use-cases.md) and [garage build blueprints](guides/garage-build-blueprints.md).

## Your next step

| You want to | Do this |
|---|---|
| **Try it** | Run the [offline planners](guides/quickstart.md#try-the-offline-planners) with your own room |
| **Connect an agent** | Set up the [ops MCP server](guides/quickstart.md#path-2-the-ops-mcp-server-against-your-own-music-assistant-or-camilladsp) |
| **Build the full system** | Work through the [first-time setup checklist](guides/first-time-setup-checklist.md) |
| **Keep it running 24/7** | Follow the [Linux host tuning guide](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md) |
| **Help others find it** | [Star the repository](https://github.com/blankenshipz/garage-audio) |
| **Ask a question or report your hardware** | [Open an issue](https://github.com/blankenshipz/garage-audio/issues). Name the DAC, host and layout, and say what worked and what did not |
| **Improve it** | Read [CONTRIBUTING](../CONTRIBUTING.md), then [open a pull request](https://github.com/blankenshipz/garage-audio/pulls) |

**Hardware reports help most right now.** Nobody has reported a second full installation yet, so a failed attempt is useful too. Remove
serial numbers, addresses and tokens before you post. Report a vulnerability [privately](../SECURITY.md), not in an issue.
