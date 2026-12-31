# FIR convolution, pre-ringing and lip-sync latency engine

Should the room correction be IIR, minimum-phase FIR or linear-phase FIR? This engine judges a planned correction before you build it:
what it can resolve in the bass, whether it can ring before a transient, what it costs one CPU core, and whether the sound still fits the
picture. It also prints a cut-only CamillaDSP configuration with biquads. The code is in
`garage_audio/fir_convolution_latency_engine.py` (standard library only).

It is read-only: it plays nothing, opens no audio device, uses no network and applies nothing.

Related pages: the [pipeline budget engine](dsp-pipeline-budget-engine.md) budgets a whole pipeline with crossovers and resampler, and the
[latency and codec advisor](latency-codec-advisor.md) covers the way from the player to the DSP.

## Which filter

| | IIR biquads | Minimum-phase FIR | Linear-phase FIR | Hybrid |
|---|---|---|---|---|
| `phase_mode` | `iir_biquad_only` | `minimum_phase` | `linear_phase` | `hybrid_min_bass_lin_mid` |
| Extra constant delay | none | none | (N - 1) / (2 fs) | (N - 1) / (2 fs) |
| Pre-ringing in the bass | no | no | **yes** | no |
| CPU load | very low | rises with taps | rises with taps | rises with taps |
| Good for | room modes, TV, live | detailed correction, TV | phase above the bass, music only | phase above the bass, music only |

**Start with IIR.** A room mode is close to a minimum-phase resonance, so a biquad cut with the same frequency and Q shortens its ringing as
well as its level. A FIR filter is worth its cost when the correction has more detail than a few biquads can hold.

"No extra delay" means no constant delay of the whole signal. IIR and minimum-phase filters still have some group delay near the
frequencies they change, as the resonance they correct does.

## Quick start

Run every command from the root of the checkout. The outputs on this page are complete, and the tests compare them with what the engine
prints.

```sh
python3 -m garage_audio.fir_convolution_latency_engine --list-presets
```

```text
spotify_iir_low_latency_48k           PASS     Spotify with biquads only on a Pi 4
garage_tv_lipsync_check_min_phase     PASS     TV sound with a minimum-phase FIR on a mini PC
heavy_16k_linear_fir_prering_warning  FAIL     TV sound with a 16384-tap linear-phase FIR: pre-ringing and late sound
raspberry_pi_96k_cpu_budget_check     WARN     Four long minimum-phase FIR filters at 96 kHz on a Pi 4
unsafe_non_pow2_chunksize             REFUSED  A chunksize of 1000, which is refused
unsafe_positive_fir_gain              REFUSED  A FIR filter with 3 dB of gain, which is refused
```

The exit status is 0 for PASS and WARN, 1 for FAIL and 2 for invalid or unsafe input. Add `--json` for all values, or `--yaml` for only the
configuration; the exit status stays that of the report.

## Why linear-phase bass EQ is a problem

```sh
python3 -m garage_audio.fir_convolution_latency_engine --preset heavy_16k_linear_fir_prering_warning
```

```text
FAIL: linear_phase, 16384 taps, 48000 Hz, chunksize 1024, 2 channels
Resolution: 2.930 Hz; at 42 Hz peaks up to Q 14.3; 3 Hz needs 16000 taps
Pre-ringing: 16.67 ms at 30 Hz, AUDIBLE RISK
CPU (estimate): 2.9 % of one core of raspberry_pi_4, OK
Latency:
  source_codec_ms          10.000 ms
  pipewire_buffer_ms       10.667 ms
  camilladsp_chunk_ms      21.333 ms
  fir_group_delay_ms      170.656 ms
  dac_ms                    1.000 ms
  total_ms                213.657 ms
  pass  music_streaming (at most 500 ms)
  FAIL  garage_tv_video (at most 45 ms) <- selected
  FAIL  live_mic_or_gaming (at most 20 ms)
[FAIL] LATENCY_BUDGET_EXCEEDED: 213.66 ms is above the 45 ms of garage_tv_video.
[WARN] AUDIBLE_PRERINGING_RISK: Linear phase down to 30 Hz rings 16.67 ms or more before a transient; pre-masking hides about 4 ms.
Advice: Without the FIR group delay the total is 43.00 ms: use minimum_phase or iir_biquad_only.
Advice: Use minimum_phase or iir_biquad_only below the Schroeder frequency (about 200 Hz in a garage).
The CPU load is a model estimate, not a measurement on the hardware.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
```

