# DAC clock and buffer engine

The music stops for a blink, twice an evening, and no log says why. The TV talks before its lips move. A sound card with eight outputs plays two and
crackles on the rest. Somebody trips over the USB cable, and the full-range signal comes out of another output, at full level. None of this is a
matter of taste or of better speakers. It is arithmetic on a handful of numbers in the `devices` section of CamillaDSP, and it can be done
**before anything plays**.

This engine does that arithmetic for one chain of input, CamillaDSP and USB DAC. It audits the clocks, buffers, USB bandwidth and latency, it
tunes the settings, and it writes a complete CamillaDSP configuration that has already passed the [DSP linter](dsp-linter.md). The code is in
`garage_audio/dac_clock_buffer_engine.py` (standard library only) and is used as a [command](#the-30-second-loop) or [from Python](#from-python).

| What breaks | What you hear | What the engine says |
|---|---|---|
| The DAC runs dry (an xrun) | Clicks and short gaps, mostly when the host is busy | `XRUN_RISK_HIGH`, `XRUN_MARGIN_LOW` |
| Two clocks drift apart | One dropout every few minutes or hours, for ever | `ASRC_RATE_MISMATCH` |
| A USB 1.1 bus is full | Crackling, or a device that does not open at all | `USB_BANDWIDTH_EXCEEDED` |
| The buffers are too long for a film | Lips and voices do not fit | `LIPSYNC_LATENCY_WARN`, `LIPSYNC_LATENCY_EXCEEDED` |
| Playback moves to another output when the DAC is lost | Sound without crossover and limiter, where nobody expects it | `UNSAFE_DAC_FALLBACK_FORBIDDEN` |

It is read-only: it opens no audio device, does not use the network, plays nothing and applies nothing. It only reads the one JSON file that you
give it. Reports of `audit`, `tune` and `emit-yaml` are marked `"applied": false` and `"live_sound_changed": false`.

**It is a calculation from the values you type in, not a measurement.** Read the [limits of the model](#limits-of-the-model) too.

## The 30-second loop

You need a checkout and Python, and no sound card. Run every command from the root of the checkout. All outputs on this page are complete and
unchanged, and a test compares them with the engine.

1. **Audit** the preset that is closest to your rig, or [your own values](#your-own-rig).
2. **Tune** it.
3. **Emit** the configuration, read it, and only then go near an amplifier.

### Pick a preset

```sh
python3 -m garage_audio.dac_clock_buffer_engine presets; echo "exit $?"
```

```text
Presets:
  umc1820_2_1_48k                2.1 on a UMC1820 at 48 kHz, line input and output on the same interface
  umc1820_biamp_96k              active two-way speakers on a UMC1820 at 96 kHz
  motu_ultralite_mk5_8ch         four stereo pairs on a MOTU UltraLite mk5 at 96 kHz
  focusrite_18i20_workshop       workshop 2.1 on a Focusrite 18i20 at 48 kHz, played through the ALSA loopback
  rpi4_usb1_stereo_48k           stereo on a USB 1.1 sound card at a Raspberry Pi 4
  rpi3_spdif_44k1_to_48k         S/PDIF input with a clock of its own at 44.1 kHz, resampled to 48 kHz on a Raspberry Pi 3
  n100_low_latency_tv            TV sound with a budget of 45 ms, optical input with a clock of its own
  usb1_bandwidth_overload_fail   UNSAFE example: 2 in and 8 out with 24 bits over USB 1.1
  unsafe_fallback_fail           UNSAFE example: a service that restarts on the HDMI output when the DAC is unplugged
exit 0
```

### Audit: a UMC1820 2.1 rig, PASS

```sh
python3 -m garage_audio.dac_clock_buffer_engine audit --preset umc1820_2_1_48k; echo "exit $?"
```

```text
DAC clock and buffers: PASS (umc1820_2_1_48k)
  Chain     rpi4, usb2_high_speed, 18 in at 48000 Hz, 20 out at 48000 Hz, 32 bit
  Buffers   chunksize 1024, queuelimit 4, target_level 1024, resampler None
  Stage                       ms      samples
  capture_alsa            42.667       2048.0
  usb_polling              0.125          6.0
  resampler                0.000          0.0
  camilladsp_queue       170.667       8192.0
  target_level_excess      0.000          0.0
  dsp_filters              7.544        362.1
  alignment_delay          2.500        120.0
  playback_alsa           64.000       3072.0
  total, buffers full    287.503      13800.1
  steady state            74.169
  Margin    40.87 ms before an xrun, 4 ms wanted
  USB       58.368 of 300 Mbit/s usable (19.5 %)
  CPU       99.2 % headroom (estimate); 44100: 99 %, 48000: 99 %, 88200: 99 %, 96000: 98 %, 192000: 97 %
Checks:
  [PASS] CLOCK_OK: Shared clocks, 48000 Hz to 48000 Hz, resampler None.
  [PASS] XRUN_MARGIN_OK: A chunk may come 40.87 ms late.
  [PASS] BUFFER_SHAPE_OK: A chunk is 1 playback periods.
  [PASS] USB_BANDWIDTH_OK: usb2_high_speed: 58.368 Mbit/s, 19.5 % of the usable 300 Mbit/s, in packets of 480 of 3072 bytes.
  [PASS] SAFETY_BOUNDS_OK: Losing the DAC stops playback, EQ only cuts, and limiter, delays and play cap are within their bounds.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the amplifier down before you change a clock, a rate or a buffer, and listen for dropouts.
exit 0
```

- **total, buffers full** is the [upper bound](#latency) of the delay, and what a latency budget is compared with. **steady state** is what to expect while
  it plays well.
- **Margin** is how late a chunk may come before the DAC runs dry. It is the number that decides about dropouts.
- **USB** adds up both directions. **CPU** is a rough estimate for one core, also at the other rates.

### Tune: TV sound on an N100

```sh
python3 -m garage_audio.dac_clock_buffer_engine tune --preset n100_low_latency_tv; echo "exit $?"
```

```text
Tuned settings: PASS (n100_low_latency_tv), before PASS
devices:
  samplerate: 48000
  chunksize: 128
  queuelimit: 3
  target_level: 256
  adjust_period: 5.0
  enable_rate_adjust: true
  resampler:
    type: AsyncSinc
    profile: Fast
  capture_samplerate: 48000
ALSA periods: capture 2 x 128, playback 4 x 128 frames
Latency: 36.12 -> 33.46 ms; xrun margin: 9.88 -> 7.23 ms
Changes: chunksize, queuelimit, capture_periods, playback_period_frames, playback_periods
Checks:
  [PASS] CLOCK_OK: Independent clocks, 48000 Hz to 48000 Hz, resampler Fast.
  [PASS] XRUN_MARGIN_OK: A chunk may come 7.23 ms late.
  [PASS] BUFFER_SHAPE_OK: A chunk is 1 playback periods.
  [PASS] USB_BANDWIDTH_OK: usb2_high_speed: 4.608 Mbit/s, 1.5 % of the usable 300 Mbit/s, in packets of 36 of 3072 bytes.
  [PASS] LIPSYNC_LATENCY_OK: 33.46 ms is within the budget of 45 ms.
  [PASS] SAFETY_BOUNDS_OK: Losing the DAC stops playback, EQ only cuts, and limiter, delays and play cap are within their bounds.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the amplifier down before you change a clock, a rate or a buffer, and listen for dropouts.
exit 0
```

The preset already passes. The tuner still finds a shorter chain, and pays for it with some margin that this host does not need. `tune` never changes
what is a matter of safety: a missing limiter or a forbidden fallback stays a `FAIL` until you repair it yourself.

### Emit: a configuration that passed

```sh
python3 -m garage_audio.dac_clock_buffer_engine emit-yaml --preset umc1820_2_1_48k --tuned; echo "exit $?"
```

```yaml
# CamillaDSP configuration for umc1820_2_1_48k, tuned. Not applied: check it before you load it.
# Replace both device placeholders. Turn the amplifiers down for the first start.
# ALSA periods in this calculation: capture 2 x 512, playback 3 x 512 frames.
# CamillaDSP chooses its ALSA periods itself: compare hw_params and audit again.
# The service needs Restart=no and no fallback output: losing the DAC stops playback.
# Play cap: 240 minutes, kept outside of CamillaDSP.
devices:
  samplerate: 48000
  chunksize: 512
  queuelimit: 4
  target_level: 512
  adjust_period: 10.0
  enable_rate_adjust: false
  resampler: null
  volume_limit: 0.0
  capture:
    type: Alsa
    format: S32_LE
    channels: 18
    device: "hw:CAPTURE_PLACEHOLDER"
  playback:
    type: Alsa
    format: S32_LE
    channels: 20
    device: "hw:PLAYBACK_PLACEHOLDER"
filters:
  eq_1:
    type: Biquad
    parameters:
      type: Peaking
      freq: 63.0
      q: 4.0
      gain: -4.0
  crossover_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 80.0
      order: 4
  crossover_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 80.0
      order: 4
  delay_main_left:
    type: Delay
    parameters:
      delay: 2.5
      unit: ms
      subsample: false
  delay_main_right:
    type: Delay
    parameters:
      delay: 2.5
      unit: ms
      subsample: false
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
mixers:
  route:
    channels:
      in: 18
      out: 20
    labels: [main_left, main_right, sub, unused_3, unused_4, unused_5, unused_6, unused_7, unused_8, unused_9, unused_10, unused_11, unused_12, unused_13, unused_14, unused_15, unused_16, unused_17, unused_18, unused_19]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: -6.03
          - channel: 1
            gain: -6.03
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [eq_1]
  - type: Mixer
    name: route
  - type: Filter
    channels: [0]
    names: [crossover_highpass, delay_main_left]
  - type: Filter
    channels: [1]
    names: [crossover_highpass, delay_main_right]
  - type: Filter
    channels: [2]
    names: [crossover_lowpass]
  - type: Filter
    channels: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19]
    names: [output_limiter]
exit 0
```

The `exit 0` at the end comes from the `echo` and is not part of the configuration. If anything fails, the output has only comments and the exit status is 1,
so there is nothing in the file that CamillaDSP could load.

To check the configuration a second time, with the linter as a program of its own:

```sh
python3 -m garage_audio.dac_clock_buffer_engine emit-yaml --preset umc1820_2_1_48k --tuned --json > candidate.json
python3 -m garage_audio.cli lint-dsp check candidate.json
```

For a bi-amp chain, name the tweeters: `--speaker-mode biamp --tweeter-channel tweeter_left --tweeter-channel tweeter_right`. `emit-yaml` does the
same by itself.

**Before the first sound:** replace both device placeholders, turn the amplifiers all the way down, and follow the
[commissioning runbook](guides/commissioning-runbook.md).

## Your own rig

State what you have. Save this as `my-rig.json` and change it:

```json
{
  "description": "UMC1820 2.1 with the ALSA periods that hw_params shows",
  "host_cpu": "rpi4",
  "usb_mode": "usb2_high_speed",
  "samplerate": 48000,
  "capture_channels": 18,
  "playback_channels": 20,
  "bit_depth": 32,
  "chunksize": 1024,
  "capture_periods": 8,
  "capture_period_frames": 512,
  "playback_periods": 8,
  "playback_period_frames": 512,
  "layout": "2.1",
  "crossover_hz": 80.0,
  "output_delays_ms": [2.5, 2.5, 0.0],
  "limiter_dbfs": -1.0
}
```

```sh
python3 -m garage_audio.dac_clock_buffer_engine audit --input - < my-rig.json; echo "exit $?"
```

```text
DAC clock and buffers: PASS
  Chain     rpi4, usb2_high_speed, 18 in at 48000 Hz, 20 out at 48000 Hz, 32 bit
  Buffers   chunksize 1024, queuelimit 4, target_level 1024, resampler None
  Stage                       ms      samples
  capture_alsa            85.333       4096.0
  usb_polling              0.125          6.0
  resampler                0.000          0.0
  camilladsp_queue       170.667       8192.0
  target_level_excess      0.000          0.0
  dsp_filters              6.620        317.8
  alignment_delay          2.500        120.0
  playback_alsa           85.333       4096.0
  total, buffers full    350.578      16827.8
  steady state            62.578
  Margin    62.22 ms before an xrun, 4 ms wanted
  USB       58.368 of 300 Mbit/s usable (19.5 %)
  CPU       99.3 % headroom (estimate); 44100: 99 %, 48000: 99 %, 88200: 99 %, 96000: 99 %, 192000: 97 %
Checks:
  [PASS] CLOCK_OK: Shared clocks, 48000 Hz to 48000 Hz, resampler None.
  [PASS] XRUN_MARGIN_OK: A chunk may come 62.22 ms late.
  [PASS] BUFFER_SHAPE_OK: A chunk is 2 playback periods.
  [PASS] USB_BANDWIDTH_OK: usb2_high_speed: 58.368 Mbit/s, 19.5 % of the usable 300 Mbit/s, in packets of 480 of 3072 bytes.
  [PASS] SAFETY_BOUNDS_OK: Losing the DAC stops playback, EQ only cuts, and limiter, delays and play cap are within their bounds.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the amplifier down before you change a clock, a rate or a buffer, and listen for dropouts.
exit 0
```

`--input my-rig.json` does the same. [All fields](#profile-fields) are listed below.

This is the UMC1820 from above without its EQ filter, and with the ALSA periods that CamillaDSP 4.1 really asks for instead of those of the preset. The periods give
more margin and a longer upper bound. **So look them up while it plays:**

```sh
cat /proc/asound/card*/pcm*p/sub*/hw_params   # playback; pcm*c is capture
```

`period_size` goes into `playback_period_frames`, and `buffer_size` divided by `period_size` into `playback_periods`. See
[ALSA periods](#alsa-periods-and-hw_params).

## Real rigs

The channel counts and formats of the presets are illustrative. State those of your device.

| Preset | Audit | Upper bound | Steady state | Margin | USB | Tuned |
|---|---|---|---|---|---|---|
| `umc1820_2_1_48k` | PASS | 287.5 ms | 74.2 ms | 40.9 ms | 19.5 % | PASS, 148.8 ms |
| `umc1820_biamp_96k` | PASS | 256.5 ms | 64.5 ms | 20.3 ms | 16.4 % | PASS, 75.2 ms |
| `motu_ultralite_mk5_8ch` | PASS | 138.8 ms | 32.1 ms | 20.6 ms | 12.3 % | PASS, 74.8 ms |
| `focusrite_18i20_workshop` | PASS | 263.2 ms | 92.6 ms | 20.8 ms | 10.2 % | PASS, 81.9 ms |
| `rpi4_usb1_stereo_48k` | PASS | 278.3 ms | 65.0 ms | 40.1 ms | 54.2 % | PASS, 139.7 ms |
| `rpi3_spdif_44k1_to_48k` | PASS | 271.8 ms | 77.9 ms | 35.5 ms | 1.5 % | PASS, 283.4 ms |
| `n100_low_latency_tv` | PASS | 36.1 ms | 14.8 ms | 9.9 ms | 1.5 % | PASS, 33.5 ms |
| `usb1_bandwidth_overload_fail` | FAIL | 278.3 ms | 65.0 ms | 40.1 ms | 135.5 % | FAIL, 139.7 ms |
| `unsafe_fallback_fail` | FAIL | 284.1 ms | 70.7 ms | 40.9 ms | 2.3 % | FAIL, 145.4 ms |

### Workshop 2.1 on a Behringer UMC1820

`umc1820_2_1_48k`: a Raspberry Pi 4, line input and outputs on the same interface, two mains and a subwoofer crossed at 80 Hz. Input and output share one
clock, so there is no resampler and no rate adjust to get wrong. All 18 inputs and 20 outputs together take a fifth of the bus. The mains wait 2.5 ms for the
subwoofer. For music 74 ms do not matter; for a film, tune it with a budget.

### Active bi-amp on a UMC1820 at 96 kHz

`umc1820_biamp_96k`: a Raspberry Pi 5 with a crossover at 2 kHz, woofers on the outputs 0 and 1, and tweeters on 2 and 3. Twice the rate halves the time of
every buffer, so a chunk of 2048 lasts as long here as 1024 at 48 kHz. Take care when you copy settings between rates. The emitted configuration is
linted with the tweeters named, so a missing high-pass is refused. That does not replace the protection of the tweeter in hardware: read the
[active bi-amp crossover guide](guides/active-biamp-crossover-guide.md) before you connect one.

### Several zones on a MOTU UltraLite-mk5

`motu_ultralite_mk5_8ch`: an Intel N100 that feeds the same stereo signal to four pairs of outputs at 96 kHz. All pairs come from one DAC with one clock, so they
stay together. Every output has its limiter. Delays per zone go into `output_delays_ms`, at most 20 ms each.

### Streaming workshop on a Focusrite Scarlett 18i20

`focusrite_18i20_workshop`: a desktop PC whose player writes into the ALSA loopback. The loopback has a clock of its own, but CamillaDSP can tune it. So
`enable_rate_adjust` is on with `capture_clock_tunable`, and **no resampler is needed**. The loopback is not on the USB bus either: `capture_on_usb` is false.

### A simple USB 1.1 stereo card on a Raspberry Pi 4

`rpi4_usb1_stereo_48k`: two channels in and two out with 24 bits take 54 % of what USB 1.1 can carry. That is fine, and it is also nearly the end: see the next
failure. The bus is polled once per 1 ms and not every 0.125 ms, which costs 0.875 ms of margin.

### TV and AirPlay on an Intel N100

`n100_low_latency_tv`: optical input from the TV with a budget of 45 ms. The TV has its own clock, which cannot be tuned, so an asynchronous resampler has to
follow it. `Fast` costs 1.3 ms of delay. Small chunks and `queuelimit` 1 keep the upper bound at 36 ms.

The budget is only for this chain. What AirPlay, Bluetooth or the picture processing of the TV add comes on top, and AirPlay alone can be far more than the
whole budget. Its player has to make up for it. The [latency and codec advisor](latency-codec-advisor.md) adds up the way from the source.

### S/PDIF at 44.1 kHz on a Raspberry Pi 3

`rpi3_spdif_44k1_to_48k`: the input dictates 44.1 kHz and its own clock, and the DAC runs at 48 kHz. The resampler does both jobs. Here the tuner accepts a slightly
longer upper bound, because no budget was stated: it lines the capture periods up with the chunk instead.

## Two real failures

### USB 1.1 with too many channels: FAIL

```sh
python3 -m garage_audio.dac_clock_buffer_engine audit --preset usb1_bandwidth_overload_fail; echo "exit $?"
```

```text
DAC clock and buffers: FAIL (usb1_bandwidth_overload_fail)
  Chain     rpi4, usb1_full_speed, 2 in at 48000 Hz, 8 out at 48000 Hz, 24 bit
  Buffers   chunksize 1024, queuelimit 4, target_level 1024, resampler None
  Stage                       ms      samples
  capture_alsa            42.667       2048.0
  usb_polling              1.000         48.0
  resampler                0.000          0.0
  camilladsp_queue       170.667       8192.0
  target_level_excess      0.000          0.0
  dsp_filters              0.000          0.0
  alignment_delay          0.000          0.0
  playback_alsa           64.000       3072.0
  total, buffers full    278.333      13360.0
  steady state            65.000
  Margin    40.08 ms before an xrun, 4 ms wanted
  USB       11.520 of 8.5 Mbit/s usable (135.5 %)
  CPU       99.6 % headroom (estimate); 44100: 100 %, 48000: 100 %, 88200: 99 %, 96000: 99 %, 192000: 98 %
Checks:
  [PASS] CLOCK_OK: Shared clocks, 48000 Hz to 48000 Hz, resampler None.
  [PASS] XRUN_MARGIN_OK: A chunk may come 40.08 ms late.
  [PASS] BUFFER_SHAPE_OK: A chunk is 1 playback periods.
  [FAIL] USB_BANDWIDTH_EXCEEDED: usb1_full_speed cannot carry this: 11.520 Mbit/s, 135.5 % of the usable 8.5 Mbit/s, in packets of 1152 of 1023 bytes.
  [PASS] SAFETY_BOUNDS_OK: Losing the DAC stops playback, EQ only cuts, and limiter, delays and play cap are within their bounds.
Recommendations:
  - Use fewer channels, a lower samplerate, a smaller bit depth or a USB 2.0 High-Speed interface.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the amplifier down before you change a clock, a rate or a buffer, and listen for dropouts.
exit 1
```

Buffers, clocks and load are all fine, and still this cannot work: 8 channels with 24 bits at 48 kHz are 1152 bytes in every frame of 1 ms, and a USB 1.1 packet
ends at 1023. **No buffer setting repairs a full bus.** `tune` says so too, and ends with 1. What helps:

- A USB 2.0 High-Speed interface. This is the real answer for more than a few channels.
- Fewer channels: 2 in and 2 out fit.
- 16 instead of 24 bits, which gives 7.68 Mbit/s here. That is 90 % of the bus, and a `WARN`.

Look for a hub or a cable that brings a fast interface down to Full Speed, too: `lsusb -t` shows `12M` or `480M`.

### Playback that moves to HDMI: FAIL

```sh
python3 -m garage_audio.dac_clock_buffer_engine audit --preset unsafe_fallback_fail; echo "exit $?"
```

```text
DAC clock and buffers: FAIL (unsafe_fallback_fail)
  Chain     rpi4, usb2_high_speed, 2 in at 48000 Hz, 4 out at 48000 Hz, 24 bit
  Buffers   chunksize 1024, queuelimit 4, target_level 1024, resampler None
  Stage                       ms      samples
  capture_alsa            42.667       2048.0
  usb_polling              0.125          6.0
  resampler                0.000          0.0
  camilladsp_queue       170.667       8192.0
  target_level_excess      0.000          0.0
  dsp_filters              6.620        317.8
  alignment_delay          0.000          0.0
  playback_alsa           64.000       3072.0
  total, buffers full    284.078      13635.8
  steady state            70.745
  Margin    40.93 ms before an xrun, 4 ms wanted
  USB       6.912 of 300 Mbit/s usable (2.3 %)
  CPU       99.5 % headroom (estimate); 44100: 100 %, 48000: 99 %, 88200: 99 %, 96000: 99 %, 192000: 98 %
Checks:
  [PASS] CLOCK_OK: Shared clocks, 48000 Hz to 48000 Hz, resampler None.
  [PASS] XRUN_MARGIN_OK: A chunk may come 40.93 ms late.
  [PASS] BUFFER_SHAPE_OK: A chunk is 1 playback periods.
  [PASS] USB_BANDWIDTH_OK: usb2_high_speed: 6.912 Mbit/s, 2.3 % of the usable 300 Mbit/s, in packets of 72 of 3072 bytes.
  [FAIL] UNSAFE_DAC_FALLBACK_FORBIDDEN: The restart policy is 'always': a service that restarts after the DAC is lost can come up on another output.
  [FAIL] UNSAFE_DAC_FALLBACK_FORBIDDEN: Playback would move to 'hdmi' when the DAC is lost: an output without calibration, crossover or limiter.
Recommendations:
  - Set Restart=no and let a person look.
  - Set fallback_output to none. Losing the DAC has to stop playback for good.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the amplifier down before you change a clock, a rate or a buffer, and listen for dropouts.
exit 1
```

It looks like a comfort: the DAC is gone, so play somewhere else. But the other output has a different channel order, no crossover, no limiter and another
level. A tweeter can get the bass, and an amplifier the full scale. **When the DAC is lost, playback stops and stays stopped, until a person has looked.**

## Latency

All stages are one way. `total_ms` is the sum with every buffer full. It is the **upper bound**, and the budget is compared with it.

| Stage | Formula | Notes |
|---|---|---|
| `capture_alsa` | `capture_periods` × `capture_period_frames` / `capture_samplerate` | At the rate of the capture |
| `usb_polling` | 1 ms for USB 1.1, 0.125 ms for USB 2.0 | Frame at Full Speed, microframe at High Speed |
| `resampler` | Half the kernel / `capture_samplerate` | See the table below. An estimate |
| `camilladsp_queue` | 2 × `chunksize` × `queuelimit` / `samplerate` | One queue before and one after the processing, each up to `queuelimit` chunks |
| `target_level_excess` | max(0, `target_level` - `chunksize` × `queuelimit`) / `samplerate` | Normally 0, see below |
| `dsp_filters` | Group delay of the slowest output / `samplerate` | IIR and FIR, see below |
| `alignment_delay` | The largest of `output_delays_ms` | |
| `playback_alsa` | `playback_periods` × `playback_period_frames` / `samplerate` | |

**`steady_state_ms`** is what to expect while it plays well: one capture period, one chunk, the target level, and the stages `usb_polling`, `resampler`,
`dsp_filters` and `alignment_delay`. The queues are then nearly empty. The two numbers lie far apart, and both are right: plan a film with the upper bound,
and expect to hear the steady state.

**`target_level` is a fill level and not one more buffer.** It says how many frames should be left on the playback side when the next chunk arrives, so it lies
inside buffers that are already counted. It raises the steady state but not the upper bound. The engine wants it from `chunksize` to `chunksize` × `queuelimit`,
which is stricter than CamillaDSP.

| Resampler | Delay | Typical use |
|---|---|---|
| `None` | 0 | One clock, one rate |
| `Synchronous` | Half a block of about half a chunk, at the playback rate | One clock, two rates |
| `AsyncPoly` (cubic) | 2 capture frames | Little CPU, lower quality |
| `VeryFast` | 32 capture frames | Two clocks, weak host |
| `Fast` | 64 capture frames, 1.33 ms at 48 kHz | Two clocks, short delay |
| `Balanced` | 96 capture frames, 2 ms at 48 kHz | Two clocks, the usual choice |
| `Accurate` | 128 capture frames, 2.67 ms at 48 kHz | Two clocks, strong host |

`VeryFast` to `Accurate` are profiles of `AsyncSinc`.

**IIR filters** (EQ and crossover) delay differently at every frequency. The engine calculates the group delay from the coefficients, in the middle of the pass band of each
output, and takes the slowest one: an 80 Hz Linkwitz-Riley low-pass costs 6.6 ms, and that is why subwoofers come late. **A linear-phase FIR filter** costs (`fir_taps` - 1) / 2
frames at every frequency: 4097 taps are 42.7 ms at 48 kHz. See the [group delay advisor](group-delay-advisor.md).

### Xrun margin

Margin = playback buffer - one chunk - processing time of a chunk - scheduling jitter of the host - USB interval.

At 0 or below it fails. Below the margin wanted for the host it warns. The numbers of the hosts are illustrative:

| `host_cpu` | Jitter | Margin wanted | Smallest chunk at 48 kHz |
|---|---|---|---|
| `rpi3` | 3.0 ms | 5 ms | 512 |
| `rpi4` | 1.5 ms | 4 ms | 256 |
| `rpi5` | 0.8 ms | 3 ms | 128 |
| `n100` | 0.6 ms | 2 ms | 128 |
| `x86_desktop` | 0.4 ms | 2 ms | 64 |

The smallest chunk grows with the rate, by half with `Balanced`, and to the double with `Accurate`.

### ALSA periods and hw_params

CamillaDSP has no setting for the ALSA periods. Version 4.1 asks for a buffer of 3 chunks, or 4 of the smallest periods of the device if that is more, rounded up to a
power of two, and for periods of an eighth of that buffer. With a resampler, the capture side counts the chunk at the capture rate. The driver may answer with something else.

| `chunksize` | Buffer asked for | Periods |
|---|---|---|
| 256 | 1024 | 8 x 128 |
| 512 | 2048 | 8 x 256 |
| 1024 | 4096 | 8 x 512 |
| 2048 | 8192 | 8 x 1024 |

So the periods in `tune` are an assumption for the calculation and not a setting to type in. Set the `devices` values, start quietly, read `hw_params`, and
audit once more with what is really there.

### USB bandwidth

Payload = capture channels × bits × capture rate + playback channels × bits × playback rate.

| `usb_mode` | Raw | Usable | Largest packet per direction | Interval |
|---|---|---|---|---|
| `usb1_full_speed` | 12 Mbit/s | 8.5 Mbit/s | 1023 bytes per frame | 1 ms |
| `usb2_high_speed` | 480 Mbit/s | 300 Mbit/s | 3072 bytes per microframe | 0.125 ms |

Above 80 % of the payload or of the packet it warns, and above 100 % it fails. The [sample rate advisor](sample-rate-advisor.md#usb-bandwidth) uses the same limits.

## Codes and what to do

| Code | Severity | When | What to do |
|---|---|---|---|
| `XRUN_RISK_HIGH` | FAIL | Margin at or below 0, chunk too small for host, rate and resampler, load from 80 %, a single ALSA period, or `target_level` out of its range | Run `tune`. More playback periods, a larger chunk, a lighter resampler or a lower rate |
| `XRUN_MARGIN_LOW` | WARN | Margin below the one wanted, or a capture buffer below one chunk | More periods. A playback buffer of at least two chunks |
| `CPU_HEADROOM_LOW` | WARN | Estimated load from 50 % of a core | A lighter resampler, fewer taps, a lower rate |
| `ASRC_RATE_MISMATCH` | FAIL | Two rates without a resampler, or two clocks that nothing keeps together | Two rates: a resampler. Two clocks: `enable_rate_adjust` with an asynchronous resampler, or a capture clock that can be tuned |
| `RATE_ADJUST_NEEDLESS` | WARN | Rate adjust with one shared clock | Switch it off |
| `NON_POWER_OF_TWO_CHUNKSIZE` | WARN | A `chunksize` like 1000 | Take the power of two that the report names |
| `PERIOD_RATIO_WARN` | WARN | A chunk is no whole number of playback periods | A period that divides the chunk |
| `USB_BANDWIDTH_EXCEEDED` | FAIL | More than the bus or a packet can carry | Fewer channels, fewer bits, a lower rate, or a USB 2.0 interface. Not a buffer |
| `USB_BANDWIDTH_HIGH` | WARN | Above 80 % | The same, and nothing else on that bus |
| `LIPSYNC_LATENCY_EXCEEDED` | FAIL | Upper bound above the budget | `tune --latency-budget-ms`. A delay cannot make sound earlier |
| `LIPSYNC_LATENCY_WARN` | WARN | Above 85 % of the budget | The same, or a budget that is honest |
| `UNSAFE_DAC_FALLBACK_FORBIDDEN` | FAIL | A `restart_policy` other than `no`, or any `fallback_output` | `Restart=no`, no fallback, and a person who looks |
| `EQ_BOOST_FORBIDDEN` | FAIL | A gain above 0 dB, or a cutting shelf with a Q above 0.7071, which boosts next to its corner | Cut the rest instead |
| `LIMITER_MISSING` | FAIL | No `limiter_dbfs` | Set it. There is no default |
| `LIMITER_OUT_OF_BOUNDS` | FAIL | Outside -12.0 to -0.1 dBFS | See the [limiter advisor](limiter-advisor.md) |
| `DELAY_OUT_OF_BOUNDS` | FAIL | Outside 0 to 20 ms | Delay the other outputs instead of a negative delay |
| `PLAY_CAP_OUT_OF_BOUNDS` | FAIL | Not above 0 and up to 240 min | 240 or less |

What is in order gets a `PASS`: `CLOCK_OK`, `XRUN_MARGIN_OK`, `BUFFER_SHAPE_OK`, `USB_BANDWIDTH_OK`, `LIPSYNC_LATENCY_OK` and `SAFETY_BOUNDS_OK`. Without a budget, lip-sync is not
judged and not mentioned. The status of a report is its worst finding.

## Safety bounds

None of these can be switched off. A value beyond a bound is a `FAIL` and never quietly corrected, and `emit-yaml` then writes no configuration.

| Bound | Limit | Why |
|---|---|---|
| **Losing the DAC is terminal** | `Restart=no`, no fallback output | Another output has no crossover, limiter or calibration |
| **EQ only cuts** | At most 0.0 dB, at every filter | A boost takes headroom and drives amplifier and driver harder |
| **Limiter on every output** | -12.0 to -0.1 dBFS | The last stage in the pipeline, on unused outputs too |
| **Delays** | 0.0 to 20.0 ms | A negative delay does not exist, and a long one is a typing error |
| **Play cap** | At most 240 min | Kept outside of CamillaDSP. Here it is only checked as a number |
| **Volume** | `volume_limit: 0.0` in the configuration | CamillaDSP allows up to +50 dB without it |
| **Numbers are numbers** | NaN, infinities, `true` and `false`, and texts are refused | Exit status 2 |
| **Input** | 256 KiB, 20 levels deep, no field twice, no unknown field | A misspelled field could otherwise hide a missing limiter |

These are rules of the whole project: see [safety invariants](guides/safety-invariants.md). **The engine checks what you state.** It does not look at your service: whether
the unit file really has `Restart=no` is for you to check.

## Command line

| Command | What it does | Flags |
|---|---|---|
| `audit` | Judges a chain | `--preset NAME`, `--input PATH` or `--all`; `--json` |
| `tune` | Finds settings, with the audit before and after | The same, and `--latency-budget-ms MS` |
| `emit-yaml` | Writes a whole configuration, or refuses | `--preset NAME` or `--input PATH`; `--tuned`, `--json` |
| `presets` | Lists the presets | `--json` for their values |

Give exactly one of `--preset`, `--input` and `--all`. `--input -` reads the standard input. `--latency-budget-ms` replaces the budget of the profile. For `emit-yaml --tuned`, put
`latency_budget_ms` into the profile.

**How it tunes:** the fewest failures win, then the stated rate, the fewest warnings, the best resampler, the margin up to 15 ms, the longest queue, and at last the lowest latency. A
lower rate is only taken if the stated one fails. If the input dictates its rate, check that it can really run at the one that `tune` names.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`. With `--all`, at least one |
| 2 | Invalid values, input or arguments, or a report that could not be written |

A reader that stops early, as in `audit --all | head`, does not change the exit status. A warning is also 0: to stop there too, read `status` from `--json`. An error is one line on
stderr:

```sh
python3 -m garage_audio.dac_clock_buffer_engine audit --preset unknown; echo "exit $?"
```

```text
error: preset: must be one of umc1820_2_1_48k, umc1820_biamp_96k, motu_ultralite_mk5_8ch, focusrite_18i20_workshop, rpi4_usb1_stereo_48k, rpi3_spdif_44k1_to_48k, n100_low_latency_tv, usb1_bandwidth_overload_fail, unsafe_fallback_fail
exit 2
```

With `--json`, stdout has it as well, as `{"code", "message"}`. The codes are `invalid_argument`, `missing_field`, `unknown_field`, `invalid_file` and `file_unreadable`.

### Profile fields

The first eleven are required.

| Field | Values | Default |
|---|---|---|
| `host_cpu` | `rpi3`, `rpi4`, `rpi5`, `n100`, `x86_desktop` | |
| `usb_mode` | `usb1_full_speed`, `usb2_high_speed` | |
| `samplerate` | 44100, 48000, 88200, 96000, 192000 | |
| `capture_channels`, `playback_channels` | 1 to 64 | |
| `bit_depth` | 16 (`S16_LE`), 24 (`S24_3_LE`), 32 (`S32_LE`) | |
| `chunksize` | 16 to 65536 | |
| `capture_period_frames`, `playback_period_frames` | 16 to 65536 | |
| `capture_periods`, `playback_periods` | 1 to 64 | |
| `capture_samplerate` | Like `samplerate` | `samplerate` |
| `capture_on_usb` | `false` if the input is not on the bus of the DAC | `true` |
| `clock_domains` | `shared`, `independent` | `shared` |
| `capture_clock_tunable` | `true` for the ALSA loopback and the USB gadget | `false` |
| `queuelimit` | 1 to 64 | 4 |
| `target_level` | Frames | `chunksize` |
| `adjust_period` | 0.1 to 3600 s | 10 |
| `enable_rate_adjust` | `true`, `false` | `false` |
| `resampler` | A name from [Latency](#latency), or such a section of CamillaDSP | `None` |
| `fir_taps` | 0 to 262144. Only counted: the emitted configuration says that the filter is missing | 0 |
| `layout` | `stereo`, `2.1`, `biamp`, `stereo_pairs` | `stereo` |
| `crossover_hz` | 40 to 160 for `2.1`, 800 to 6000 for `biamp`. Required there | |
| `eq_filters` | Up to 32 of `{"type", "freq_hz", "q", "gain_db"}`; `Peaking`, `Lowshelf` or `Highshelf` | None |
| `limiter_dbfs` | -12.0 to -0.1 | None, which fails |
| `output_delays_ms` | List from output 0, each 0 to 20 | None |
| `play_cap_min` | Above 0, up to 240 | 240 |
| `restart_policy` | `no` | `no` |
| `fallback_output` | `none` | `none` |
| `latency_budget_ms` | 0.001 to 60000 | Not judged |
| `description` | Text, ignored | |

The outputs follow from the layout. `2.1`: left, right, subwoofer. `biamp`: woofer left, woofer right, tweeter left, tweeter right. `stereo_pairs`: left and right on every pair.

### Report

| Field | Content |
|---|---|
| `schema_version`, `kind` | 1, and `dac_clock_buffer_audit`, `_tune`, `_yaml`, `_presets`, `_audit_set` or `_tune_set` |
| `applied`, `live_sound_changed` | Always `false`. Not in the list of presets |
| `ok`, `status` | `ok` is false only for `FAIL` |
| `preset`, `inputs` | The name, and the whole profile with its defaults |
| `latency` | `stages` with `ms` and `samples`, `total_ms`, `total_samples`, `steady_state_ms` |
| `xrun_margin` | `margin_ms`, `wanted_ms` and what the margin is made of |
| `usb` | `payload_mbps`, `usable_mbps`, `raw_mbps`, `used_pct`, `packet_bytes`, `packet_limit_bytes` |
| `cpu` | `load_pct`, `headroom_pct`, and `headroom_pct_by_rate` |
| `findings` | `code`, `severity`, `message` and `recommendation` of every check |
| `recommendations` | The advice as a list, failures first |
| `safety_note` | What a report cannot promise |

- **`tune`** has `devices`, `alsa`, `changes`, `tuned_profile`, `status_before`, and latency and margin before and after. Save `tuned_profile` as a file, and it is a valid `--input`.
- **`emit-yaml`** has `config`, `yaml`, `dsp_linter_verdict` and `refused_because`. If it refuses, `config` and `yaml` are `null`.
- **`--all`** has the single reports in `reports`.

## From Python

```python
from garage_audio import dac_clock_buffer_engine as engine

profile = engine.list_presets()['n100_low_latency_tv']
profile['latency_budget_ms'] = 40.0
report = engine.tune_profile(profile)
print(report['status'], report['devices'])
print(engine.emit_yaml(report['tuned_profile'])['ok'])
```

`audit_profile`, `tune_profile` and `emit_yaml` take a dict or an `engine.Profile` and return plain JSON. A refused value raises `DacClockBufferError`, a `ValueError` with a stable
`code`.

## Limits of the model

- **Nothing is measured.** The numbers of the hosts are illustrative classes. A kernel with other work, a throttled CPU or a bad cable is not in them. A `PASS` says that the settings
  make sense, not that there will be no dropout. Count the xruns in the log of CamillaDSP over an evening.
- **It does not know your DAC**, neither its rates and formats nor its internal delay. Channel counts of the presets are examples.
- **The upper bound covers the buffers.** The conversion in the DAC, the source, the network and the air are not included: 1 m of air is about 3 ms.
- **Other devices on the same USB bus** are not counted. Give a DAC on USB 1.1 a bus of its own.
- **Two devices rarely share a clock.** If you are not sure whether two devices share one clock, they do not.

## Where next

- [Sample rate advisor](sample-rate-advisor.md) and [sample rate and clock sync guide](guides/sample-rate-and-clock-sync-guide.md): which rate to run at all
- [AV lip-sync and codec latency](guides/av-lipsync-and-codec-latency.md): the delay from the source to the screen
- [DAC channel mapping and routing](guides/dac-channel-mapping-and-routing-guide.md): which output feeds which speaker
- [Gain staging](gain-staging.md): the levels before the first loud song

Run the tests of this page and of the engine:

```sh
python3 -m unittest tests/dac_clock_buffer_engine.py
```

**Is your interface missing?** Run it with your own `my-rig.json`, compare it with `hw_params`, and [contribute it](guides/contributing-advisors.md) as a preset.
