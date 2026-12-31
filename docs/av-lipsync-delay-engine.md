# A/V lip-sync delay engine

`garage_audio/av_lipsync_delay_engine.py` adds up how late the picture and the sound of a TV or projector are, grades
the difference against ITU-R BT.1359 and says what to set. It can write a CamillaDSP configuration with a delay of 0 to
20 ms and a limiter. It uses only the standard library, reads no device and changes no running system.

## Why garage video gets out of sync

The display takes time to show a frame, and the sound takes time to get through the source, the DSP and the air.

- **A slow display makes the sound early.** An OLED in game mode needs about 12 ms, a cinema TV with its picture
  processing 45 ms, a garage projector 65 ms. A delay of the sound corrects this.
- **A slow audio chain makes the sound late.** A delay cannot correct this. The chain has to get faster.

These lags are examples. Use the figure measured for your display in the picture mode that you watch in.

## Latency breakdown

All values are in ms.

| Stage | Formula or value |
| --- | --- |
| `total_video_ms` | `tv_display_lag_ms + hdmi_switch_lag_ms` (switch: default 0) |
| `source_transport_ms` | from the table below, or your own value |
| `alsa_capture_buf_ms`, `dac_output_buf_ms` | as given, default 4 each |
| `camilladsp_pipeline_ms` | `2.0 * (chunksize / sample_rate_hz) * 1000.0` |
| `fir_latency_ms` | linear phase: `((fir_taps - 1) / (2 * sample_rate_hz)) * 1000.0`; no taps, `none` or `minimum_phase`: 0 |
| `acoustic_tof_ms` | `(listener_distance_m / 343.0) * 1000.0` |
| `total_audio_ms` | the sum of the audio stages |
| `audio_minus_video_ms` | `total_audio_ms - total_video_ms` |

A negative offset means that the audio leads the video, a positive one that it lags.

| Transport | Nominal ms |
| --- | --- |
| `optical_toslink` | 2 |
| `usb_line_in` | 3 |
| `hdmi_earc` | 4 |
| `bluetooth_aptx_ll` | 40 |
| `airplay2` | 90 |
| `bluetooth_sbc` | 180 |

The wireless values are nominal, and real devices differ by 100 ms and more. The
[latency and codec advisor](latency-codec-advisor.md) uses other, higher nominal values for some of them. If you have
measured yours, give it with `--source-transport-ms`.

## Grades

| Grade | Offset (audio minus video) |
| --- | --- |
| `IDEAL_TIGHT` | -15 to +25 ms |
| `ACCEPTABLE` | -45 to +125 ms, outside the ideal |
| `OUT_OF_SYNC_AUDIO_EARLY` | below -45 ms |
| `OUT_OF_SYNC_AUDIO_LATE` | above +125 ms |

The bounds belong to the better grade: exactly -45 ms is acceptable. -45 and +125 ms are the detectability thresholds
of ITU-R BT.1359. The recommendation counts early sound as positive, so there they read +45 and -125 ms. The tight range
is a target of this engine and not a part of BT.1359. Early sound is noticed sooner, because in nature sound never
arrives before the light.

## Setting the delay

If the sound is early by `needed = -offset`:

1. CamillaDSP gets `recommended_dsp_delay_ms = min(needed, 20.0)`.
2. The TV or source gets `remaining_tv_audio_delay_ms = max(0, needed - 20.0)` in its audio-delay setting, often called
   "AV sync" or "digital output delay". It must act on the output that feeds the DSP; on some sets it only changes
   the built-in speakers. If its steps are coarse, take the nearest one and check the result by eye.

Start with the setting of the TV at 0. If it already delays the sound, add that to `--source-transport-ms`, or it is
counted twice.

```console
$ python3 -m garage_audio.av_lipsync_delay_engine --preset garage_projector_65ms_lag_dsp_delay_capped
A/V lip-sync: garage_projector_65ms_lag_dsp_delay_capped
Video path:
  tv_display_lag_ms           65.00 ms
  hdmi_switch_lag_ms           0.00 ms
  total                       65.00 ms
Audio path:
  source_transport_ms          2.00 ms
  alsa_capture_buf_ms          4.00 ms
  camilladsp_pipeline_ms      10.67 ms
  fir_latency_ms               0.00 ms
  dac_output_buf_ms            4.00 ms
  acoustic_tof_ms              8.75 ms
  total                       29.41 ms
Offset: -35.59 ms (audio leads video)
Grade: ACCEPTABLE
DSP delay: 20.00 ms (recommended 20.00 ms)
Remaining TV audio delay: 15.59 ms
Offset after the DSP delay: -15.59 ms (ACCEPTABLE)
Flags: AV_SYNC_ACCEPTABLE, DSP_SYNC_DELAY_APPLIED, DSP_DELAY_CAPPED_AT_20MS
Note: Set the remaining 15.59 ms as the audio delay of the TV or source.
```

