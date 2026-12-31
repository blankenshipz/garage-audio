# Performance and hardware sizing for self-hosters

Pick a computer for garage audio, set its buffers, tune it, and know when to replace it.

> **The full stack runs on Linux x86_64 only.** A Raspberry Pi 4 or 5 **cannot run it**. A Pi suits the planners, the benchmark, a separate
> player, or a standalone CamillaDSP that you manage yourself. See [amd64 only](operations/porting.md#amd64-only).

**All CPU, RAM and disk figures here are estimates, not measurements.** So are the suggested channel counts, sample rates and buffers. This
project has not benchmarked a Pi, an N100 box or an office PC.
[Benchmarks and system sizing](BENCHMARKS_AND_SYSTEM_SIZING.md) says what was measured, and gives the sources of the vendor figures.

## Run the 10-second host sizing check

From the root of a checkout, with Python 3.9 or newer. It needs no audio hardware and plays nothing:

```sh
python3 examples/hardware-sizing-kit/sizing_check.py --list-tiers
python3 examples/hardware-sizing-kit/sizing_check.py --tier intel_n100_16gb --channels 4 --samplerate 48000
```

You get an estimate of CPU, RAM and USB bandwidth, buffer settings to try first, and a verdict: `PASS`, `WARN` or `OVERLOAD`. You name the
tier; the tool does not inspect your computer. The [sizing kit](../examples/hardware-sizing-kit/README.md) explains every option.

## Hardware tier matrix

### What each tier is for

| Tier id | Computer | Full Docker stack | Topologies (estimate) | Max suggested rate (estimate) |
|---|---|---|---|---|
| `rpi4_4gb` | Raspberry Pi 4 4GB | **No** | 2.0, 2.1, 4.2 | 48 kHz |
| `rpi5_8gb` | Raspberry Pi 5 8GB | **No** | 2.0, 2.1, 4.2, 8-ch active bi-amp | 96 kHz |
| `intel_n100_16gb` | Intel N100 Mini-PC 16GB | Possible, not tested | 2.0, 2.1, 4.2, 8-ch active bi-amp | 192 kHz |
| `x86_desktop_16gb` | x86 Quad-Core+ Host 16GB | Possible, not tested | 2.0, 2.1, 4.2, 8-ch active bi-amp | 192 kHz |

On a Pi, every topology means your own CamillaDSP. The project does not install, supervise or protect that setup.

### Topologies and the Docker stack

| Topology | DAC channels | Docker stack |
|---|---|---|
| **2.0** | 2 | Yes, layout `2.0`. The only one heard on real hardware |
| **2.1** | 3 | Yes, layout `2.1`. Not verified on real hardware |
| **4.2** | 6 | **Beyond the Docker stack** |
| **8-ch active bi-amp** | 8 | **Beyond the Docker stack** |

The Docker stack has **at most four outputs**. It also has the four-output layouts `2.2` and `bi-amp`, tested in software only. Six or eight
channels need your own CamillaDSP configuration, and then nothing enforces the tweeter high-pass and the limiter for you. Read
[speaker safety](SPEAKER_SAFETY_ARCHITECTURE.md) first.

### CamillaDSP starting values

These are for a **CamillaDSP that you configure yourself**. The Docker stack writes its own configuration, with chunks of 1024 frames at
48 kHz.

| Tier id | 44.1 / 48 kHz | 88.2 / 96 kHz | 176.4 / 192 kHz | `queuelimit` | Resampler, if you need one |
|---|---|---|---|---|---|
| `rpi4_4gb` | 1024 | 2048, above suggested rate | 4096, above suggested rate | 4 | `AsyncSinc`, `Fast` |
| `rpi5_8gb` | 1024 | 2048 | 4096, above suggested rate | 4 | `AsyncSinc`, `Balanced` |
| `intel_n100_16gb` | 1024 | 2048 | 4096 | 2 | `AsyncSinc`, `Balanced` |
| `x86_desktop_16gb` | 1024 | 2048 | 4096 | 2 | `AsyncSinc`, `Accurate` |

- The rate columns give `chunksize` in frames. Doubling it with the rate keeps each chunk near 21 ms.
- **Prefer 48 kHz.** A higher rate multiplies the DSP work, and most sources gain nothing.
- **Use a resampler only** when the input rate differs from the DAC's, or when two devices have separate clocks. The
  [sample rate advisor](sample-rate-advisor.md) helps to decide.
- For TV sound, shorter buffers can matter more. Compare them with the [pipeline budget engine](dsp-pipeline-budget-engine.md), which
  models lower chunk sizes on x86.

### RAM budget (estimates)

| Use, in MB | `rpi4_4gb` | `rpi5_8gb` | `intel_n100_16gb` | `x86_desktop_16gb` |
|---|---|---|---|---|
| Operating system | 350 | 350 | 700 | 700 |
| CamillaDSP | 64 | 64 | 64 | 64 |
| Music Assistant | Not supported | Not supported | 1024 | 1024 |
| Dashboard | Not supported | Not supported | 256 | 256 |
| Agent and MCP | Not supported | Not supported | 256 | 256 |
| **Total** | **414** | **414** | **2300** | **2300** |
| Installed | 4096 | 8192 | 16384 | 16384 |

The total is a steady state. Image builds, a large music library, the disk cache and other programs need more, which is why the advice stays
**8 GB or more** for the full stack. The agent budget assumes no language model running on this host.

### Disk budget (estimates)

| Use, in GB | Pi tiers | x86 tiers |
|---|---|---|
| Operating system | 8 | 15 |
| Images and build cache, with one older release for rollback | Not supported | 15 |
| Music Assistant data, measurements, recordings | 2 | 10 |
| Logs, with rotation | 1 | 1 |
| **Suggested disk space for all of this** | **16** | **64** |

Local music files come on top. Prefer an SSD: it tolerates vibration better than a spinning disk, and usually lasts longer than an SD card.

### USB bus guidance

| Tier id | Advice |
|---|---|
| `rpi4_4gb` | DAC alone on a USB 3 port. All USB devices share 1.2 A (vendor), so prefer a DAC with its own supply |
| `rpi5_8gb` | DAC alone on a USB 3 port. Use the 27 W supply: with another one, USB devices share 600 mA (vendor) |
| `intel_n100_16gb` | DAC straight into the computer. Disks, webcams and radios on another controller if possible |
| `x86_desktop_16gb` | A rear port on the mainboard, not a front panel or a hub |

Audio data for one direction, with 4-byte samples. This is a calculation; USB adds overhead:

| Channels | 48 kHz | 96 kHz | 192 kHz |
|---|---|---|---|
| 2 | 3.1 Mbit/s | 6.1 Mbit/s | 12.3 Mbit/s |
| 4 | 6.1 Mbit/s | 12.3 Mbit/s | 24.6 Mbit/s |
| 6 | 9.2 Mbit/s | 18.4 Mbit/s | 36.9 Mbit/s |
| 8 | 12.3 Mbit/s | 24.6 Mbit/s | 49.2 Mbit/s |

Only the 2-channel streams up to 96 kHz and the 4-channel stream at 48 kHz fit a full-speed (12 Mbit/s) USB audio stream. Everything else
needs a high-speed (480 Mbit/s) DAC. The [reason](BENCHMARKS_AND_SYSTEM_SIZING.md#usb-bandwidth-budget) is the packet size.

## Linux audio host tuning checklist

Turn the amplifier off first, change one thing at a time, and write down the old value. The commands and the way to undo each step are in
[Linux host tuning](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md).

| Do | How | Caution |
|---|---|---|
| ☐ **Give the DAC its own USB root port** | Look at `lsusb -t`. Avoid unpowered hubs. If you need a hub, use a powered one for the DAC alone | Moving the DAC [can stop playback](hardware-profiles.md#serial-number-or-usb-port) if the policy names its port |
| ☐ **Turn off USB autosuspend for the DAC** | [Check `power/control`](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md#keep-the-usb-dac-awake), and add a udev rule for that one device if it says `auto` | Do not edit the udev rule that Garage Audio installs |
| ☐ **Rotate container logs** | Set `max-size` and `max-file` in [Docker's configuration](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md#docker-logs) | Restarting Docker stops the music. Only new containers get the limit |
| ☐ **Avoid Docker prune commands** | Look with `docker system df`. Remove single images that you have identified | See the warning below |
| ☐ **Try the `performance` CPU governor** | Only if you measured dropouts. [Test it until the next reboot](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md#cpu-governor) first | More heat. Check temperatures in summer |
| ☐ **Allow real-time scheduling** | For your own player in a login session: the `audio` group and the limits below | Has no effect on services or containers |

**Never run `docker system prune`, `docker image prune` or `docker builder prune` on a shared host.** They can delete rollback images, the
build cache, and objects of other applications. The Garage Audio images are built locally and never downloaded, so a pruned image can leave
the service [unable to start](guides/deployment-and-operations.md#never-prune-a-shared-audio-host-blindly).

**Real-time limits** go into `/etc/security/limits.d/95-audio.conf`. Add the player's account to the `audio` group, and log in again:

```text
@audio   -   rtprio    90
@audio   -   memlock   524288
```

Check with `ulimit -r`. A systemd service needs `LimitRTPRIO=` instead. **Do not add real-time settings or capabilities to the Garage Audio
containers:** their Compose files are pinned, and [the start is refused](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md#docker).

## When to upgrade

Most dropouts are not a reason to buy a computer. Work from the top:

```text
Do you need the full stack (Music Assistant, dashboard, agent)?
|-- Yes, and the host is a Pi or another Arm board
|     -> Move to an x86_64 host. No tuning changes this.
`-- No, or the host is x86_64
    |
    Does the kernel log show USB resets or disconnects?
    |-- Yes -> Fix the cable, port, hub or supply. Keep the computer.
    `-- No
        |
        Do dropouts come only when the host is hot?
        |-- Yes -> Improve cooling and dust filters. Keep the computer.
        `-- No
            |
            Is the DSP load high while the music plays?
            |-- Yes -> Go to 48 kHz, use a lighter resampler, shorten FIR filters.
            |          Still high? Move up one tier.
            `-- No
                |
                Is memory short, or is the host swapping?
                |-- Yes -> Limit other programs, then add RAM.
                `-- No  -> Do not upgrade. Use the table below.
```

Do you need more than four outputs? That is a different DAC and your own CamillaDSP configuration. It is not a reason for a faster computer
by itself.

## Troubleshooting performance

| Symptom | Likely cause | Check | Fix, in this order |
|---|---|---|---|
| **Xruns**: clicks or gaps at random | USB path, or a busy host | `sudo journalctl -k -b` for USB errors; `cat /proc/pressure/cpu` | Own USB port, better cable, limit other programs, then the governor |
| **Buffer underruns** at regular intervals | Chunks too small, or two clocks that drift apart | CamillaDSP's log and buffer level | Double `chunksize`; raise `queuelimit` to 4; for two clocks use rate adjust with an async resampler |
| **CPU spikes with resampling** or a high rate | A heavy resampler profile, or 96 / 192 kHz without need | CamillaDSP's processing load; repeat the sizing check at 48000 | Run at 48 kHz, `Accurate` to `Balanced` to `Fast`, shorten FIR filters |
| **Thermal throttling** on a hot summer afternoon | Fanless case, dust, closed cabinet, or the `performance` governor | `sensors`; on a Pi `vcgencmd get_throttled`, which should print `throttled=0x0` | Clean it, move it out of the amp rack, add airflow, go back to the default governor |
| **Dropouts at night** | Backups, photo indexing or image builds | `cat /proc/pressure/io /proc/pressure/memory` | Move the job, or limit its memory and I/O |
| **Clicks when the music starts** | The DAC sleeps, or switches a relay | `power/control` of the DAC | Turn autosuspend off. A relay click is normal for some DACs |

Change `chunksize`, `queuelimit` and resampler only in a CamillaDSP of your own; the stack manages its own. Larger buffers add latency, which
you notice with TV but not with music. For heat, see the [amp rack guide](guides/amp-rack-thermal-and-power-guide.md). For everything else,
see [troubleshooting and diagnostics](TROUBLESHOOTING_AND_DIAGNOSTICS.md).

**Before you trust a host,** play music through it for an hour on a warm day, and watch its load and temperature.

## Your next step

### 1. Run the 10-second host sizing check

[Run it](#run-the-10-second-host-sizing-check) for the system you have, and for the one you want. Then try the
[benchmark](BENCHMARKS_AND_SYSTEM_SIZING.md#run-the-benchmark) on the real computer.

### 2. Pick a validated starter blueprint

"Validated" means checked by software, not heard in your garage.

| You want | Start here |
|---|---|
| The simplest system | [Stereo 2.0 recipe](recipes/stereo-2.0.md) |
| A ready CamillaDSP configuration for 2.1, 2.2 or bi-amp | [Starter kits](STARTER_KITS_GUIDE.md) |
| A shopping list and a weekend plan | [First weekend blueprints](FIRST_WEEKEND_BLUEPRINTS.md) |
| A DAC and a host | [Hardware buyer's guide](HARDWARE_BUYERS_GUIDE.md) |

### 3. Submit your verified hardware tier via PR

Every tier on this page is an estimate until somebody runs it. **Yours could be the first with real numbers.**

1. Play music for an hour. Note the computer, DAC, channels, sample rate, `chunksize`, CamillaDSP's processing load, RAM in use, temperature
   and dropouts.
2. Read [CONTRIBUTING](../CONTRIBUTING.md), and open a pull request that adds your result to this page. Say what you measured and how.
3. No time for a pull request? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the same facts.

A report of a host that did **not** work is just as useful. Remove host names, addresses and serial numbers before you post.
