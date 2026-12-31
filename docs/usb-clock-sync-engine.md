# USB clock sync engine

A USB microphone and a USB DAC, or a loopback and a USB DAC, can play well for ten minutes and then click. A little later they click
again. Often nothing is broken: two clocks run at slightly different speeds, and a buffer slowly runs full or empty. This engine works out
how soon that happens, which CamillaDSP settings prevent it, and whether the USB port has enough bandwidth and power. The code is in
`garage_audio/usb_clock_sync_engine.py` (standard library only).

It is read-only and offline: it opens no device, plays nothing and applies nothing. **It is no measurement.** It calculates from the values
you type in, so a wrong drift value gives a wrong answer.

## Why it clicks

Every free-running USB device has its own crystal. Two crystals marked 48 kHz differ by some parts per million (ppm), usually less than
100. At 48000 Hz, a difference of 62 ppm is:

```text
48000 * 62 / 1000000 = 2.976 frames per second
```

The capture side delivers 2.976 frames per second more than the DAC takes. They pile up in the buffer until it is full. With 2048 frames of
headroom that takes 2048 / 2.976 = 688 seconds, and then you hear a click. This is an **xrun**: an overrun if the buffer fills, an underrun
if it runs empty. A larger buffer only delays it.

`drift_ppm` is the capture clock relative to the playback clock: positive fills the buffer, negative drains it.

### Buffer headroom

The engine uses a model buffer of 4 × `chunksize` frames that starts at `target_level`:

| Drift | Moves towards | Headroom in frames |
| --- | --- | --- |
| Positive | Overrun | 4 × `chunksize` − `target_level` |
| Negative | Underrun | `target_level` |

Time to the xrun = headroom / drift in frames per second. The real buffer depends on the driver and its level swings by a chunk all the
time, so take the result as an order of magnitude. Without drift there is no xrun from this cause and the value is `null`.

## Clock domains

| `clock_domain` | Meaning | `enable_rate_adjust` |
| --- | --- | --- |
| `same_hardware_clock` | Inputs and outputs of one interface | `false` |
| `word_clock_synced` | Two devices locked by word clock | `false` |
| `spdif_adat_synced` | One device locked to the S/PDIF or ADAT signal of the other | `false` |
| `independent_usb_crystals` | Two USB devices, each on its own crystal | `true` |
| `alsa_loopback_software` | ALSA loopback (`snd-aloop`) into a DAC | `true` |

The ALSA loopback has no crystal. It copies samples at the pace of a kernel timer, which by default is the system timer and not the DAC,
so it drifts too. CamillaDSP can steer the loopback itself, so rate adjust works there even without a resampler. If you gave `snd-aloop`
your DAC as its `timer_source`, both sides share one clock: state `same_hardware_clock`.

Drift on devices that share a clock is a contradiction. The engine flags it as `SYNC_LOCK_SUSPECT`: check the lock light and the clock
source setting.

## Tune CamillaDSP

| Setting | Two clocks | One clock |
| --- | --- | --- |
| `enable_rate_adjust` | `true` | `false` |
| `adjust_period` | 10 s up to 50 ppm, 5 s up to 200 ppm, 3 s above | 10 s (not used) |
| `target_level` | 2 × `chunksize`, the middle of the model buffer | 1.5 × `chunksize` |
| `resampler` | `AsyncSinc`, profile `Balanced` | none |

- **Rate adjust between two USB devices needs an asynchronous resampler.** Without one, CamillaDSP has nothing to steer and the clicks stay.
- **A short `adjust_period` is not better.** The buffer level is a noisy value, and a longer period averages it.
- **Raise `target_level` if you hear underruns, and lower it for less delay.** Every 48 frames at 48 kHz add 1 ms.
- **Do not resample without need.** On one clock it costs CPU time and gains nothing.

## USB bandwidth and power

The audio payload is `(capture_channels + playback_channels) * bit_depth * samplerate_hz / 1e6` Mbps. The engine takes 300 of the 480 Mbps of
USB 2.0 as usable and warns above 80 % of that. It does not check a USB 1.1 (full speed) device, which carries far less: see the
[sample rate advisor](sample-rate-advisor.md). For a loopback, the capture channels are counted too, although they do not use the bus.

Bandwidth is seldom the problem. Sharing a hub is: a disk sends large bursts, and an audio packet that comes too late is lost. The engine
always flags `USB_HUB_CONTENTION_RISK` for a hub shared with storage.

| `usb_topology` | `port_usb_version` 2.0 | 3.0 |
| --- | --- | --- |
| `dedicated_root_port` | 500 mA | 900 mA |
| `powered_usb2_hub`, per port | 500 mA | 500 mA |
| `unpowered_usb3_hub_shared_with_storage` | 100 mA | 300 mA |

