# Resampler and CPU budget engine

`garage_audio/resampler_cpu_budget_engine.py` answers one question before a CamillaDSP configuration goes to a Raspberry
Pi or a mini-PC: will it run without xruns (dropouts)? It estimates the CPU load per stage, works out the latency,
classifies the margin, and recommends a configuration that has headroom. Standard library only, offline and
deterministic. It opens no device, plays nothing and applies nothing.

**The CPU figures are estimates of a simple model. None of them was measured on any hardware.** Check the processing
load that CamillaDSP reports on the real host, with the real filters, before relying on a result.

## Avoiding dropouts

An xrun happens when a chunk is not ready in time. Either the average load is too high, or the buffer is too short to
cover one late wake-up. The two need different cures:

| Setting | Start with | Change it when |
| --- | --- | --- |
| `chunksize` | 1024 at 48 kHz for music, 256 for TV | Dropouts: double it. It also makes long FIR filters cheaper |
| `queuelimit` | 4 for music, 2 for TV | Rare dropouts at low load: raise it. It costs latency, not CPU |
| Resampler profile | `Balanced` | CPU is short: `Fast`. `Accurate` costs about 1.8 times `Balanced` in this model |
| `samplerate` | 48000 | Every stage costs four times as much at 192000 |

- **Raspberry Pi 4:** stay at 48 kHz with `Balanced`. In this model, `Accurate` at 192 kHz takes most of a core for two
  channels alone.
- **Raspberry Pi 5:** the same settings with more room. For TV, 256 x 2 at 48 kHz is a 10.7 ms buffer.
- **N100 mini-PC and desktops:** the CPU is rarely the limit. Very short buffers still are.
- **Do not convert without need.** With the same capture and playback rate, no resampler runs. The
  [sample rate advisor](sample-rate-advisor.md) finds needless conversions, and says when two device clocks need rate
  adjust, which this engine does not set.
- **Change one setting at a time**, with the amplifiers turned down.

## Commands

Give one of `--preset NAME`, `--input PATH` and `--list-presets`. Exit status: 0 after an analysis, whatever its
classification; 2 if the request is refused.

```console
$ python3 -m garage_audio.resampler_cpu_budget_engine --list-presets
rpi4_spotify_44k_to_48k_safe        SAFE_HEADROOM       Stereo streaming at 44.1 kHz into a 48 kHz DAC on a Pi 4
rpi4_192k_accurate_fir_overload     XRUN_RISK_OVERLOAD  Upsampling to 192 kHz with Accurate and a long FIR on a Pi 4
n100_8ch_active_crossover_balanced  SAFE_HEADROOM       CPU budget of an 8-channel active crossover on an N100
rpi5_low_latency_tv_lipsync         SAFE_HEADROOM       Short buffers for TV sound at 48 kHz on a Pi 5
unsafe_chunksize_16                 REFUSED             Refused: a chunksize of 16
unsafe_samplerate_99999             REFUSED             Refused: a sample rate that no profile supports
```

The overload preset, and the way back to safe headroom:

```console
$ python3 -m garage_audio.resampler_cpu_budget_engine --preset rpi4_192k_accurate_fir_overload
raspberry_pi_4: XRUN_RISK_OVERLOAD
  192000 Hz, chunksize 512 x 4, 2 channels, resampler Accurate from 44100 Hz, 10 biquads and 65536 FIR taps per channel
  CPU (estimate): 128.66 % of one core, safe ceiling 60 %
    resampler                 78.64 %
    biquad_iir                 3.46 %
    fir_convolution           43.24 %
    limiter_and_conversion     1.08 %
    alsa_os_overhead           2.25 %
  latency: buffer 10.67 ms (queued 8.00 ms) + resampler 2.90 ms + FIR 170.66 ms = 184.23 ms
  ! Estimated CPU is above 80 %: xruns are likely.
recommended: SAFE_HEADROOM
  48000 Hz, chunksize 1024 x 4, 2 channels, resampler Balanced from 44100 Hz, 10 biquads and 16384 FIR taps per channel
  CPU (estimate): 14.76 % of one core
  latency: buffer 85.33 ms (queued 64.00 ms) + resampler 2.18 ms + FIR 170.66 ms = 258.17 ms
  step: chunksize 512 -> 1024 (CPU 108.20 %)
  step: resampler Accurate -> Balanced (CPU 73.80 %)
  step: samplerate_hz 192000 -> 48000, fir_taps_per_ch 65536 -> 16384 (CPU 14.76 %)
dsp_linter: pass, 0 violations, 0 warnings
not in the YAML: 8 of 10 budgeted biquads per channel, such as crossovers; the FIR filter of 16384 taps per channel
note: The playback device must accept 48000 Hz.
note: FIR and raw biquad coefficients are made for one sample rate: make them again for 48000 Hz before any sound.
note: The recommended latency is above 45 ms: fine for music, visible as bad lip sync with a picture.
CPU figures are model estimates, not measurements on the hardware.
```