**The sound is late.** A linear-phase filter is symmetrical, so its peak is in the middle and everything waits for it: 16384 taps at 48 kHz
are 1000 x 16383 / 96000 = 170.66 ms. A faster CPU does not change that. Fewer taps would, but then the bass resolution is gone: the step of
the filter is fs / N, and 3 Hz at 48 kHz needs 16000 taps. Long enough for room modes and short enough for TV is not possible with linear
phase.

**The bass rings before the beat.** The symmetrical filter puts half of its ringing before the transient. The engine takes half a period of
the lowest corrected frequency, 1000 / (2 f) ms, as the shortest time this can last, and compares it with about 4 ms of pre-masking. That is
16.67 ms at 30 Hz. Narrow filters ring for many periods, so the real pre-ringing can be much longer, up to half of the filter.

`AUDIBLE_PRERINGING_RISK` is raised for every linear-phase correction below 200 Hz. Half a period reaches 4 ms at 125 Hz, so from 125 to
200 Hz the flag is a precaution for narrow filters; `exceeds_pre_masking` in the JSON is the strict comparison.

The hybrid has minimum phase in the bass and linear phase above, so it does not raise the flag. It has the **same delay** as linear phase,
because the bass has to wait for the delayed mid band. It is no solution for TV.

## TV sound

The same number of taps with minimum phase, on shorter buffers:

```sh
python3 -m garage_audio.fir_convolution_latency_engine --preset garage_tv_lipsync_check_min_phase
```

```text
PASS: minimum_phase, 16384 taps, 48000 Hz, chunksize 256, 2 channels
Resolution: 2.930 Hz; at 42 Hz peaks up to Q 14.3; 3 Hz needs 16000 taps
Pre-ringing: none in the bass with this phase mode
CPU (estimate): 2.0 % of one core of mini_pc_x86, OK
Latency:
  source_codec_ms          10.000 ms
  pipewire_buffer_ms       10.667 ms
  camilladsp_chunk_ms       5.333 ms
  fir_group_delay_ms        0.000 ms
  dac_ms                    1.000 ms
  total_ms                 27.000 ms
  pass  music_streaming (at most 500 ms)
  pass  garage_tv_video (at most 45 ms) <- selected
  FAIL  live_mic_or_gaming (at most 20 ms)
The CPU load is a model estimate, not a measurement on the hardware.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
```

The total is `source_codec_ms + pipewire_buffer_ms + camilladsp_chunk_ms + fir_group_delay_ms + dac_ms`. The targets are:

| `use_case` | At most | Why |
|---|---|---|
| `music_streaming` | 500 ms | only the reaction to play and pause |
| `garage_tv_video` | 45 ms | lip sync |
| `live_mic_or_gaming` | 20 ms | hearing yourself, reacting to a game |

The 45 ms come from ITU-R BT.1359, where they are the detection threshold for sound that is **early**. For sound that is late, which is what
a DSP causes, the recommendation gives about 125 ms. The engine uses 45 ms as a strict target in both directions, which leaves room for what it does not
know, such as the delay of the player. If the TV can delay its picture, more is possible.

What the total does not hold:

- **More CamillaDSP buffers.** The engine counts one chunk. The configuration has `queuelimit: 2`, and ALSA has buffers of its own, so the
  real delay can be a few chunks. The [pipeline budget engine](dsp-pipeline-budget-engine.md) counts `chunksize x queuelimit`.
- **Channel delays.** `delays_ms` is reported apart, with a warning if the largest one breaks the budget.
- **The picture.** A TV that shows the picture late makes late sound fit better.

