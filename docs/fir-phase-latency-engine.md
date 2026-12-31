# FIR phase, pre-ringing and latency engine

A long linear-phase FIR filter looks perfect on a graph: any magnitude, no phase shift. It pays with time. It delays everything by half its
length, and in the bass it can be heard ringing **before** the note. This engine tells you what a FIR filter in CamillaDSP costs, whether it
is long enough for the job, and when a plain IIR filter is the better choice.

You need Python 3 and nothing else. It is read-only: no device is opened, nothing is played, written or applied. Everything is
**calculated from the values you enter**, so measure before you play loud.

## Quick start

From the repository root:

<!-- exit 0 -->
```sh
python3 -m garage_audio.fir_phase_latency_engine --preset music_65k_taps_linear_bass_prering_and_latency_warn
```

```text
WARN: music_65k_taps_linear_bass_prering_and_latency_warn
  FIR              65536 taps, linear_phase, 48000 Hz
  FIR delay        682.66 ms
  Buffer delay     42.67 ms (chunksize 1024)
  Total delay      725.32 ms, budget 500 ms (music_only)
  Resolution       0.73 Hz per bin
  Taps needed      2400 for 80 Hz
  Pre-ringing      25.00 ms
  Most linear taps 43905 in this budget
Flags:
  LATENCY_BUDGET_EXCEEDED_WARN
  LINEAR_PHASE_LOW_FREQ_PRERING_WARN
  MINIMUM_PHASE_IIR_RECOMMENDED
  HARD_SAFETY_BOUNDS_VERIFIED
Recommendations:
  - Use minimum-phase filters, which add no bulk delay.
  - Use minimum-phase IIR filters for bass and sub crossovers below 150 Hz, and linear-phase FIR only above 300 Hz.
dsp_linter: pass, 0 violations, 0 warnings
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

## FIR or IIR

| | Minimum-phase IIR (`Biquad`, `BiquadCombo`) | Linear-phase FIR (`Conv`) |
|---|---|---|
| Bulk delay | None | Half the filter: (N - 1) / (2 fs) |
| Phase | Shifts around each corner, like an analog crossover | Constant delay, no phase shift |
| Ringing | Only after the sound, where it is masked well | Half before the sound, where it is masked badly |
| Bass resolution | Works at any frequency with a few coefficients | Needs four periods of the lowest frequency |
| Best for | Bass, sub crossovers, room modes, TV, live sound | Mid and high band, music only |

A FIR filter can also be minimum phase. It then has no bulk delay either, but it still needs enough taps for the bass. Mixed phase is
in between: this engine counts a quarter of the filter length, half of what linear phase takes.

"No bulk delay" does not mean no delay at all. An IIR or minimum-phase filter has group delay near its corner frequencies. The
[group delay advisor](group-delay-advisor.md) covers that.

## Why 65536 linear-phase taps are too many

The output above shows both problems at 48 kHz:

- **It is late.** 65535 / 96000 s is 682.66 ms. A TV picture would be two thirds of a second ahead of the sound. Even for music alone, play and
  volume changes in the DSP feel broken.
- **It rings before the bass.** A steep linear-phase crossover at 80 Hz rings for about two periods, 25 ms, before a kick drum. The ear
  masks only a few milliseconds before a sound, so the kick gets a soft swell in front of it.

Fewer taps solve the first problem and not the second: any linear-phase filter with enough resolution for 80 Hz can ring ahead of it. Use
IIR filters for crossovers below 150 Hz.

A TV needs a total below 45 ms, and the default chunksize of 1024 already takes 42.67 ms of that. A minimum-phase filter still fits:

<!-- exit 0 -->
```sh
python3 -m garage_audio.fir_phase_latency_engine --preset tv_lipsync_minimum_phase_iir_safe
```

```text
PASS: tv_lipsync_minimum_phase_iir_safe
  FIR              4096 taps, minimum_phase, 48000 Hz
  FIR delay        0.00 ms
  Buffer delay     42.67 ms (chunksize 1024)
  Total delay      42.67 ms, budget 45 ms (tv_lipsync)
  Resolution       11.72 Hz per bin
  Taps needed      2400 for 80 Hz
  Pre-ringing      0.00 ms
  Most linear taps 225 in this budget
Flags:
  FIR_CONFIG_OPTIMAL
  HARD_SAFETY_BOUNDS_VERIFIED
dsp_linter: pass, 0 violations, 0 warnings
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

