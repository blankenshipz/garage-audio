# DSP pipeline budget engine

`garage_audio/dsp_pipeline_budget_engine.py` answers, before a CamillaDSP configuration goes to a box: how much
latency does it have, will the CPU keep up, how much memory does it take, and is it safe? It also writes cut-only
configurations for stereo, 2.1 and bi-amp. Standard library only, deterministic, and read-only: it opens no device and
plays nothing.

**The CPU, memory and resampler figures are estimates of a simple model. None of them was measured or benchmarked on
any hardware.** Check the processing load that CamillaDSP reports on the real box before relying on a result.

## Commands

Run `python3 -m garage_audio.dsp_pipeline_budget_engine COMMAND`. Every command takes `--json`.

| Command | What it does |
| --- | --- |
| `analyze` | Budget of a pipeline on one tier: latency, CPU, memory, headroom and flags |
| `latency` | Latency breakdown, with the latency and chunksize flags |
| `compare` | The same pipeline on every tier; the verdict is that of the worst one |
| `dsp-config` | A safe CamillaDSP configuration in YAML |
| `tiers` | The hardware tiers of the model |
| `presets` | The presets and the verdict the model gives each |
| `thresholds` | Budget thresholds and safety limits |

Exit status: 0 pass, 1 warn, 2 fail or refused (also for bad arguments). `tiers`, `presets`, `thresholds` and `--help`
only list, and exit 0. A reader that stops early, like `head`, is no error.

`analyze`, `latency` and `compare` take `--preset` and any of `--sample-rate`, `--chunksize`, `--queuelimit`,
`--capture-channels`, `--playback-channels`, `--biquads`, `--fir-taps`, `--fir-channels`, `--fir-method`,
`--resampler`, `--mixer-inputs`, `--mixer-outputs`, `--limiters`, `--compressors` and `--mode`; only `analyze` takes
`--tier`. An option replaces the value of the preset. `--biquads`, `--limiters` and `--compressors` count stages over all
channels. `--fir-taps` is the length on each of `--fir-channels`, which is 2 unless stated, whatever the number of
playback channels. `--mode video` is for video and TV, where lip sync matters. Without options: 48 kHz, chunksize 1024,
queuelimit 2, 2 in and 2 out, nothing to process, tier `raspberry-pi-4`.

### Analyze

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine analyze --preset n100-2p1-iir-48k
intel-n100-mini-pc: PASS
  latency: buffer 21.333 ms + FIR 0.000 ms + resampler 0.000 ms = 21.333 ms
  CPU (estimate): 0.50 % of one core, xrun headroom 99.50 %
  memory (estimate): 20.08 MB
  no flags
CPU, memory and resampler latency are model estimates, not measurements on the hardware.
$ echo $?
0
```

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine analyze --preset pi4-heavy-fir-96k-warn
raspberry-pi-4: WARN
  latency: buffer 42.667 ms + FIR 682.662 ms + resampler 0.000 ms = 725.328 ms
  CPU (estimate): 67.40 % of one core, xrun headroom 32.60 %
  memory (estimate): 41.58 MB
  [warn] cpu_high: Estimated CPU is above 50 %: little headroom is left.
CPU, memory and resampler latency are model estimates, not measurements on the hardware.
$ echo $?
1
```

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine analyze --preset xrun-overload-192k-fail
raspberry-pi-4: FAIL
  latency: buffer 10.667 ms + FIR 21.331 ms + resampler 0.667 ms = 32.664 ms
  CPU (estimate): 2599.50 % of one core, xrun headroom -2499.50 %
  memory (estimate): 17.90 MB
  [fail] xrun_risk: Estimated CPU is above 80 %: xruns are likely.
CPU, memory and resampler latency are model estimates, not measurements on the hardware.
$ echo $?
2
```

### Latency

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine latency --preset oversized-chunk-lipsync-warn
latency: WARN
  latency: buffer 341.333 ms + FIR 0.000 ms + resampler 0.000 ms = 341.333 ms
  [warn] lip_sync: Latency is above 45 ms in video mode: lip sync will suffer.
CPU, memory and resampler latency are model estimates, not measurements on the hardware.
$ echo $?
1
```

