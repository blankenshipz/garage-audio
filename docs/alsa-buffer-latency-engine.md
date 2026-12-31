# ALSA buffer latency and xrun-risk engine

How large should the buffers of a CamillaDSP host be? Small ones react quickly but click when the computer is late. Large ones are stable but slow. This
engine calculates the latency of your settings, judges the risk of dropouts on your kind of computer, checks clocks, resampling and USB bandwidth,
recommends settings, and writes a CamillaDSP starter configuration that the [DSP linter](dsp-linter.md) has passed. The code is
`garage_audio/alsa_buffer_latency_engine.py`, standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing. **It is no measurement.** The risk classes are rules of thumb; only a long
listening test and the xrun messages in the CamillaDSP log show what your host really does.

```mermaid
flowchart LR
    A["Streaming source<br/>capture clock"] --> B["ASRC and rate adjust"]
    B --> C["CamillaDSP<br/>chunksize / queuelimit / target_level"]
    C --> D["ALSA UAC2 USB DAC<br/>playback clock"]
    D --> E["Latency and xrun budget"]
    D -. "buffer level" .-> B
```

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.alsa_buffer_latency_engine --preset mini_pc_48k_streaming_sweet_spot
```

```text
mini_pc_48k_streaming_sweet_spot: pass, LOW_XRUN_RISK
  mini_pc, streaming_music, 48000 Hz, 2 in / 4 out, 32 bit
  chunksize 1024, queuelimit 4, target_level 1024
  Chunk duration          21.33 ms
  Wakeup rate             46.88 Hz
  Total buffer latency    42.67 ms
  Max queued latency     106.67 ms
  USB payload              6.14 Mbps out, 3.07 Mbps in
  ASRC ratio             1.0000 (required)
  Recommended: 48000 Hz, chunksize 1024, queuelimit 4, target_level 1024 (42.67 ms, LOW_XRUN_RISK)
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Without a preset, the defaults are evaluated: 48000 Hz, chunksize 1024, `mini_pc`, `streaming_music`. An option given with `--preset` replaces the value of
the preset. If you change `--chunksize` alone, `target_level` follows it.