Measure the result with a clap in a video before you trust it.

## Spotify

```sh
python3 -m garage_audio.fir_convolution_latency_engine --preset spotify_iir_low_latency_48k
```

```text
PASS: iir_biquad_only, 48000 Hz, chunksize 256, 2 channels
Resolution: not limited by taps (biquads)
Pre-ringing: none in the bass with this phase mode
CPU (estimate): 1.6 % of one core of raspberry_pi_4, OK
Latency:
  source_codec_ms         150.000 ms
  pipewire_buffer_ms       21.333 ms
  camilladsp_chunk_ms       5.333 ms
  fir_group_delay_ms        0.000 ms
  dac_ms                    1.000 ms
  total_ms                177.666 ms
  pass  music_streaming (at most 500 ms) <- selected
  FAIL  garage_tv_video (at most 45 ms)
  FAIL  live_mic_or_gaming (at most 20 ms)
The CPU load is a model estimate, not a measurement on the hardware.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
```

The delay does not matter for music, so the small chunk is only a convenience. Choose a larger one if you hear dropouts. The codec, PipeWire
and DAC times of the presets are assumptions; use your own.

## CPU: Raspberry Pi or mini PC

```sh
python3 -m garage_audio.fir_convolution_latency_engine --preset raspberry_pi_96k_cpu_budget_check
```

```text
WARN: minimum_phase, 131072 taps, 96000 Hz, chunksize 512, 4 channels
Resolution: 0.732 Hz; at 40 Hz peaks up to Q 54.6; 3 Hz needs 32000 taps
Pre-ringing: none in the bass with this phase mode
CPU (estimate): 85.2 % of one core of raspberry_pi_4, WARN
Latency:
  source_codec_ms         150.000 ms
  pipewire_buffer_ms       21.333 ms
  camilladsp_chunk_ms       5.333 ms
  fir_group_delay_ms        0.000 ms
  dac_ms                    1.000 ms
  total_ms                177.666 ms
  pass  music_streaming (at most 500 ms) <- selected
  FAIL  garage_tv_video (at most 45 ms)
  FAIL  live_mic_or_gaming (at most 20 ms)
[WARN] CPU_WARN: The estimated load of 85.2 % of one core is above 70 %: little headroom is left.
Advice: Use a larger chunksize, fewer taps, a lower sample rate or IIR filters, and measure the real load.
The CPU load is a model estimate, not a measurement on the hardware.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
```

This is **an estimate, not a benchmark**. The model is partitioned overlap-save convolution, with partitions of one chunk, from the
[pipeline budget engine](dsp-pipeline-budget-engine.md): per chunk and channel two real FFTs of twice the chunk (2.5 n log2 n operations
each) and 8 operations per bin and partition. Added are 9 operations per biquad, 8 for the limiter and 20 for the sample formats, per sample
and channel, and a fixed cost for each wake-up.

| `cpu_platform` | Effective single-core speed | Wake-up per chunk |
|---|---|---|
| `mini_pc_x86` | 4000 MFLOPS | 25 us |
| `raspberry_pi_4` | 1000 MFLOPS | 60 us |
| `low_power_sbc` | 400 MFLOPS | 100 us |

All of these are assumptions. Above 70 % is a warning, above 90 % is critical and fails. The load can be above 100 %.

- Twice the sample rate is twice the load, **and** needs twice the taps for the same resolution. At 48 kHz with 65536 taps the example has
  the same bass resolution at about a quarter of the FIR load.
- Each channel has its own filter, so the load rises with the channels.
- For long filters, twice the chunk is almost half the load, and twice the chunk latency.
- On a Pi 4, a stereo FIR filter of 16384 taps at 48 kHz is estimated at about 3 %. Latency and pre-ringing are its problem, not the CPU.

CamillaDSP reports its processing load. Check it on your hardware while music plays.

## The configuration

```sh
python3 -m garage_audio.fir_convolution_latency_engine --preset spotify_iir_low_latency_48k --yaml
```