### Compare

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine compare --preset pi4-heavy-fir-96k-warn
compare: WARN
  tier                    CPU %  headroom %  memory MB  verdict
  raspberry-pi-4          67.40       32.60      41.58  warn
  raspberry-pi-5          27.11       72.89      41.58  pass
  intel-n100-mini-pc      16.94       83.06      45.58  pass
  x86-64-desktop           6.82       93.18      49.58  pass
CPU, memory and resampler latency are model estimates, not measurements on the hardware.
$ echo $?
1
```

### Tiers, presets and thresholds

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine tiers
raspberry-pi-4          1000 MFLOPS   60 us/chunk   16 MB  chunksize 1024 x 2
raspberry-pi-5          2500 MFLOPS   40 us/chunk   16 MB  chunksize 1024 x 2
intel-n100-mini-pc      4000 MFLOPS   25 us/chunk   20 MB  chunksize 512 x 2
x86-64-desktop         10000 MFLOPS   15 us/chunk   24 MB  chunksize 256 x 2
CPU, memory and resampler latency are model estimates, not measurements on the hardware.
$ echo $?
0
```

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine presets
n100-2p1-iir-48k               pass  intel-n100-mini-pc  2.1 with IIR crossover on an N100
n100-biamp-fir-48k             pass  intel-n100-mini-pc  Bi-amp with 4096-tap FIR on an N100, for music
pi5-stereo-iir-48k             pass  raspberry-pi-5      Stereo with a few biquads on a Pi 5
pi4-heavy-fir-96k-warn         warn  raspberry-pi-4      Six long FIR filters at 96 kHz on a Pi 4
low-latency-tv-garage          pass  intel-n100-mini-pc  Short buffers for TV sound on an N100
oversized-chunk-lipsync-warn   warn  raspberry-pi-5      Very long buffers in video mode
xrun-overload-192k-fail        fail  raspberry-pi-4      Direct FIR on 8 channels at 192 kHz on a Pi 4
unsafe-positive-eq-fail        fail  raspberry-pi-5      An EQ that boosts, which is refused
$ echo $?
0
```

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine thresholds
budget.cpu_warn_above_percent: 50.0
budget.cpu_fail_above_percent: 80.0
budget.video_latency_warn_above_ms: 45.0
budget.min_chunksize: {"44100": 128, "48000": 128, "96000": 512, "192000": 1024}
safety.limiter_dbfs: [-12.0, -0.1]
safety.eq_gain_db: [-24.0, 0.0]
safety.shelf_max_q: 0.7071
safety.sweep_ceiling_max_dbfs: -12.0
safety.identify_ceiling_max_dbfs: -20.0
safety.tweeter_hpf_min_hz: 800.0
safety.sub_delay_ms: [0.0, 20.0]
safety.subsonic_hpf_rule: ">= max(18 Hz, 0.7 * Fb)"
safety.play_max_minutes: 240.0
$ echo $?
0
```

## Configurations

`dsp-config` takes `--layout stereo|2.1|biamp`, `--tier`, `--sample-rate`, `--mode`, `--preset` and these settings:

| Option | Layout | Limit |
| --- | --- | --- |
| `--limiter-dbfs` | all | -12 to -0.1, default -1 |
| `--eq TYPE:FREQ:Q:GAIN` | all | `Peaking`, `Lowshelf`, `Highshelf`; 10 to 20000 Hz; gain -24 to 0 dB; Q 0.1 to 10, shelves to 0.7071; 16 at most |
| `--tweeter-hpf-hz` | biamp | mandatory, 800 to 20000 Hz; also the low-pass of the woofers |
| `--crossover-hz` | 2.1 | 40 to 200, default 80 |
| `--sub-delay-ms` | 2.1 | 0 to 20, default 0 |
| `--port-tuning-hz` | 2.1 | 10 to 80; makes the sub a ported one |
| `--subsonic-hpf-hz` | 2.1 | at least max(18, 0.7 Fb) Hz, mandatory with `--port-tuning-hz`; at most 100 and below the crossover |
| `--sweep-ceiling-dbfs` | all | -120 to -12 |
| `--identify-ceiling-dbfs` | all | -120 to -20 |
| `--play-minutes` | all | 1 to 240 |