| Option | Meaning |
|---|---|
| `--preset NAME`, `--list-presets`, `--all-presets` | What to evaluate; only one of them |
| `--samplerate`, `--capture-samplerate` | 44100, 48000, 88200, 96000 or 192000 Hz. The capture rate defaults to the playback rate |
| `--chunksize`, `--queuelimit`, `--target-level` | Frames, chunks and frames. `target_level` defaults to the chunksize |
| `--capture-channels`, `--playback-channels`, `--bit-depth` | 1 to 32 channels; 16, 24 or 32 bit |
| `--host-tier`, `--use-case` | See [the recommendations](#recommended-settings) |
| `--enable-rate-adjust`, `--resampler`, `--synchronous-capture` | What your present setup does about [clock drift](#clock-drift-and-resampling) |
| `--trim-db`, `--limiter-dbfs` | A cut on every output, and the limiter |
| `--json`, `--emit-yaml` | Print JSON, or only the CamillaDSP configuration |

Exit status 0 is a finished evaluation, also with advisories. Exit status 2 is a refusal, with a `refused:` message on stderr. With `--json` there is also a
JSON error object on stdout.

## The equations

```text
chunk_duration_ms       = 1000 * chunksize / samplerate
wakeup_rate_hz          = samplerate / chunksize
total_buffer_latency_ms = 1000 * (chunksize + target_level) / samplerate
max_queued_latency_ms   = 1000 * (chunksize * (queuelimit + 1)) / samplerate
usb_bandwidth_mbps      = playback_channels * (bit_depth / 8) * samplerate * 8 / 1e6
asrc_ratio              = samplerate / capture_samplerate
```

The numbers of the run above, by hand:

- Chunk: 1000 * 1024 / 48000 = **21.33 ms**. The host has this long to work on each chunk.
- Wakeups: 48000 / 1024 = **46.88 Hz**.
- Total latency: 1000 * (1024 + 1024) / 48000 = **42.67 ms**: the chunk being collected plus the playback buffer that is kept filled.
- Worst case: 1000 * 1024 * (4 + 1) / 48000 = **106.67 ms**, with a full queue.
- USB payload: 4 * (32 / 8) * 48000 * 8 / 1e6 = **6.14 Mbps**.

The delay of the resampler, the DAC, the player and the network comes on top. For the whole way to the ear, see the
[latency and codec advisor](latency-codec-advisor.md).

## Xrun risk

An xrun is a buffer that ran empty or full because the computer was too late. You hear a click or a gap. The engine compares the chunk duration with a
limit for the host:

| Host tier | `HIGH_XRUN_RISK` | `MODERATE_XRUN_RISK` | `LOW_XRUN_RISK` |
|---|---|---|---|
| `sbc_pi`: Raspberry Pi and similar | below 10 ms, or more than 100 wakeups a second | 10 to below 15 ms | 15 ms and more |
| `mini_pc` | below 4 ms | 4 to below 6 ms | 6 ms and more |
| `desktop_rt`: desktop with a real-time setup | below 1.5 ms | 1.5 to below 2.25 ms | 2.25 ms and more |

This is advice, not a refusal. The engine does not know how much your filters cost; for that, see the
[DSP pipeline budget engine](dsp-pipeline-budget-engine.md).

A total latency above 200 ms gives `HIGH_INTERACTIVE_LATENCY`, because volume and pause then feel slow. With `video_lip_sync`, more than 45 ms gives
`LIP_SYNC_LATENCY`.

## Recommended settings

The tuner's `chunksize / queuelimit / target_level` at 48 kHz, with the total buffer latency:

| Use case | Raspberry Pi (`sbc_pi`) | Mini PC (`mini_pc`) | Desktop RT (`desktop_rt`) |
|---|---|---|---|
| `streaming_music` | 2048 / 4 / 2048, 85.3 ms | 1024 / 4 / 1024, 42.7 ms | 512 / 4 / 512, 21.3 ms |
| `measurement_sweep` | 2048 / 4 / 2048, 85.3 ms | 1024 / 4 / 1024, 42.7 ms | 1024 / 4 / 1024, 42.7 ms |
| `video_lip_sync` | 1024 / 4 / 1024, 42.7 ms | 512 / 4 / 512, 21.3 ms | 256 / 4 / 256, 10.7 ms |

All of these are `LOW_XRUN_RISK`. At other rates the chunksize is scaled by samplerate / 48000 and rounded to the nearest power of two from 64 to 8192, so
a chunk lasts about as long. On `sbc_pi`, 192 kHz is replaced by 48 kHz: it costs four times the work and brings nothing you can hear.

- **A Raspberry Pi** gets twice the chunk of a mini PC, because its USB, network and storage work compete with the audio.
- **At 44.1 and 88.2 kHz**, `video_lip_sync` on `sbc_pi` comes to 46.4 ms, just over the 45 ms advisory. Use 48 kHz for film.
- **A larger `target_level`** gives rate adjust more room. The [clock guide](guides/sample-rate-and-clock-sync-guide.md) takes two chunks for that reason. Try it
  if the buffer level swings a lot; it costs one more chunk of latency.

## Presets

| Preset | Host, rate, chunksize | Chunk | Wakeups | Total latency | Max queued | Risk |
|---|---|---|---|---|---|---|
| `mini_pc_48k_streaming_sweet_spot` | `mini_pc`, 48000 Hz, 1024 | 21.33 ms | 46.88 Hz | 42.67 ms | 106.67 ms | `LOW_XRUN_RISK` |
| `sbc_pi_48k_high_stability_streaming` | `sbc_pi`, 48000 Hz, 2048 | 42.67 ms | 23.44 Hz | 85.33 ms | 213.33 ms | `LOW_XRUN_RISK` |
| `measurement_96k_low_jitter_sweep` | `mini_pc`, 96000 Hz, 1024 | 10.67 ms | 93.75 Hz | 21.33 ms | 53.33 ms | `LOW_XRUN_RISK` |
| `sbc_pi_192k_small_chunk_xrun_advisory` | `sbc_pi`, 192000 Hz, 256 | 1.33 ms | 750.00 Hz | 2.67 ms | 6.67 ms | `HIGH_XRUN_RISK` |

- The first two are the normal choices for streaming.
- The measurement preset keeps capture and playback on one interface, so there is one clock and no resampler. The limiter at -12 dBFS keeps the sweep low.
  Its chunk is half of what the tuner recommends at 96 kHz, and still at low risk.
- The last one is a warning example. It exits with 0 and shows the way back:

<!-- exit 0 -->
```sh
python3 -m garage_audio.alsa_buffer_latency_engine --preset sbc_pi_192k_small_chunk_xrun_advisory
```

```text
sbc_pi_192k_small_chunk_xrun_advisory: warn, HIGH_XRUN_RISK
  sbc_pi, streaming_music, 192000 Hz, 2 in / 2 out, 32 bit
  chunksize 256, queuelimit 4, target_level 256
  Chunk duration           1.33 ms
  Wakeup rate            750.00 Hz
  Total buffer latency     2.67 ms
  Max queued latency       6.67 ms
  USB payload             12.29 Mbps out, 12.29 Mbps in
  ASRC ratio             1.0000 (required)
  HIGH_XRUN_RISK: 1.33 ms per chunk is too short for sbc_pi. Use a larger chunksize.
  Recommended: 48000 Hz, chunksize 2048, queuelimit 4, target_level 2048 (85.33 ms, LOW_XRUN_RISK)
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Three presets are refused with exit status 2:

<!-- exit 2 -->
```sh
python3 -m garage_audio.alsa_buffer_latency_engine --preset unsafe_chunksize_below_64_xrun_storm
```

```text
refused: chunksize: must be from 64 to 8192
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.alsa_buffer_latency_engine --preset unsafe_unsupported_samplerate
```

```text
refused: samplerate: must be one of 44100, 48000, 88200, 96000, 192000 Hz
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.alsa_buffer_latency_engine --preset unsafe_limiter_bypass
```

```text
refused: limiter_dbfs: must be from -12 to -0.1
```

All presets at once:

<!-- exit 0 -->
```sh
python3 -m garage_audio.alsa_buffer_latency_engine --all-presets
```

```text
mini_pc_48k_streaming_sweet_spot: pass, LOW_XRUN_RISK
  mini_pc, streaming_music, 48000 Hz, 2 in / 4 out, 32 bit
  chunksize 1024, queuelimit 4, target_level 1024
  Chunk duration          21.33 ms
  Wakeup rate             46.88 Hz
  Total buffer latency    42.67 ms
  Max queued latency     106.67 ms
  USB payload              6.14 Mbps out, 3.07 Mbps in
  ASRC ratio             1.0000 (required)
  Recommended: 48000 Hz, chunksize 1024, queuelimit 4, target_level 1024 (42.67 ms, LOW_XRUN_RISK)
  dsp_linter: pass, 0 violations, 0 warnings

sbc_pi_48k_high_stability_streaming: pass, LOW_XRUN_RISK
  sbc_pi, streaming_music, 48000 Hz, 2 in / 2 out, 32 bit
  chunksize 2048, queuelimit 4, target_level 2048
  Chunk duration          42.67 ms
  Wakeup rate             23.44 Hz
  Total buffer latency    85.33 ms
  Max queued latency     213.33 ms
  USB payload              3.07 Mbps out, 3.07 Mbps in
  ASRC ratio             1.0000 (required)
  Recommended: 48000 Hz, chunksize 2048, queuelimit 4, target_level 2048 (85.33 ms, LOW_XRUN_RISK)
  dsp_linter: pass, 0 violations, 0 warnings

measurement_96k_low_jitter_sweep: pass, LOW_XRUN_RISK
  mini_pc, measurement_sweep, 96000 Hz, 2 in / 2 out, 32 bit
  chunksize 1024, queuelimit 4, target_level 1024
  Chunk duration          10.67 ms
  Wakeup rate             93.75 Hz
  Total buffer latency    21.33 ms
  Max queued latency      53.33 ms
  USB payload              6.14 Mbps out, 6.14 Mbps in
  ASRC ratio             1.0000 (not required)
  Recommended: 96000 Hz, chunksize 2048, queuelimit 4, target_level 2048 (42.67 ms, LOW_XRUN_RISK)
  dsp_linter: pass, 0 violations, 0 warnings

sbc_pi_192k_small_chunk_xrun_advisory: warn, HIGH_XRUN_RISK
  sbc_pi, streaming_music, 192000 Hz, 2 in / 2 out, 32 bit
  chunksize 256, queuelimit 4, target_level 256
  Chunk duration           1.33 ms
  Wakeup rate            750.00 Hz
  Total buffer latency     2.67 ms
  Max queued latency       6.67 ms
  USB payload             12.29 Mbps out, 12.29 Mbps in
  ASRC ratio             1.0000 (required)
  HIGH_XRUN_RISK: 1.33 ms per chunk is too short for sbc_pi. Use a larger chunksize.
  Recommended: 48000 Hz, chunksize 2048, queuelimit 4, target_level 2048 (85.33 ms, LOW_XRUN_RISK)
  dsp_linter: pass, 0 violations, 0 warnings

Refused with exit status 2:
  unsafe_chunksize_below_64_xrun_storm: chunksize: must be from 64 to 8192
  unsafe_unsupported_samplerate: samplerate: must be one of 44100, 48000, 88200, 96000, 192000 Hz
  unsafe_limiter_bypass: limiter_dbfs: must be from -12 to -0.1
Read-only: no sound was played and no setting was applied.
```

## Clock drift and resampling

Two devices that both say 48000 Hz never run at exactly the same speed. The loopback, or a Spotify Connect stream, has its own clock and the USB DAC another.
At a difference of 100 ppm, a 48 kHz stream gains or loses 4.8 frames a second. A buffer of 1024 frames is used up after 1024 / 4.8 = 213 seconds, and then
it clicks, again and again. No buffer size cures this; it only takes longer.

The cure is to follow the DAC. `enable_rate_adjust` lets CamillaDSP watch the playback buffer and correct the rate, and `target_level` is the level it
holds. The asynchronous resampler (`AsyncSinc`) does the correction.

| Flag | When |
|---|---|
| `ASRC_RATE_ADJUST_REQUIRED` | Two clocks, and neither rate adjust nor the resampler is on |
| `RESAMPLER_WITHOUT_RATE_ADJUST` | Two clocks, and only the resampler is on. It then keeps a fixed ratio and does not follow the drift |
| `RESAMPLER_REQUIRED` | The capture rate differs from the playback rate, and the resampler is off |

The engine assumes two clocks unless you state `--synchronous-capture`, which is right only if one interface both records and plays. With an ALSA loopback at
equal rates, rate adjust alone can be enough, because CamillaDSP can tune the loopback itself.

Spotify Connect delivers 44.1 kHz, so for a DAC at 48 kHz the ratio is 48000 / 44100 = 1.0884:

<!-- exit 0 -->
```sh
python3 -m garage_audio.alsa_buffer_latency_engine --samplerate 48000 --capture-samplerate 44100
```

```text
custom: warn, LOW_XRUN_RISK
  mini_pc, streaming_music, 48000 Hz, 2 in / 2 out, 32 bit
  chunksize 1024, queuelimit 4, target_level 1024
  Chunk duration          21.33 ms
  Wakeup rate             46.88 Hz
  Total buffer latency    42.67 ms
  Max queued latency     106.67 ms
  USB payload              3.07 Mbps out, 2.82 Mbps in
  ASRC ratio             1.0884 (required)
  RESAMPLER_REQUIRED: Capture runs at 44100 Hz and playback at 48000 Hz. Enable the resampler.
  ASRC_RATE_ADJUST_REQUIRED: The capture and DAC clocks drift apart. Enable rate adjust and the asynchronous resampler.
  Recommended: 48000 Hz, chunksize 1024, queuelimit 4, target_level 1024 (42.67 ms, LOW_XRUN_RISK)
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The flags describe the settings that you stated. The emitted configuration already contains the cure.

## USB bandwidth

UAC2 over USB 2.0 High Speed sends a packet 8000 times a second. One high-bandwidth endpoint carries at most 3 * 1024 bytes in each, which is 196.6 Mbps.
The engine flags `USB_BANDWIDTH_EXCEEDED` above 196 Mbps of playback payload. Stereo is far away from that, at 12.3 Mbps even with 192 kHz and 32 bit. It takes
32 channels at 192 kHz and 32 bit to get there:

<!-- exit 0 -->
```sh
python3 -m garage_audio.alsa_buffer_latency_engine --samplerate 192000 --chunksize 4096 --playback-channels 32 --enable-rate-adjust --resampler
```

```text
custom: warn, LOW_XRUN_RISK
  mini_pc, streaming_music, 192000 Hz, 2 in / 32 out, 32 bit
  chunksize 4096, queuelimit 4, target_level 4096
  Chunk duration          21.33 ms
  Wakeup rate             46.88 Hz
  Total buffer latency    42.67 ms
  Max queued latency     106.67 ms
  USB payload            196.61 Mbps out, 12.29 Mbps in
  ASRC ratio             1.0000 (required)
  USB_BANDWIDTH_EXCEEDED: 196.6 Mbps of playback is over the USB 2.0 budget of 196 Mbps. Use fewer channels or a lower rate.
  Recommended: 192000 Hz, chunksize 4096, queuelimit 4, target_level 4096 (42.67 ms, LOW_XRUN_RISK)
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The payload of the capture side is shown, but not judged. Many interfaces have much lower limits of their own, and a shared hub takes its part too.

## The configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.alsa_buffer_latency_engine --preset sbc_pi_48k_high_stability_streaming --trim-db -3 --emit-yaml
```

```text
# ALSA buffer starter: sbc_pi_48k_high_stability_streaming
# Replace both device names, and set the formats and channel counts of your interface.
# Never boost, and never remove the limiter: it is the last filter of every output.
---
devices:
  samplerate: 48000
  chunksize: 2048
  queuelimit: 4
  target_level: 2048
  volume_limit: 0.0
  enable_rate_adjust: true
  capture_samplerate: 48000
  resampler: {"type": "AsyncSinc", "profile": "Balanced"}
  capture: {"type": "Alsa", "channels": 2, "device": "hw:Loopback,1,0", "format": "S32_LE"}
  playback: {"type": "Alsa", "channels": 2, "device": "hw:USB_DAC,0", "format": "S32_LE"}
filters:
  trim: {"type": "Gain", "parameters": {"gain": -3.0, "scale": "dB"}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["trim", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["trim", "limiter"]}
```

Replace both device names, and set the formats and channel counts of your interface. With different channel counts there is also a mixer: it repeats the
inputs, or sums them and turns them down so that the sum cannot exceed 0 dB. **There is no crossover in it: never connect a bare tweeter.** For active
speakers, start from the [starter presets](../examples/starter-presets/README.md).

## Safety

- **Chunksize 64 to 8192 frames**, queuelimit 1 to 16, `target_level` at least 1 frame and at most chunksize * (queuelimit + 1).
- **Cut only.** The trim is -60 to 0 dB, and a mixer never adds gain.
- **The limiter is last on every output**, at -12.0 to -0.1 dBFS.
- **Checked before you see it.** The emitted text is read back and must pass the linter with 0 violations and 0 warnings.
- **No way around.** `--allow-xrun-storm`, `--allow-positive-eq` and `--bypass-limiter` exist only to be refused with exit status 2.
- **Turn the amplifiers down before you change buffers or rates.** An xrun or a wrong rate can click or play loudly.