An unpowered hub has only the current of the port it is plugged into. Of 900 mA, the engine keeps 100 mA for the hub and 500 mA for the
disk, so 300 mA are left for all audio devices together. Above the budget it flags `USB_POWER_BROWNOUT_RISK`: the voltage sags, and
devices click, disconnect or restart. Give `device_ma` as the sum of the audio devices on the port.

**Avoid unpowered hubs for audio.** Plug the DAC straight into the computer, use a powered hub for the rest, and put disks on another port.

## Command line

```console
$ python3 -m garage_audio.usb_clock_sync_engine --list-presets
umik1_and_usb_dac_async_drift_tuned      USB measurement mic and USB DAC, two crystals 62 ppm apart, rate adjust tuned
loopback_to_usb_dac_no_rate_adjust_xrun  ALSA loopback into a USB DAC with rate adjust off, 45 ppm slow
shared_unpowered_hub_brownout_risk       Two bus-powered interfaces and a disk on one unpowered USB 3 hub
same_interface_synced_zero_drift         Inputs and outputs of one interface on one crystal
faulty_crystal_800ppm_hardware_fault     A failing crystal, 800 ppm fast
unsafe_drift_9000ppm                     Refused: a drift of 9000 ppm is a wrong sample rate
unsafe_limiter_positive                  Refused: a limiter above 0 dBFS protects nothing
```

A tuned microphone and DAC:

```console
$ python3 -m garage_audio.usb_clock_sync_engine --preset umik1_and_usb_dac_async_drift_tuned
OK: umik1_and_usb_dac_async_drift_tuned
Clock:   independent_usb_crystals, +62 ppm = 2.9760 frames/s
Xrun in: none with these settings, 688.2 s without rate adjust
Set:     enable_rate_adjust=true adjust_period=5 target_level=2048 resampler=AsyncSinc/Balanced
USB:     4.608 Mbps (1.5 % of usable), 300 of 500 mA, dedicated_root_port
Lint:    pass, 0 violations, 0 warnings
Flags:   none
Read-only: nothing was changed or measured. Turn the amplifier down before you change a buffer, a rate or a cable, and change one thing at a time.
```

A loopback without rate adjust:

```console
$ python3 -m garage_audio.usb_clock_sync_engine --preset loopback_to_usb_dac_no_rate_adjust_xrun
RISK: loopback_to_usb_dac_no_rate_adjust_xrun
Clock:   alsa_loopback_software, -45 ppm = 1.9845 frames/s
Xrun in: 516.0 s with these settings, 516.0 s without rate adjust
Set:     enable_rate_adjust=true adjust_period=10 target_level=2048 resampler=AsyncSinc/Balanced
USB:     5.645 Mbps (1.9 % of usable), 250 of 500 mA, dedicated_root_port
Lint:    pass, 0 violations, 0 warnings
Flags:
  [risk] RATE_ADJUST_DISABLED_ASYNC_DOMAINS: The two sides run on different clocks and nothing corrects the drift. Set enable_rate_adjust to true.
  [risk] CLOCK_DRIFT_XRUN_IMMINENT: The buffer reaches an underrun after about 516.0 s, and again and again after that.
Read-only: nothing was changed or measured. Turn the amplifier down before you change a buffer, a rate or a cable, and change one thing at a time.
```

A crowded hub:

```console
$ python3 -m garage_audio.usb_clock_sync_engine --preset shared_unpowered_hub_brownout_risk
RISK: shared_unpowered_hub_brownout_risk
Clock:   independent_usb_crystals, +35 ppm = 3.3600 frames/s
Xrun in: none with these settings, 1219.0 s without rate adjust
Set:     enable_rate_adjust=true adjust_period=10 target_level=4096 resampler=AsyncSinc/Balanced
USB:     36.864 Mbps (12.3 % of usable), 780 of 300 mA, unpowered_usb3_hub_shared_with_storage
Lint:    pass, 0 violations, 0 warnings
Flags:
  [risk] USB_HUB_CONTENTION_RISK: Storage shares the hub with the audio devices, and its bursts can delay them. Move audio to its own root port.
  [risk] USB_POWER_BROWNOUT_RISK: The devices draw 780 mA and the budget is 300 mA. Use a powered hub or the supply of the interface.
Read-only: nothing was changed or measured. Turn the amplifier down before you change a buffer, a rate or a cable, and change one thing at a time.
```

An unsafe value is refused with exit status 2:

```console
$ python3 -m garage_audio.usb_clock_sync_engine --preset unsafe_drift_9000ppm
error: drift_ppm: must be from -5000 to 5000
```