```yaml
# IIR chain, 2 channels at 48000 Hz, chunksize 256.
# Replace both device names, and set the format and channel counts of your interface.
# Every channel is full range: add your crossover and protective high-passes for active speakers.
# Never boost, and never remove the limiter.
---
devices:
  samplerate: 48000
  chunksize: 256
  queuelimit: 2
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  eq_1:
    type: Biquad
    parameters:
      type: Peaking
      freq: 42.0
      q: 4.0
      gain: -6.0
  eq_2:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 90.0
      q: 0.7
      gain: -2.0
  limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0]
    names: [eq_1, eq_2, limiter]
  - type: Filter
    channels: [1]
    names: [eq_1, eq_2, limiter]
```

Read this before you use it:

- **It never holds the FIR filter.** The engine has no coefficients. For the FIR modes the YAML is the IIR alternative, and a comment in it
  says so. Its EQ is the `eq` list of the plan, not a conversion of the FIR filter.
- Channel n goes to output n at full range. Active speakers and subwoofers need their crossover and protective high-passes.
- Both device names are placeholders. Nothing is applied.
- It is linted with `garage_audio.dsp_linter` and refused unless there are no violations and no warnings.

## Your own plan

```json
{
  "sample_rate_hz": 48000,
  "num_taps": 16384,
  "chunksize": 256,
  "channels": 2,
  "phase_mode": "minimum_phase",
  "target_modal_hz": 38.0,
  "lowest_corrected_hz": 25.0,
  "cpu_platform": "raspberry_pi_4",
  "use_case": "garage_tv_video",
  "source_codec_ms": 10.0,
  "pipewire_buffer_ms": 10.667,
  "dac_ms": 1.0,
  "fir_gain_db": -3.0,
  "eq": [{"type": "Peaking", "freq_hz": 38.0, "q": 5.0, "gain_db": -6.0}],
  "limiter_dbfs": -1.0,
  "delays_ms": [0.0, 0.5]
}
```

Save it as `plan.json` and run `python3 -m garage_audio.fir_convolution_latency_engine --input plan.json`. A field that is left out has a
default, except `num_taps`, which the FIR modes need.

In the JSON report, `max_resolvable_q_at_target` is `target_modal_hz / df_hz`. A peak of quality Q is f / Q wide, and counts as resolved if
that is at least one step of the filter. A narrower mode needs more taps or a biquad. `min_taps_needed` is always for steps of 3 Hz.
With `iir_biquad_only` the taps are ignored and the resolution is `null`.

From Python, `analyze(plan)` returns the same report, and `build_camilladsp_config(plan)` the configuration.

## Safety bounds

Values outside are refused with exit status 2. Nothing is clamped.

| Value | Allowed |
|---|---|
| `sample_rate_hz` | 44100, 48000, 88200, 96000, 192000 |
| `chunksize` | a power of two from 16 to 65536 |
| `num_taps` | 64 to 262144 for the FIR modes |
| `channels` | 1 to 32 |
| `fir_gain_db` and EQ gain | -24 to 0 dB, never a boost |
| EQ | at most 16 of `Peaking` (Q 0.1 to 10), `Lowshelf` and `Highshelf` (Q 0.1 to 0.7071) |
| `limiter_dbfs` | -12 to -0.1 dBFS |
| `delays_ms` | 0 to 20 ms, one for each channel |
| Latency parts | 0 to 5000 ms |
| Frequencies | 10 to 20000 Hz |

NaN, infinities, booleans or texts instead of numbers, unknown choices and unknown fields are refused too. Two presets show it:

```sh
python3 -m garage_audio.fir_convolution_latency_engine --preset unsafe_non_pow2_chunksize
```

```text
error: chunksize: must be a power of two
```

```sh
python3 -m garage_audio.fir_convolution_latency_engine --preset unsafe_positive_fir_gain
```

```text
error: fir_gain_db: must be a number from -24 to 0 dB (a correction only cuts)
```