Exit status: `0`

The projector needs 35.59 ms: 20 ms in CamillaDSP and 15.59 ms in the audio-delay setting. "Offset after the DSP delay"
does not include the second part.

`--requested-dsp-delay-ms` puts your own delay into the configuration instead. `DSP_SYNC_DELAY_APPLIED` and
`remaining_tv_audio_delay_ms` still describe the recommendation; the notes say what is left with your value.

## When the sound is late

Above +25 ms the recommended delay is 0, and the report lists only changes that save time.

**Linear-phase FIR.** Its impulse response is symmetric, so everything waits for the middle of it. 4096 taps at 48 kHz
cost 42.66 ms, on top of the chunk buffers. A minimum-phase version corrects the same magnitude almost without this
wait. The engine counts it as 0 ms, which is a simplification.

```console
$ python3 -m garage_audio.av_lipsync_delay_engine --preset cinema_tv_linear_fir_4096_audio_late
A/V lip-sync: cinema_tv_linear_fir_4096_audio_late
Video path:
  tv_display_lag_ms           45.00 ms
  hdmi_switch_lag_ms           0.00 ms
  total                       45.00 ms
Audio path:
  source_transport_ms          4.00 ms
  alsa_capture_buf_ms          4.00 ms
  camilladsp_pipeline_ms      42.67 ms
  fir_latency_ms              42.66 ms
  dac_output_buf_ms            4.00 ms
  acoustic_tof_ms             10.20 ms
  total                      107.53 ms
Offset: +62.53 ms (audio lags video)
Grade: ACCEPTABLE
DSP delay: 0.00 ms (recommended 0.00 ms)
Remaining TV audio delay: 0.00 ms
Offset after the DSP delay: +62.53 ms (ACCEPTABLE)
Flags: AV_SYNC_ACCEPTABLE, LINEAR_PHASE_FIR_LATENCY_WARN
Ways to save latency:
  - Change the linear-phase FIR to minimum-phase: saves 42.66 ms
  - Reduce chunksize from 1024 to 512: saves 21.33 ms
Note: The sound is late. Set any audio delay of the TV to 0 and save latency instead.
Note: The CamillaDSP YAML does not contain the FIR filter; it only accounts for its latency.
```

Exit status: `0`

This preset is late, but still inside the BT.1359 bounds. A minimum-phase filter alone brings it into the tight range:

```console
$ python3 -m garage_audio.av_lipsync_delay_engine --preset cinema_tv_linear_fir_4096_audio_late --fir-mode minimum_phase
A/V lip-sync: cinema_tv_linear_fir_4096_audio_late
Video path:
  tv_display_lag_ms           45.00 ms
  hdmi_switch_lag_ms           0.00 ms
  total                       45.00 ms
Audio path:
  source_transport_ms          4.00 ms
  alsa_capture_buf_ms          4.00 ms
  camilladsp_pipeline_ms      42.67 ms
  fir_latency_ms               0.00 ms
  dac_output_buf_ms            4.00 ms
  acoustic_tof_ms             10.20 ms
  total                       64.87 ms
Offset: +19.87 ms (audio lags video)
Grade: IDEAL_TIGHT
DSP delay: 0.00 ms (recommended 0.00 ms)
Remaining TV audio delay: 0.00 ms
Offset after the DSP delay: +19.87 ms (IDEAL_TIGHT)
Flags: AV_SYNC_IDEAL_TIGHT
```

Exit status: `0`

**Bluetooth and AirPlay.** They buffer the sound to survive radio gaps. A video app on a phone can delay its own picture
to match; a TV that is fed separately cannot. Use optical or eARC for video.