`--emit-yaml` prints only the CamillaDSP configuration with the recommended settings:

```console
$ python3 -m garage_audio.usb_clock_sync_engine --preset umik1_and_usb_dac_async_drift_tuned --emit-yaml
# Made by garage_audio.usb_clock_sync_engine. It was not applied.
# Replace both device names, and check the formats and channel counts of your devices.
# This plays the capture device. If that is a microphone, keep the amplifier off: it can howl.
# Never boost, and keep the limiter last.
---
devices:
  samplerate: 48000
  chunksize: 1024
  enable_rate_adjust: true
  adjust_period: 5.0
  target_level: 2048
  volume_limit: 0.0
  resampler: {"type": "AsyncSinc", "profile": "Balanced"}
  capture: {"type": "Alsa", "format": "S24_3_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S24_3_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  safety_cut: {"type": "Gain", "parameters": {"gain": -20.0, "inverted": false, "mute": false}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["safety_cut", "limiter"]}
```

The YAML has passed the [DSP linter](dsp-linter.md) with no violations and no warnings. It is a starting point: put in your own device
names, and add the crossover and the protection your speakers need. **It plays what it captures. With a microphone as the source, keep the
amplifier off, or it can howl.**

`--json` prints the whole report, with the lint result and the YAML. The exit status is 0 for every analysis, also with risks and faults,
and 2 for invalid or unsafe values and wrong arguments. In a script, read `status` (`OK`, `RISK` or `FAULT`) and `flags`.

### Your own values

Put them in a JSON file and give it with `--input my-setup.json`:

```json
{
  "samplerate_hz": 48000,
  "clock_domain": "independent_usb_crystals",
  "drift_ppm": 62,
  "enable_rate_adjust": false,
  "chunksize": 1024,
  "capture_channels": 2,
  "playback_channels": 2,
  "bit_depth": 24,
  "usb_topology": "dedicated_root_port",
  "device_ma": 300
}
```

These fields are required. Optional are `target_level` (default: `chunksize`), `adjust_period` (10), `resampler` (`AsyncSinc` with rate
adjust, otherwise `null`), `port_usb_version` (`"3.0"` for the unpowered hub, otherwise `"2.0"`), `gain_db` (0) and `limiter_dbfs` (-1).

## Flags

| Flag | Meaning |
| --- | --- |
| `RATE_ADJUST_DISABLED_ASYNC_DOMAINS` | Two clocks and rate adjust is off |
| `RATE_ADJUST_WITHOUT_ASYNC_RESAMPLER` | Two USB clocks and rate adjust has nothing to steer |
| `CLOCK_DRIFT_XRUN_IMMINENT` | Uncorrected drift causes an xrun within an hour |
| `EXCESSIVE_DRIFT_HARDWARE_FAULT` | More than 500 ppm: a wrong rate setting or a failing device |
| `SYNC_LOCK_SUSPECT` | Drift between devices that should share a clock |
| `SAME_CLOCK_UNNECESSARY_RESAMPLING` | A hint: one clock, and rate adjust or a resampler is on |
| `USB_HUB_CONTENTION_RISK` | Storage on the same hub, or too much audio for the bus |
| `USB_POWER_BROWNOUT_RISK` | The devices draw more than the port gives |

## Safety bounds

Anything outside these is refused, from Python with `UsbClockSyncError`:

| Value | Allowed |
| --- | --- |
| `samplerate_hz` | 44100, 48000, 88200, 96000, 176400, 192000 |
| `capture_channels`, `playback_channels` | 1 to 32 |
| `bit_depth` | 16, 24, 32 |
| `chunksize` | A power of two from 64 to 16384 |
| `target_level` | 0 to 4 × `chunksize` |
| `adjust_period` | Above 0, up to 3600 s |
| `drift_ppm` | -5000 to 5000 |
| `device_ma` | 0 to 3000 |
| `gain_db` | -150 to 0: never a boost |
| `limiter_dbfs` | -12.0 to -0.1 |

Unknown fields, unknown names, and numbers that are not finite are refused as well.

## Related

- [Sample rate advisor](sample-rate-advisor.md): conversions, formats and USB audio classes
- [Latency and codec advisor](latency-codec-advisor.md): what a larger buffer costs in delay
- [DSP pipeline budget engine](dsp-pipeline-budget-engine.md): CPU time for a resampler
- [DSP linter](dsp-linter.md): check a configuration before any sound
- [Power and grounding advisor](power-grounding-advisor.md): hum and supply problems
- [Linux host hardening and audio tuning](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md)
- [Troubleshooting and diagnostics](TROUBLESHOOTING_AND_DIAGNOSTICS.md)