A chunk that is too short for a Pi:

```console
$ python3 -m garage_audio.resampler_cpu_budget_engine --preset rpi5_low_latency_tv_lipsync --chunksize 64
raspberry_pi_5: TIGHT_MARGIN_WARN
  48000 Hz, chunksize 64 x 2, 2 channels, resampler off, 8 biquads and 0 FIR taps per channel
  CPU (estimate): 3.38 % of one core, safe ceiling 60 %
    resampler                  0.00 %
    biquad_iir                 0.28 %
    fir_convolution            0.00 %
    limiter_and_conversion     0.11 %
    alsa_os_overhead           3.00 %
  latency: buffer 2.67 ms (queued 1.33 ms) + resampler 0.00 ms + FIR 0.00 ms = 2.67 ms
  ! The buffer is below 5 ms on a single-board computer.
recommended: SAFE_HEADROOM
  48000 Hz, chunksize 128 x 2, 2 channels, resampler off, 8 biquads and 0 FIR taps per channel
  CPU (estimate): 1.88 % of one core
  latency: buffer 5.33 ms (queued 2.67 ms) + resampler 0.00 ms + FIR 0.00 ms = 5.33 ms
  step: chunksize 64 -> 128 (CPU 1.88 %)
dsp_linter: pass, 0 violations, 0 warnings
not in the YAML: 6 of 8 budgeted biquads per channel, such as crossovers
CPU figures are model estimates, not measurements on the hardware.
```

An unsafe request is refused:

```console
$ python3 -m garage_audio.resampler_cpu_budget_engine --preset unsafe_chunksize_16
refused: chunksize: must be a whole number from 64 to 16384
```

`--json` prints the whole report and `--emit-yaml` only the YAML; they exclude each other. These options replace a value
of the preset or file: `--host`, `--samplerate-hz`, `--capture-rate-hz`, `--chunksize`, `--queuelimit`,
`--channel-count`, `--resampler`, `--biquad-count-per-ch`, `--fir-taps-per-ch`, `--safe-cpu-ceiling-pct`,
`--limiter-dbfs` and `--single-core-mflops`. Write a negative number with `=`, as in `--limiter-dbfs=-2`.

The file for `--input` holds the same fields, and `eq`. Fields left out have defaults: a Pi 4 with two channels at
48 kHz, 1024 x 4, `Balanced`, no filters.

```json
{"host": "custom", "single_core_mflops": 3000, "is_sbc": false, "capture_rate_hz": 44100, "biquad_count_per_ch": 6,
 "eq": [{"type": "Peaking", "freq_hz": 63.0, "q": 2.0, "gain_db": -4.0}]}
```

From Python: `analyze(config)`, `analyze_preset(name)`, `auto_tune(config)`, `stage_loads(config)`,
`latency_breakdown(config)`, `build_camilladsp_config(config)` and `emit_camilladsp_yaml(config)`. All take a dict and
raise `ResamplerBudgetError` for an unsafe one. The last two write the configuration exactly as asked and do not judge
its CPU load; the command emits the recommended one.

## The model

### CPU (estimate)

| Host | MFLOPS of one core | Wake-up per chunk | Single-board |
| --- | --- | --- | --- |
| `raspberry_pi_4` | 1000 | 60 us | yes |
| `raspberry_pi_5` | 2500 | 40 us | yes |
| `intel_n100_minipc` | 4000 | 25 us | no |
| `x86_quad_core_desktop` | 10000 | 15 us | no |
| `custom` | yours, above 0 | 60 us | yes, unless `is_sbc` is false |