The 45 ms are strict on purpose. ITU-R BT.1359 gives 45 ms as the limit of detectability for sound that is **early** and 125 ms for sound that is
**late**, and a filter makes sound late. The budget leaves room for what is not counted here, such as the source and the sound device. If
the TV itself delays the picture, see [the latency and codec advisor](latency-codec-advisor.md#lip-sync).

## Where 2048 linear-phase taps shine

From 300 Hz up a short filter is enough. It takes 21 ms, and its pre-ringing is so short that it is usually masked:

<!-- exit 0 -->
```sh
python3 -m garage_audio.fir_phase_latency_engine --preset mid_high_2048_tap_linear_phase_optimal
```

```text
PASS: mid_high_2048_tap_linear_phase_optimal
  FIR              2048 taps, linear_phase, 48000 Hz
  FIR delay        21.32 ms
  Buffer delay     42.67 ms (chunksize 1024)
  Total delay      63.99 ms, budget 500 ms (music_only)
  Resolution       23.44 Hz per bin
  Taps needed      640 for 300 Hz
  Pre-ringing      0.00 ms
  Most linear taps 43905 in this budget
Flags:
  FIR_CONFIG_OPTIMAL
  HARD_SAFETY_BOUNDS_VERIFIED
dsp_linter: pass, 0 violations, 0 warnings
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

This is good for music through a mid-high crossover: both drivers stay in phase through the overlap. Keep the bass on IIR
filters, and delay it by the same 21.32 ms, or the bass arrives first.

## Garage bass and live PA

For a microphone the total has to stay below 12 ms, or the voice from the speakers disturbs the person who speaks. 512 taps with a small
buffer are fast enough, but each bin is almost 94 Hz wide, so the filter cannot shape 80 Hz:

<!-- exit 0 -->
```sh
python3 -m garage_audio.fir_phase_latency_engine --preset live_pa_512_tap_insufficient_sub_resolution_warn
```

```text
WARN: live_pa_512_tap_insufficient_sub_resolution_warn
  FIR              512 taps, minimum_phase, 48000 Hz
  FIR delay        0.00 ms
  Buffer delay     5.33 ms (chunksize 128)
  Total delay      5.33 ms, budget 12 ms (live_mic_pa)
  Resolution       93.75 Hz per bin
  Taps needed      2400 for 80 Hz
  Pre-ringing      0.00 ms
  Most linear taps 641 in this budget
Flags:
  INSUFFICIENT_TAP_RESOLUTION_WARN
  HARD_SAFETY_BOUNDS_VERIFIED
Recommendations:
  - Shaping 80 Hz needs 2400 taps, not 512: use an IIR filter there, or 2400 minimum-phase taps.
dsp_linter: pass, 0 violations, 0 warnings
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

An IIR high-pass or crossover does this job at once and with hardly any CPU load. In a garage the bass problems are mostly room modes, which are
close to minimum phase themselves, so a minimum-phase cut also shortens their ringing. Choose the cuts with the
[multi-mic spatial averaging engine](multi-mic-spatial-averaging-engine.md).

With the default chunksize the buffer alone is over this budget, whatever the filter:

<!-- exit 0 -->
```sh
python3 -m garage_audio.fir_phase_latency_engine --num-taps 512 --phase-mode minimum_phase \
  --lowest-target-freq-hz 1000 --use-case live_mic_pa
```

```text
WARN: input
  FIR              512 taps, minimum_phase, 48000 Hz
  FIR delay        0.00 ms
  Buffer delay     42.67 ms (chunksize 1024)
  Total delay      42.67 ms, budget 12 ms (live_mic_pa)
  Resolution       93.75 Hz per bin
  Taps needed      192 for 1000 Hz
  Pre-ringing      0.00 ms
  Most linear taps none in this budget
Flags:
  LATENCY_BUDGET_EXCEEDED_WARN
  MINIMUM_PHASE_IIR_RECOMMENDED
  HARD_SAFETY_BOUNDS_VERIFIED
Recommendations:
  - The buffer alone takes 42.67 ms, more than the budget of 12 ms: use a chunksize of 256 or less.
dsp_linter: pass, 0 violations, 0 warnings
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

A smaller chunksize needs a faster computer: check for dropouts at low volume first.

## What is calculated

N is the number of taps, fs the sample rate, C the chunksize and f the lowest frequency the filter has to shape.

| Value | Formula | N 2048, fs 48000, C 1024, f 300 |
|---|---|---|
| FIR delay, linear phase | 1000 (N - 1) / (2 fs) | 21.32 ms |
| FIR delay, mixed phase | 0.25 * 1000 (N - 1) / fs | 10.66 ms |
| FIR delay, minimum phase | 0 | 0 ms |
| Buffer delay | 2000 C / fs | 42.67 ms |
| Bin resolution | fs / N | 23.44 Hz |
| Taps needed | 4 fs / f, rounded up | 640 |
| Pre-ringing, linear phase with f below 150 Hz | the smaller of FIR delay and 2000 / f | 0 ms |

`max_linear_phase_taps` is the largest N that fits the budget with this buffer, at most 131072. It is `none`, or `null` in JSON, if not even 64 taps
fit.

| Use case | Budget |
|---|---|
| `music_only` | 500 ms |
| `tv_lipsync` | 45 ms |
| `live_mic_pa` | 12 ms |

| Flag | Meaning |
|---|---|
| `FIR_CONFIG_OPTIMAL` | Inside the budget, enough taps, no pre-ringing in the bass |
| `LATENCY_BUDGET_EXCEEDED_WARN` | The total is above the budget |
| `INSUFFICIENT_TAP_RESOLUTION_WARN` | Fewer taps than the lowest frequency needs |
| `LINEAR_PHASE_LOW_FREQ_PRERING_WARN` | Linear phase below 150 Hz |
| `MINIMUM_PHASE_IIR_RECOMMENDED` | Too late, or pre-ringing in the bass |
| `HARD_SAFETY_BOUNDS_VERIFIED` | On every result that is not refused |

## Presets

<!-- exit 0 -->
```sh
python3 -m garage_audio.fir_phase_latency_engine --list-presets
```

```text
tv_lipsync_minimum_phase_iir_safe                    pass     TV sound with a minimum-phase filter inside the 45 ms budget
music_65k_taps_linear_bass_prering_and_latency_warn  warn     65536 linear-phase taps for an 80 Hz crossover: late, and it rings before the bass
mid_high_2048_tap_linear_phase_optimal               pass     2048 linear-phase taps from 300 Hz up, bi-amped with the tweeter from 1800 Hz
live_pa_512_tap_insufficient_sub_resolution_warn     warn     Live microphone with 512 taps: fast enough, but too short to shape 80 Hz
unsafe_biamp_500hz_tweeter_xover                     refused  A bi-amped tweeter from 500 Hz, below the 800 Hz floor
unsafe_262k_taps_excessive                           refused  262144 taps, twice the limit
```

An option replaces the value of the preset, for example `--preset mid_high_2048_tap_linear_phase_optimal --num-taps 4096`. Add `--json` for all
values. `--help` lists the options.

## CamillaDSP configuration

`--emit-yaml` prints a configuration that protects the drivers with minimum-phase IIR filters and only cuts. **It does not contain your FIR
filter**, and nothing is applied:

<!-- exit 0 -->
```sh
python3 -m garage_audio.fir_phase_latency_engine --preset live_pa_512_tap_insufficient_sub_resolution_warn --emit-yaml
```

```text
# Cut-only minimum-phase IIR protection for CamillaDSP. It has no FIR filter. Not applied.
# Set the devices before use. Outputs: main 0 and 1
devices:
  samplerate: 48000
  chunksize: 128
  volume_limit: 0.0
  capture: {"type": "Stdin", "channels": 2, "format": "F32_LE"}
  playback: {"type": "Stdout", "channels": 2, "format": "F32_LE"}
filters:
  subsonic_highpass: {"type": "Biquad", "parameters": {"type": "Highpass", "freq": 40.0, "q": 0.7071}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -3.0}}
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["subsonic_highpass", "limiter"]}
```

With `--is-biamp-tweeter` there are four outputs: woofers on 0 and 1, tweeters on 2 and 3, with an LR4 crossover at `--tweeter-hpf-hz`. Set the
devices before use. If you add a `Conv` filter, put it before the limiter, make sure that it has no gain above 0 dB, and keep the
high-passes. The [DSP linter](dsp-linter.md) cannot check coefficients in a file and says so.

## Hard safety bounds

These are refused with exit status 2 and never adjusted. Every other result has exit status 0, also one with warnings.

<!-- exit 2 -->
```sh
python3 -m garage_audio.fir_phase_latency_engine --preset unsafe_biamp_500hz_tweeter_xover
```

```text
refused: tweeter_hpf_hz: must be a finite number from 800 to 20000 Hz (tweeter protection)
```

- `--allow-unsafe-tweeter-xover`, always
- a bi-amped tweeter without a high-pass, or with one below 800 Hz
- fewer than 64 or more than 131072 taps, or a number of taps that is not whole
- a sample rate other than 44100, 48000, 88200, 96000 or 192000 Hz
- an unknown phase mode or use case
- a lowest target below 15 Hz, or at or above the sample rate / 2.2
- a chunksize outside 64 to 8192
- a limiter outside -12.0 to -0.1 dBFS
- a subsonic high-pass below 18 Hz, or for a ported box below 0.75 times its tuning. Without `--sub-hpf-hz` it is set to that floor.
- a ported box without its tuning `--fb-hz`, or with one outside 10 to 120 Hz
- NaN, infinity, unknown fields, and options that contradict each other

The limiter is the last filter of every output. The emitted text is read back and must pass the linter with 0 violations and 0 warnings, or
nothing is returned. Read [safety invariants](guides/safety-invariants.md) before you load any configuration.

## From Python

```python
from garage_audio.fir_phase_latency_engine import analyze

report = analyze({'num_taps': 4096, 'phase_mode': 'linear_phase', 'lowest_target_freq_hz': 300.0,
                  'use_case': 'tv_lipsync', 'dsp_chunksize_samples': 256})
print(report['flags'], report['latency']['max_linear_phase_taps'])
```

A refusal raises `FirPhaseLatencyError` with a stable `code`.

## Related pages

- [DSP pipeline budget engine](dsp-pipeline-budget-engine.md): whether the computer keeps up
- [Active speaker bi-amp alignment engine](active-speaker-biamp-alignment-engine.md): delays and polarity of an active crossover
- [Crossover advisor](crossover-advisor.md): which frequency and slope
- [Latency and codec advisor](latency-codec-advisor.md): the delay of the whole chain
