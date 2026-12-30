# FIR filter engine

An FIR filter can do what a biquad cannot: cut a band without turning the phase. It can also do harm that a biquad does not. A steep linear-phase
filter in the bass plays a swell **before** every kick, a long one makes the sound late for the picture, a short one does nothing at 40 Hz, and a
kernel from another tool that was never normalized pushes the DAC and the amplifier into clipping. None of this can be seen in a list of 4095 numbers.

This engine designs cut-only FIR filters, judges any kernel you give it, and prints a CamillaDSP configuration only for a kernel that did not fail. The
code is in `garage_audio/fir_filter_engine.py` (standard library only) and is used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it plays nothing, writes no file, opens no device or network connection and applies nothing. Every JSON report is marked
`"applied": false` and `"live_sound_changed": false`.

**It is a calculation and not a measurement.** Read the [limits of the model](#limits-of-the-model) too.

## When to use it

| You want to | Look at |
|---|---|
| Protect the tweeter of an active bi-amp speaker without phase distortion | [A tweeter high-pass](#a-tweeter-high-pass-pass) |
| Low-pass a subwoofer without making it late for the picture | [Minimum phase](#the-same-filter-with-minimum-phase-pass), `min_phase_80hz_sub_lpf_safe` |
| Filter the TV or AirPlay speakers with little delay | [Latency](#latency), `low_latency_tv_fir_safe` |
| Find out why kicks sound smeared or "sucked in" after a room correction | [Pre-ringing](#a-steep-low-pass-that-pre-rings-warn) |
| Check a kernel from another tool before it clips a DAC or an amplifier | [A kernel with a boost](#a-kernel-with-a-boost-fail) |
| Put the result into CamillaDSP | [CamillaDSP workflow](#camilladsp-workflow) |

Other pages look at the same system from another side: the [crossover advisor](crossover-advisor.md) finds the crossover frequency, the
[active bi-amp crossover guide](guides/active-biamp-crossover-guide.md) shows how to commission it, the [group delay advisor](group-delay-advisor.md)
covers biquads that are late in the bass, and the [latency and codec advisor](latency-codec-advisor.md) the delay of the whole chain.

## Quickstart

Run every command from the root of the checkout. The outputs are complete and unchanged; a test runs every example on this page and compares it.

### A tweeter high-pass: PASS

A linear-phase high-pass at 2 kHz for the tweeter of an active speaker:

```sh
python3 -m garage_audio.fir_filter_engine analyze --preset linear_phase_2k_tweeter_hpf_safe; echo "exit $?"
```

```text
FIR filter: PASS (linear_phase_2k_tweeter_hpf_safe)
  Filter        highpass, 2000 Hz, linear phase, kaiser window, 0 dB
  Kernel        255 taps at 48000 Hz, linear_phase, resolves 188.2 Hz
  Highest gain  0.000 dB at 2356 Hz
  Latency       2.65 ms to the main peak, 2.65 ms with the delay
  Before peak   4.01 % of the energy (-14.0 dB), 1.88 ms
  Load          5.7 MFLOPS, 0.38 % of a Raspberry Pi 4 core, 64 KB, 1 x 1024
Checks:
  [PASS] CUT_ONLY_OK: The highest gain is 0.000 dB, at 2356 Hz.
  [PASS] TWEETER_HPF_OK: The kernel falls below 800 Hz as a tweeter needs.
  [PASS] PRERINGING_OK: 4.01 % of the energy and 1.88 ms above -60 dB come before the main peak.
  [PASS] TAPS_OK: 255 taps resolve 188.2 Hz, for a corner at 2000 Hz.
  [PASS] LIMITS_OK: The limiter at -1 dBFS, the delay of 0 ms and the play cap of 120 min are within the safe bounds.
Read-only: nothing was changed and no sound was played. This is a calculation and not a measurement. Check any configuration before you load it, and start with the amplifiers turned down.
exit 0
```

- **Highest gain** is searched from 0 Hz to half the sample rate, also between the points of the transform.
- **Latency** is the time to the highest tap. All frequencies are late by the same time, so the phase between them stays intact.
- **Before peak** is what arrives before the highest tap. For a linear-phase kernel this is the pre-ringing.
- `TWEETER_HPF_OK` was measured on the kernel. Stating a corner of 2 kHz is not enough to pass.

**Delay the woofer too.** The tweeter is now 2.65 ms late. The woofer needs the same delay, from a linear-phase filter with as many taps or from
`--delay-ms`, or the two no longer add up at the crossover. The [phase advisor](phase-advisor.md) checks that.

### A steep low-pass that pre-rings: WARN

```sh
python3 -m garage_audio.fir_filter_engine analyze --preset high_taps_preringing_warn; echo "exit $?"
```

```text
FIR filter: WARN (high_taps_preringing_warn)
  Filter        lowpass, 80 Hz, linear phase, blackman window, 0 dB
  Kernel        4095 taps at 48000 Hz, linear_phase, resolves 11.72 Hz
  Highest gain  0.000 dB at 33.46 Hz
  Latency       42.65 ms to the main peak, 42.65 ms with the delay
  Before peak   49.82 % of the energy (-3.0 dB), 35.83 ms
  Load          6.8 MFLOPS, 0.45 % of a Raspberry Pi 4 core, 160 KB, 4 x 1024
Checks:
  [PASS] CUT_ONLY_OK: The highest gain is 0.000 dB, at 33.46 Hz.
  [WARN] FIR_PRERINGING_AUDIBLE_WARN: 49.82 % of the energy and 35.83 ms above -60 dB come before the main peak, which can be heard as a swell before a kick or a snare. Use the minimum phase, fewer taps or a softer slope.
  [PASS] TAPS_OK: 4095 taps resolve 11.72 Hz, for a corner at 80 Hz.
  [PASS] LIMITS_OK: The limiter at -1 dBFS, the delay of 0 ms and the play cap of 120 min are within the safe bounds.
Read-only: nothing was changed and no sound was played. This is a calculation and not a measurement. Check any configuration before you load it, and start with the amplifiers turned down.
exit 0
```

Half of the energy comes before the peak, and it starts 35.83 ms early. The ear hides what comes shortly **after** a loud sound, but hardly what comes
before it, so a kick gets a swell in front of it. The filter is also 42.65 ms late.

### The same filter with minimum phase: PASS

Every other option replaces a value of the preset:

```sh
python3 -m garage_audio.fir_filter_engine analyze --preset high_taps_preringing_warn --phase minimum; echo "exit $?"
```

```text
FIR filter: PASS (high_taps_preringing_warn)
  Filter        lowpass, 80 Hz, minimum phase, blackman window, 0 dB
  Kernel        4095 taps at 48000 Hz, minimum_phase, resolves 11.72 Hz
  Highest gain  0.000 dB at 33.46 Hz
  Latency       13.38 ms to the main peak, 13.38 ms with the delay
  Before peak   47.20 % of the energy (-3.3 dB), 13.38 ms
  Load          6.8 MFLOPS, 0.45 % of a Raspberry Pi 4 core, 160 KB, 4 x 1024
Checks:
  [PASS] CUT_ONLY_OK: The highest gain is 0.000 dB, at 33.46 Hz.
  [PASS] PRERINGING_OK: The kernel is minimum phase and does not pre-ring. 47.20 % of the energy and 13.38 ms above -60 dB come before the main peak: this is its causal rise.
  [PASS] TAPS_OK: 4095 taps resolve 11.72 Hz, for a corner at 80 Hz.
  [PASS] LIMITS_OK: The limiter at -1 dBFS, the delay of 0 ms and the play cap of 120 min are within the safe bounds.
Read-only: nothing was changed and no sound was played. This is a calculation and not a measurement. Check any configuration before you load it, and start with the amplifiers turned down.
exit 0
```

The magnitude is the same and the main peak comes after 13.38 ms instead of 42.65 ms. The energy before the peak is no pre-ringing here: it is the rise of
an 80 Hz low-pass, which no filter with this slope can make shorter. The price is that the phase now turns, as with a biquad.

### A kernel with a boost: FAIL

`--input` takes a list of taps, or an object with `taps` and the names of the [options](#options). `-` is the standard input. This small kernel looks
harmless, as no tap is above 0.7:

```sh
echo '[0.7, 0.4, 0.2]' | python3 -m garage_audio.fir_filter_engine analyze --input -; echo "exit $?"
```

```text
FIR filter: FAIL
  Kernel        3 taps at 48000 Hz, minimum_phase, resolves 1.6e+04 Hz
  Highest gain  2.279 dB at 0 Hz
  Latency       0.00 ms to the main peak, 0.00 ms with the delay
  Before peak   0.00 % of the energy (-300.0 dB), 0.00 ms
  Load          5.7 MFLOPS, 0.38 % of a Raspberry Pi 4 core, 64 KB, 1 x 1024
Checks:
  [FAIL] FIR_POSITIVE_GAIN_FORBIDDEN: The kernel boosts by 2.279 dB at 0 Hz, so a loud signal clips. Scale the taps down or remove the boost.
  [PASS] PRERINGING_OK: The kernel is minimum phase and does not pre-ring. 0.00 % of the energy and 0.00 ms above -60 dB come before the main peak: this is its causal rise.
  [PASS] LIMITS_OK: The limiter at -1 dBFS, the delay of 0 ms and the play cap of 120 min are within the safe bounds.
Read-only: nothing was changed and no sound was played. This is a calculation and not a measurement. Check any configuration before you load it, and start with the amplifiers turned down.
exit 1
```

The gain at 0 Hz is the **sum** of the taps, 1.3, and not the highest tap. Loud bass leaves this filter up to 2.279 dB too high, and the DAC clips it.
Many tools export kernels like this. Divide all taps by the highest gain:

```python
from garage_audio.fir_filter_engine import analyze_fir_taps, peak_gain

taps = [0.7, 0.4, 0.2]
gain_db, freq_hz = peak_gain(taps, 48000)
scaled = [tap * 10 ** (-gain_db / 20) for tap in taps]
print(f'{gain_db:.3f} dB at {freq_hz:g} Hz')
print(analyze_fir_taps(scaled, 48000).verdict, [round(tap, 4) for tap in scaled])
```

```text
2.279 dB at 0 Hz
PASS [0.5385, 0.3077, 0.1538]
```

**Do not add gain after the filter to get the level back.** That is the same boost in another place. Turn up the amplifier within its
[gain structure](gain-staging.md) instead.

### A refused value

```sh
python3 -m garage_audio.fir_filter_engine design --cutoff-hz 80 --play-cap-minutes 241; echo "exit $?"
```

```text
error: play_cap_minutes: must be a finite number from 1 to 240 min
exit 2
```

With `--json`, the refusal is also printed as an object with `code` and `message` on stdout. A wrong option only prints the line on stderr.

## Presets

All presets run at 48 kHz, except for `lip_sync_latency_exceeded_warn` at 96 kHz.

| Preset | Filter | Phase | Taps, fs | Verdict | Code | Use case |
|---|---|---|---|---|---|---|
| `linear_phase_2k_tweeter_hpf_safe` | High-pass, 2 kHz | Linear | 255, 48 kHz | `PASS` | | Tweeter of an active bi-amp speaker, short enough for the linter |
| `min_phase_80hz_sub_lpf_safe` | Low-pass, 80 Hz | Minimum | 2047, 48 kHz | `PASS` | | Sealed subwoofer |
| `low_latency_tv_fir_safe` | High-pass, 100 Hz | Minimum | 1023, 48 kHz | `PASS` | | TV speakers inside a budget of 10 ms |
| `high_taps_preringing_warn` | Low-pass, 80 Hz | Linear | 4095, 48 kHz | `WARN` | `FIR_PRERINGING_AUDIBLE_WARN` | A subwoofer that swells before every kick |
| `lip_sync_latency_exceeded_warn` | High-pass, 2 kHz | Linear | 4095, 96 kHz | `WARN` | `FIR_LATENCY_BUDGET_EXCEEDED` | A long filter behind a TV, over a budget of 15 ms |
| `too_few_taps_40hz_warn` | Low-pass, 40 Hz | Minimum | 255, 48 kHz | `WARN` | `FIR_TAPS_INSUFFICIENT_LOW_FREQ` | A bass filter that is too short to work |
| `positive_passband_boost_fail` | High-pass, 100 Hz, +3 dB | Minimum | 1023, 48 kHz | `FAIL` | `FIR_POSITIVE_GAIN_FORBIDDEN` | Make-up gain that clips the DAC |
| `unsafe_tweeter_hpf_fail` | High-pass, 500 Hz | Linear | 255, 48 kHz | `FAIL` | `UNSAFE_TWEETER_HPF_FAIL` | A tweeter with a high-pass that is too low |
| `unsafe_ported_subsonic_fail` | Low-pass, 80 Hz | Minimum | 2047, 48 kHz | `FAIL` | `UNSAFE_PORTED_SUBSONIC_FAIL` | A box tuned to 32 Hz with a subsonic high-pass at 15 Hz |

`presets` lists them, `presets --all` judges them all. The exit status is 1 because some of them fail on purpose:

```sh
python3 -m garage_audio.fir_filter_engine presets --all; echo "exit $?"
```

```text
Summary:
  PASS  linear_phase_2k_tweeter_hpf_safe
  PASS  min_phase_80hz_sub_lpf_safe
  PASS  low_latency_tv_fir_safe
  WARN  high_taps_preringing_warn          FIR_PRERINGING_AUDIBLE_WARN
  WARN  lip_sync_latency_exceeded_warn     FIR_LATENCY_BUDGET_EXCEEDED
  WARN  too_few_taps_40hz_warn             FIR_TAPS_INSUFFICIENT_LOW_FREQ
  FAIL  positive_passband_boost_fail       FIR_POSITIVE_GAIN_FORBIDDEN
  FAIL  unsafe_tweeter_hpf_fail            UNSAFE_TWEETER_HPF_FAIL
  FAIL  unsafe_ported_subsonic_fail        UNSAFE_PORTED_SUBSONIC_FAIL
exit 1
```

## CamillaDSP workflow

1. **Design or check** the filter with `analyze` until it does not fail.
2. **Print the configuration** with `emit-yaml`. A filter that fails prints no YAML, only its reason on stderr, with exit status 1.
3. **Replace both devices.** They are placeholders on purpose, and nothing about your host is in the output.
4. **Merge it** into your own configuration if you have one, and set `channels` in the pipeline to the outputs of this driver only. Keep the limiter last.
5. **[Lint](dsp-linter.md) the merged file**, and start with the amplifiers turned down.

This leaves out the 255 taps to show the rest:

```sh
python3 -m garage_audio.fir_filter_engine emit-yaml --preset linear_phase_2k_tweeter_hpf_safe --delay-ms 1.5 | grep -v '^        - '
```

```yaml
# FIR filter for CamillaDSP 4.1, cut-only and with a limiter. Not applied to anything.
# Replace both devices, lint it again and start with the amplifiers turned down.
# 255 taps, linear_phase, 2.65 ms, highest gain 0.000 dB. Play for at most 120 min.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Alsa
    channels: 1
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 1
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  fir_kernel:
    type: Conv
    parameters:
      type: Values
      values:
  fir_delay:
    type: Delay
    parameters:
      delay: 1.5
      unit: ms
  fir_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels:
      - 0
    names:
      - fir_kernel
      - fir_delay
      - fir_limiter
```

The order is always: subsonic high-pass if you state one with `--subsonic-hpf-hz` (Butterworth, 4th order), kernel, delay if there is one, limiter.
`--channels 2` gives two channels the same filters. The format is that of CamillaDSP 4.1. The YAML is checked by the linter of this project; it was not loaded into a
running CamillaDSP, so let CamillaDSP check your merged file with its own `--check` option as well.

### Up to 256 taps: lint it directly

The linter reads the output as it is:

```sh
python3 -m garage_audio.fir_filter_engine emit-yaml --preset linear_phase_2k_tweeter_hpf_safe | python3 examples/dsp-linter/lint_dsp_config.py --config -
```

```text
DSP Config Audit: standard input (YAML)

CamillaDSP configuration at 48000 Hz
  Output 0: peak +0.00 dB at 2356 Hz, limiter -1 dBFS
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Read-only: nothing was changed and no sound was played.
```

`emit-yaml --json` already contains this report as `lint`.

**The linter does not see that this kernel protects a tweeter.** It only knows high-passes made of biquads, so `--tweeter-channel 0` fails here. That the
kernel protects the tweeter was checked by this engine, if you state `--role tweeter` as the preset does. If you want both to agree, add a biquad high-pass at 800 Hz
or above to the tweeter. It also protects the tweeter when somebody exchanges the kernel later, but it turns the phase near its corner.

### Above 256 taps

The linter refuses such a kernel, and then calls the whole configuration unsafe because it cannot work out its level. That says nothing about the kernel: this engine
has measured it over the whole band. Lint everything **around** it, with a `Dummy` in its place:

```python
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.fir_filter_engine import build_camilladsp_config, design_safe_fir, verify_camilladsp_config

design = design_safe_fir('min_phase_80hz_sub_lpf_safe')
config = build_camilladsp_config(design)
print(verify_camilladsp_config(config)['reason'])

config['filters']['fir_kernel']['parameters'] = {'type': 'Dummy'}      # only for the linter, do not load this
report = lint_dsp_config(config)
print('kernel:', design.verdict, '- rest:', report['verdict'])
```

```text
The linter takes at most 256 taps and this kernel has 2047. Its level was measured by this module.
kernel: PASS - rest: pass
```

- Both have to pass. Neither one alone is enough.
- Every tap is one line. 4095 taps are fine, but for much longer kernels a coefficient file is easier to handle in CamillaDSP. This engine does not write one.
- The load is small: 4095 taps at 48 kHz are estimated at 0.45 % of a core of a Raspberry Pi 4 per channel.
- JSON input is limited to 1 MiB, which is less than the longest kernel of 65536 taps takes with all its digits. From Python there is no such limit.

## Safety limits

| Rule | Limit | Outside of it |
|---|---|---|
| **Cuts only** | Highest gain 0.0 dB at every frequency; above 0.001 dB, which is left for rounding, it fails | `FIR_POSITIVE_GAIN_FORBIDDEN`, exit 1 |
| **Tweeter high-pass** | 800 Hz or above with `--role tweeter`, and the kernel itself has to fall below 800 Hz | `UNSAFE_TWEETER_HPF_FAIL`, exit 1 |
| **Ported subsonic high-pass** | max(18 Hz, 0.7 * port tuning) or above | `UNSAFE_PORTED_SUBSONIC_FAIL`, exit 1 |
| **Limiter** | -12.0 to -0.1 dBFS, always in the YAML | Refused, exit 2 |
| **Delay** | 0.0 to 20.0 ms, never negative | Refused, exit 2 |
| **Play cap** | 1 to 240 min | Refused, exit 2 |
| **Numbers** | Finite; NaN, infinities, `true` and `false` are no numbers | Refused, exit 2 |

- **Name the driver.** Without `--role tweeter`, a high-pass at 500 Hz passes, as it is right for a midrange. Without `--enclosure-type ported` or `--port-tuning-hz`,
  nobody asks for a subsonic high-pass. The engine cannot see what is connected.
- **State the port tuning.** With only `--enclosure-type ported`, the floor is 18 Hz, which is too low for a box tuned above 26 Hz.
- **The play cap is only checked and printed.** This engine stops no music, and CamillaDSP does not know the cap.
- **Digital filters protect only while they run.** Keep a capacitor in series with a tweeter on a direct amplifier channel, as the
  [bi-amp guide](guides/active-biamp-crossover-guide.md) explains.

These are rules of the whole project: see [safety invariants](guides/safety-invariants.md).

## What is judged

| Code | Verdict | When | What helps |
|---|---|---|---|
| `FIR_PRERINGING_AUDIBLE_WARN` | `WARN` | 5 % of the energy or more, or 5 ms or more above -60 dB, before the main peak, unless the kernel is minimum phase | Minimum phase, fewer taps, a softer slope |
| `FIR_LATENCY_BUDGET_EXCEEDED` | `WARN`, or `FAIL` with `--latency-severity FAIL` | Kernel and delay take longer than `--latency-budget-ms` | Minimum phase, fewer taps, delaying the picture |
| `FIR_TAPS_INSUFFICIENT_LOW_FREQ` | `WARN` | `fs / taps` is more than half the corner frequency | More taps, or a biquad |
| `FIR_POSITIVE_GAIN_FORBIDDEN`, `UNSAFE_TWEETER_HPF_FAIL`, `UNSAFE_PORTED_SUBSONIC_FAIL` | `FAIL` | [See above](#safety-limits) | Stay within the limits |

What passes is reported too, with a code that ends in `_OK`. The verdict is the worst one.

### Pre-ringing

Read the two numbers together. The share of the energy says how strong the pre-ringing is, and the duration whether it can be heard as separate from the sound. A short linear-phase
low-pass at 4 kHz also has more than 5 % of its energy before the peak and gets a warning, but within about 1 ms that is
mostly harmless. In the bass the same share takes tens of milliseconds. As a rule: **linear phase for a crossover in the treble, minimum phase or a biquad in the bass.**

### Latency

A linear-phase kernel is late by half its length, `(taps - 1) / 2 / fs`:

| Taps at 48 kHz | Linear phase | Lowest corner without a warning |
|---|---|---|
| 255 | 2.65 ms | 377 Hz |
| 1023 | 10.65 ms | 94 Hz |
| 2047 | 21.31 ms | 47 Hz |
| 4095 | 42.65 ms | 24 Hz |

A minimum-phase high-pass has its main peak at once: `low_latency_tv_fir_safe` takes 0.00 ms. A low-pass in the bass needs time to rise with any phase: `min_phase_80hz_sub_lpf_safe`
takes 9.77 ms, against 21.31 ms with linear phase.

This is only the filter. CamillaDSP adds at least one chunk of buffer, 21.33 ms for 1024 samples at 48 kHz, and TV, DAC and source add their own. AirPlay buffers far more than
any filter here, which an app can only make up for by delaying its picture. The [latency and codec advisor](latency-codec-advisor.md) adds it all up.

## From Python

```python
from garage_audio.fir_filter_engine import FIRSafetyError, design_safe_fir

design = design_safe_fir(filter_type='highpass', cutoff_hz=2000, num_taps=255, role='tweeter')
print(design.verdict, len(design.taps), round(design.analysis.group_delay_ms, 2), 'ms')
try:
    design_safe_fir(filter_type='highpass', cutoff_hz=799.999, num_taps=1023, role='tweeter')
except FIRSafetyError as error:
    print(error.code)
```

```text
PASS 255 2.65 ms
UNSAFE_TWEETER_HPF_FAIL
```

| Function | Result |
|---|---|
| `design_safe_fir(preset=None, **values)` | A `FIRDesign` with `taps`, `verdict`, `codes` and `analysis`. Raises `FIRSafetyError` if it fails |
| `check_design(preset=None, **values)` | The same, but returns also an unsafe one. Look at its `verdict` |
| `analyze_fir_taps(taps, sample_rate_hz=48000, **context)` | A `FIRAnalysis` of your own taps |
| `build_camilladsp_config(kernel, channels=1, **context)` | The configuration as a dict, from a design or from taps. Measures the kernel again |
| `emit_camilladsp_yaml(kernel, channels=1, **context)` | The same as YAML text |
| `verify_camilladsp_config(config, **options)` | `lintable`, `safe`, the `report` of the linter and a `reason` if there is none |
| `peak_gain(taps, sample_rate_hz)`, `magnitude_db(taps, freqs_hz, sample_rate_hz)` | Highest gain with its frequency; the level at given frequencies |
| `minimum_phase_taps(taps)` | The minimum-phase kernel with the same magnitude |
| `convolution_cost(num_taps, sample_rate_hz, partition_size=None)` | The estimated load |
| `list_presets()` | The values of all presets |

An invalid value raises `FIRFilterEngineError`, a `ValueError` with `code` and `message`. `FIRSafetyError` is one too, and has all `findings` that failed.

## Commands

| Command | Prints |
|---|---|
| `design` | The report; with `--json` also the taps, or `null` if the design fails |
| `analyze` | The report of given taps, or of a design without its taps |
| `emit-yaml` | The CamillaDSP configuration, unless the filter fails |
| `presets` | The presets; with `--preset` or `--all` their verdicts |

### Options

The Python names are the same with underscores, but `sample_rate_hz` for `--fs` and `num_taps` for `--taps`.

| Option | Range | Meaning |
|---|---|---|
| `--filter-type` | `lowpass`, `highpass`, `bandpass`, `cut_only_shelf`, default `lowpass` | Kind of filter |
| `--cutoff-hz` | 5 to 47000 Hz, below half the sample rate | Corner at -6 dB, the lower one of a bandpass. Required for a design |
| `--high-cutoff-hz` | The same | Upper corner of a bandpass |
| `--target-cutoff-hz` | The same, default the cutoff | Lowest corner that the taps have to resolve |
| `--fs` | 44100, 48000, 88200, 96000, default 48000 | Sample rate. A kernel only fits the rate it was made for |
| `--taps` | 3 to 65536, default 255 | Number of taps. An even one is lowered by one |
| `--phase` | `linear`, `minimum`, default `linear` | Phase |
| `--window`, `--kaiser-beta` | `hann`, `hamming`, `blackman`, `kaiser`, default `kaiser`; 0 to 30, default 5 | Window, and the beta of the Kaiser window |
| `--shelf-type` | `low`, `high`, default `low` | The side that a shelf cuts |
| `--gain-db` | -60 to 24 dB, default 0 | Gain of a shelf, otherwise a trim. Above 0 is accepted only to be judged, and fails |
| `--role` | `full_range`, `tweeter`, `midrange`, `woofer`, `subwoofer`, default `full_range` | What the filter feeds |
| `--enclosure-type`, `--port-tuning-hz` | `sealed`, `ported`; 5 to 200 Hz | The box, and the tuning of its port |
| `--subsonic-hpf-hz` | 5 to 500 Hz | Subsonic high-pass, which is added to the YAML |
| `--latency-budget-ms`, `--latency-severity` | 0 to 1000 ms; `WARN`, `FAIL`, default `WARN` | Time allowed for kernel and delay |
| `--delay-ms` | 0 to 20 ms, default 0 | Delay filter |
| `--limiter-dbfs` | -12.0 to -0.1 dBFS, default -1 | Limiter ceiling |
| `--play-cap-minutes` | 1 to 240 min, default 120 | Play cap |
| `--channels` | 1 to 32, default 1 | Channels of the configuration, only for `emit-yaml` |
| `--preset`, `--all` | [See above](#presets) | Start from a preset, or judge all of them (not for `emit-yaml`) |
| `--input` | A file, or `-` | JSON with taps or with values. Options win over it. Not for `presets` |
| `--json` | | Print JSON |

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`, with `--all` of any preset |
| 2 | Invalid value, wrong option, unusable input or an output that cannot be written, with one `error:` line on stderr |

A reader that leaves early, like `head`, changes nothing: the exit status is still that of the verdict.

## Limits of the model

- **A pass is no permission to play loud.** The engine does not know the driver, the amplifier, the volume or the room.
- **Peaks between samples are not judged.** A filter without any gain can still raise single peaks, because it moves the parts of a signal against each other. The limiter behind it is
  there for that.
- **It does not correct a room.** It judges the kernel of a room correction, but does not calculate one from a measurement.
- **What can be heard depends** on the music, the level and the room. The limits for pre-ringing are cautious.
- **The load is an estimate** for one channel, and not a benchmark.