These figures are assumptions. The load is the sum of the stages below, in percent of one core:

| Stage | Flops per channel and frame at `samplerate_hz` |
| --- | --- |
| Resampler | 2 * sinc length * interpolation points: Fast 128 * 2, Balanced 192 * 3, Accurate 256 * 4. 0 if the rates match |
| Biquads | 9 for each |
| FIR, partitioned FFT with chunks of N | (2 * 2.5 * 2N * log2(2N) + 8 * ceil(taps / N) * (N + 1)) / N |
| Limiter and sample formats | 8 + 20 |
| ALSA and OS overhead | no flops: wake-up time / chunk period, so half as much for twice the chunk |

The costs per operation come from the [DSP pipeline budget engine](dsp-pipeline-budget-engine.md), which also covers
memory, mixers and compressors.

### Latency

| Part | Formula |
| --- | --- |
| ALSA buffer | chunksize * queuelimit / samplerate |
| Queue depth | chunksize * (queuelimit - 1) / samplerate. Part of the buffer, not added again |
| Resampler | half the sinc length / capture rate |
| FIR, taken as linear phase | (taps - 1) / (2 * samplerate) |
| Round trip | buffer + resampler + FIR |

Converters, drivers and wireless links are not included; see the [latency and codec advisor](latency-codec-advisor.md).

### Classification

| Class | When |
| --- | --- |
| `XRUN_RISK_OVERLOAD` | CPU above 80 %, a chunk shorter than 1 ms, or a buffer shorter than 2 ms |
| `TIGHT_MARGIN_WARN` | CPU above `safe_cpu_ceiling_pct` (60 unless set), or a buffer under 5 ms on a single-board computer |
| `SAFE_HEADROOM` | everything else |

A value exactly on a threshold does not trip it. The first class that applies wins.

### Auto-tuning

A safe configuration is kept. Otherwise the chunksize is first doubled until the buffer is healthy. Then these steps
are taken in order until the CPU fits, leaving out any that does not lower it: chunksize 1024, `Accurate` to `Balanced`,
48 kHz inside, `Balanced` to `Fast`, chunksize 2048, chunksize 4096.

Going to 48 kHz keeps the length of a FIR filter in time, so it has fewer taps. **FIR and raw biquad coefficients are
made for one sample rate: make them again for the new one.** Channels, filters, the queue and the limiter are never
changed. If no step is enough, `converged` is false and there is no YAML.

## The YAML

It has the devices, the resampler if the rates differ, the `eq` cuts and a limiter last on every output. It is read back
and must pass the [DSP linter](dsp-linter.md) with 0 violations and 0 warnings. The linter does not look at the
resampler, chunksize or queue; this engine checks those itself. Both device names are placeholders.

**It is not a complete crossover.** Channels go straight through, one to one. Budgeted biquads that are not in `eq`, and
FIR filters, are listed in `yaml_omits` and at the top of the YAML. Do not connect a tweeter or a ported sub before its
high-pass is in.

## Safety bounds

Anything outside is refused, never clamped. So are unknown fields, NaN, infinities and numbers given as text.

| Value | Allowed |
| --- | --- |
| `samplerate_hz`, `capture_rate_hz` | 44100, 48000, 88200, 96000, 176400, 192000 |
| `chunksize` | a power of two from 64 to 16384 |
| `queuelimit` | 1 to 16 |
| `channel_count` | 1 to 32 |
| `biquad_count_per_ch` | 0 to 128, and no fewer than the `eq` entries |
| `fir_taps_per_ch` | 0 to 131072 |
| `safe_cpu_ceiling_pct` | above 0, at most 90 |
| `limiter_dbfs` | -12.0 to -0.1, default -1.0 |
| `eq` | at most 16 of `Peaking`, `Lowshelf`, `Highshelf`; gain -24 to 0 dB; Q 0.1 to 10, shelves at most 0.7071 |
| `resampler` | `None`, `Fast`, `Balanced`, `Accurate`; `None` only if the two rates match |

## Tests

```bash
python3 -m unittest tests/resampler_cpu_budget_engine.py
```