A value outside its limit, NaN, an infinity or a wrong type is refused: nothing is clamped, and no YAML is written.
`--eq` replaces the EQ of a preset. A preset setting that does not belong to the chosen layout is refused too.

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine dsp-config --layout 2.1 --tier raspberry-pi-5 --port-tuning-hz 30 --subsonic-hpf-hz 21
# Layout 2.1 for raspberry-pi-5 at 48000 Hz. CPU figures are estimates.
# Replace both device names, and set the format and channel counts of your interface.
# Session limits, which CamillaDSP does not enforce: sweep -12 dBFS, identify -20 dBFS, play 240 min.
# Never boost, and never remove a limiter or a high-pass.
---
devices:
  samplerate: 48000
  chunksize: 1024
  queuelimit: 2
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 3
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  main_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 80.0
      order: 4
  sub_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 80.0
      order: 4
  sub_subsonic:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 21.0
      order: 4
  sub_delay:
    type: Delay
    parameters:
      delay: 0.0
      unit: ms
      subsample: true
  limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
mixers:
  layout:
    channels:
      in: 2
      out: 3
    labels: [left, right, sub]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
            inverted: false
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
            inverted: false
      - dest: 2
        sources:
          - channel: 0
            gain: -6.0206
            inverted: false
          - channel: 1
            gain: -6.0206
            inverted: false
pipeline:
  - type: Mixer
    name: layout
  - type: Filter
    channels: [0]
    names: [main_highpass, limiter]
  - type: Filter
    channels: [1]
    names: [main_highpass, limiter]
  - type: Filter
    channels: [2]
    names: [sub_subsonic, sub_lowpass, sub_delay, limiter]
$ echo $?
0
```

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine dsp-config --preset unsafe-positive-eq-fail
refused: eq[0].gain_db: must be a number from -24 to 0 dB (EQ only cuts)
$ echo $?
2
```

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine dsp-config --layout biamp
refused: tweeter_hpf_hz: a bi-amp tweeter needs a high-pass at 800 Hz or above
$ echo $?
2
```

### Budget of a configuration

`dsp-config` judges the configuration it makes. With `--preset` it also judges the pipeline of the preset, with its FIR
filters, resampler and buffers, at the tier, sample rate and mode in use, and with no fewer biquads, limiters, mixer
ports and playback channels than the configuration has. So `--tier`, `--sample-rate`, `--mode`, `--layout` and `--eq`
change what is judged. The verdict is the worse of the two:

| Verdict | YAML | Exit status | On stderr |
| --- | --- | --- | --- |
| pass | yes | 0 | the omissions of the preset, if any |
| warn | yes | 1 | the flags, and the omissions of the preset, if any |
| fail or refused | no | 2 | the reason |

The filters in the YAML come from the layout and the settings alone, so a preset can budget more than the YAML holds.
Each shortfall is reported with its count, such as "18 of 20 budgeted biquads": biquads, compressors, limiters, mixer
cells, capture and playback channels, FIR filters, a resampler, and buffers other than those of the tier. The counts of
the YAML are read from the configuration itself. An omission alone does not change the verdict or the exit status.

`build_camilladsp_config` and `emit_camilladsp_yaml` check safety and lint, **not the CPU or latency budget**. Use
`dsp_config_report`, or the `dsp-config` command, for a budgeted configuration.

With `--json` the same is in `flags`, `omitted`, `budget` (the configuration) and `workload_budget` (the preset); a
failed budget has `refused` and `error` and neither `yaml` nor `config`.

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine dsp-config --preset xrun-overload-192k-fail
refused: no YAML, the budget of this pipeline fails. Estimated CPU is above 80 %: xruns are likely.
  [fail] xrun_risk: Estimated CPU is above 80 %: xruns are likely.
$ echo $?
2
```

```console
$ python3 -m garage_audio.dsp_pipeline_budget_engine dsp-config --preset pi4-heavy-fir-96k-warn
# Layout stereo for raspberry-pi-4 at 96000 Hz. CPU figures are estimates.
# Replace both device names, and set the format and channel counts of your interface.
# Session limits, which CamillaDSP does not enforce: sweep -12 dBFS, identify -20 dBFS, play 240 min.
# Never boost, and never remove a limiter or a high-pass.
---
devices:
  samplerate: 96000
  chunksize: 2048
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
  limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0]
    names: [limiter]
  - type: Filter
    channels: [1]
    names: [limiter]
  [warn] cpu_high: Estimated CPU is above 50 %: little headroom is left.
not in the YAML: 4 of 6 budgeted limiters; 4 of 6 budgeted playback channels; 12 of 12 budgeted mixer cells; FIR filters (131072 taps on each of 6 channels, partitioned); buffers of chunksize 1024 x queuelimit 4 (the YAML has 2048 x 2 of the tier).
$ echo $?
1
```