```console
$ python3 -m garage_audio.av_lipsync_delay_engine --preset bluetooth_sbc_sports_tv_out_of_sync
A/V lip-sync: bluetooth_sbc_sports_tv_out_of_sync
Video path:
  tv_display_lag_ms           20.00 ms
  hdmi_switch_lag_ms           0.00 ms
  total                       20.00 ms
Audio path:
  source_transport_ms        180.00 ms
  alsa_capture_buf_ms          4.00 ms
  camilladsp_pipeline_ms      42.67 ms
  fir_latency_ms               0.00 ms
  dac_output_buf_ms            4.00 ms
  acoustic_tof_ms             11.66 ms
  total                      242.33 ms
Offset: +222.33 ms (audio lags video)
Grade: OUT_OF_SYNC_AUDIO_LATE
DSP delay: 0.00 ms (recommended 0.00 ms)
Remaining TV audio delay: 0.00 ms
Offset after the DSP delay: +222.33 ms (OUT_OF_SYNC_AUDIO_LATE)
Flags: OUT_OF_SYNC_AUDIO_LATE, WIRELESS_TRANSPORT_LATENCY_WARN
Ways to save latency:
  - Reduce chunksize from 1024 to 512: saves 21.33 ms
  - Change the source from bluetooth_sbc to optical_toslink: saves 178.00 ms
  - Change the source from bluetooth_sbc to hdmi_earc: saves 176.00 ms
Note: The sound is late. Set any audio delay of the TV to 0 and save latency instead.
```

Exit status: `0`

**Chunk size.** A smaller chunk saves time but needs more CPU headroom. Look for underruns after the change; the
[DSP pipeline budget engine](dsp-pipeline-budget-engine.md) helps to judge it.

## CamillaDSP configuration

```console
$ python3 -m garage_audio.av_lipsync_delay_engine --preset garage_projector_65ms_lag_dsp_delay_capped --emit-yaml
devices:
  samplerate: 48000
  chunksize: 256
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:Loopback,1"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:0"
    format: S32_LE
filters:
  lipsync_delay:
    type: Delay
    parameters:
      delay: 20.0
      unit: ms
      subsample: false
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [lipsync_delay, output_limiter]
```

Exit status: `0`

The text is read back and must pass the [DSP linter](dsp-linter.md) without violations and warnings before it is
printed. The device names are placeholders. Set your own, merge the filters into your existing chain with the limiter
last, and run `camilladsp --check` before use. The configuration has no FIR filter, crossover or speaker protection.

## Safety bounds

These are refused with `AvLipsyncDelayError` in the library and exit status 2 on the command line:

- a requested DSP delay below 0 or above 20 ms
- a limiter outside -12 to -0.1 dBFS
- a sample rate, chunk size or distance of 0 or below
- a negative latency or number of taps
- an unknown transport, FIR mode, preset or field
- NaN, infinities, booleans, and numbers above 1,000,000

```console
$ python3 -m garage_audio.av_lipsync_delay_engine --preset unsafe_dsp_delay_35ms_exceeds_cap
error: requested_dsp_delay_ms: must be a finite number from 0 to 20
```

Exit status: `2`

A report with a bad grade is still a report: its exit status is 0. Read `grade` or `flags` in a script.

## Flags

| Flag | Meaning |
| --- | --- |
| `AV_SYNC_IDEAL_TIGHT`, `AV_SYNC_ACCEPTABLE` | the grade before any delay |
| `OUT_OF_SYNC_AUDIO_EARLY`, `OUT_OF_SYNC_AUDIO_LATE` | the grade before any delay |
| `DSP_SYNC_DELAY_APPLIED` | the recommended DSP delay is above 0; nothing was changed on a live system |
| `DSP_DELAY_CAPPED_AT_20MS` | more than 20 ms are needed, the rest is for the TV |
| `LINEAR_PHASE_FIR_LATENCY_WARN` | the FIR costs 20 ms or more |
| `WIRELESS_TRANSPORT_LATENCY_WARN` | the source is `airplay2` or `bluetooth_sbc` |

## Commands

```console
$ python3 -m garage_audio.av_lipsync_delay_engine --list-presets
oled_game_mode_optical_tight
garage_projector_65ms_lag_dsp_delay_capped
cinema_tv_linear_fir_4096_audio_late
bluetooth_sbc_sports_tv_out_of_sync
unsafe_negative_dsp_delay  (refused, exit 2)
unsafe_dsp_delay_35ms_exceeds_cap  (refused, exit 2)
```

Exit status: `0`

`--json` prints the report as JSON, and together with `--emit-yaml` it contains the YAML too. Every input has a flag of
its own, such as `--tv-display-lag-ms` or `--fir-taps`; `--help` lists them. A flag given with a preset replaces the
value of the preset. Without a preset, `--tv-display-lag-ms` is required.