What the configuration holds:

* `chunksize` and `queuelimit` of the tier, with the chunksize doubled at 96 kHz and four times at 192 kHz. The buffers
  of a preset are not used in the YAML.
* Stereo: 2 outputs. 2.1: left, right and a sub with the mono sum, both legs at -6.02 dB so that the sum never exceeds
  0 dB, and Linkwitz-Riley 4th order crossovers. Bi-amp: woofer left and right, then tweeter left and right, each
  tweeter behind its high-pass.
* A limiter as the last step of every output, and `volume_limit: 0.0`.
* No gain above 0 dB, no processor (so no compressor make-up gain), no FIR filter and no resampler. What a preset
  budgets beyond this is listed on stderr: if you add any of it yourself, check the result again.

Before the YAML is written, `garage_audio.dsp_linter` has to pass the configuration without a single warning. Replace
both device names, and set the sample formats and channel counts of your interface. The sweep, identify and play limits
are written as comments: CamillaDSP does not enforce them. `camilladsp --check` runs in the tests only when the binary is
on PATH; where it is not, that check is not run.

## The model

### Latency

| Part | Formula |
| --- | --- |
| Buffers | chunksize * queuelimit / fs |
| Linear-phase FIR | (taps - 1) / (2 fs); 0 without FIR |
| Resampler | sinc length / 2 / fs; 0 without |
| Total | the sum |

The total is the round trip through the pipeline. It leaves out converters, drivers and device buffers.

### CPU (estimate)

CPU percent of one core = 100 * (flops per sample * fs / (MFLOPS * 10^6) + wake-up time * fs / chunksize).

| Cost per sample | Assumption |
| --- | --- |
| Biquad | 9 flops (5 multiplications, 4 additions) |
| Direct FIR | 2 flops per tap and channel |
| Partitioned FFT FIR | per channel and chunk of N: 2 * 2.5 * 2N * log2(2N) + 8 * ceil(taps / N) * (N + 1), divided by N |
| Mixer | 2 flops per cell |
| Limiter, compressor | 8 and 20 flops per stage |
| Sample formats | 10 flops per capture and playback channel |
| Resampler | per capture channel 2 * sinc length * interpolation points |

Resampler profiles (sinc length, interpolation points, oversampling): Fast 128, 2, 1024; Balanced 192, 3, 512;
Accurate 256, 4, 256. These numbers are assumptions of this model. They use CamillaDSP's profile names, but were not
checked against CamillaDSP. The input rate is taken
to be the pipeline rate.

The MFLOPS of a tier are an assumed sustained single-core figure for this kind of work, and the wake-up time is an
assumed fixed cost of each chunk. Neither was checked on the hardware. See `tiers` above.

### Memory (estimate)

Base memory of the tier, plus 8-byte samples: (channels) * chunksize * (queuelimit + 2) for the buffers; direct FIR,
taps * 2 per channel; partitioned FIR, ceil(taps / chunksize) * (chunksize + 1) * 4 per channel; 128 bytes per biquad;
sinc length * oversampling for a resampler.

### Flags

All "above" rules are strict: exactly 50 %, 80 % or 45 ms does not trip.

| Flag | Level | When |
| --- | --- | --- |
| `cpu_high` | warn | CPU above 50 % |
| `xrun_risk` | fail | CPU above 80 % |
| `lip_sync` | warn | video mode and latency above 45 ms |
| `chunksize_small` | warn | chunksize below 128 at 44.1 and 48 kHz, 512 at 96 kHz, 1024 at 192 kHz |

The xrun headroom is 100 minus the CPU percent: the share of each chunk period that is left. It is negative when the
load does not fit.

## Tests

```bash
python3 -m unittest tests/dsp_pipeline_budget_engine.py
```
