# Measurement windowing, smoothing and spatial gating engine

A sweep in a garage records the speaker, the room and the place of the microphone all at once. This engine helps to tell them apart. It
calculates how much of a measurement is free of reflections, smooths a trace without hiding the room modes, and compares 2 to 32 microphone
positions, so that only a peak that is the same everywhere gets an EQ cut. The code is `garage_audio/measurement_windowing_fft_engine.py`,
standard library and this repository only.

**It only cuts, and it never boosts.** Input that breaks a [safety bound](#hard-safety-bounds) gives exit status 2 and no configuration.

It is read-only: it plays nothing, opens no device and applies nothing. It does not calculate an FFT of a recording either: it works on
magnitude traces that you export from your measurement program.

## Run in 10 seconds

From the root of the checkout:

<!-- exit 0 -->
```sh
python3 -m garage_audio.measurement_windowing_fft_engine analyze --preset two_car_5pos_workbench_sweep
```

```text
two_car_5pos_workbench_sweep: eq_candidates
  Gate 3.498 ms, valid from 285.8 Hz (traces are not gated)
  Schroeder 192.6 Hz (rt60_and_volume), smoothing var
  5 positions, sigma 1.38 dB on average, at most 3.75 dB at 4305.4 Hz
       Hz  excess  sigma  class
     37.8    +7.0   0.47  eq_safe_modal_peak
     71.3    +5.2   0.44  eq_safe_modal_peak
    111.5    -8.0   1.38  non_minimum_phase_dip
  Cuts:
      37.76 Hz  Q 5.927   -6.99 dB
      71.27 Hz  Q 6.866   -5.22 dB
  - eq_safe_modal_peak: Alike at every position: eligible for a cut.
  - non_minimum_phase_dip: Never boost a dip: move the speaker or the listener, or treat the room.
Read-only: no sound was played and no setting was applied.
```

Two bass modes are alike at all five positions and get a cut. The dip at 112 Hz is left alone. With `--json` the report also has the gate, the
window table, the statistics of each position and the whole response.

## Commands

| Command | What it shows |
|---|---|
| `presets` | The presets with their verdicts |
| `gate --direct M --reflection M` | The gate and the window at each octave band; also `--fdw-cycles N`, `--t-max-ms MS`, `--speed-of-sound MPS` |
| `smooth` | The energy average after `--fraction 1/3`, `1/6`, `1/12`, `1/24`, `1/48` or `var` |
| `analyze` | Features, classes and cuts |
| `dsp` | The CamillaDSP YAML; `--layout 2.1` or `stereo` |
| `check FILE.json` | `analyze` for your own file |

`smooth`, `analyze` and `dsp` need `--preset NAME` or `--input FILE`. Every command has `--json`. Exit status: **0** ok, **2** refused or unusable
input. A result without any cut is ok too.

<!-- exit 0 -->
```sh
python3 -m garage_audio.measurement_windowing_fft_engine presets
```

```text
two_car_5pos_workbench_sweep           eq_candidates  Five positions: two modes to cut, one dip to leave alone
nearfield_1m_quasi_anechoic_gate       no_eq          Gated at 1 m: nothing below the gate limit is used
high_variance_reflective_corner        no_eq          A 125 Hz peak that differs between positions: no EQ
clean_modal_peak_cut_only              eq_candidates  A 55 Hz mode that is alike at four positions: one cut
unsafe_measurement_above_minus12_dbfs  refused        REFUSED: a sweep at -6 dBFS
unsafe_reflection_shorter_than_direct  refused        REFUSED: a reflection shorter than the direct path
```

## The reflection-free gate

The direct sound arrives first. The first reflection, often from the floor or a car, travels farther and arrives later. What is recorded between
the two is the speaker alone:

```text
t_win_ms       = 1000 * (d_refl_m - d_direct_m) / 343
f_min_valid_hz = 1000 / t_win_ms
```

Measure the straight line from speaker to microphone, then the shortest way over a surface: speaker to surface to microphone. For a floor with
both at height `h` and a distance `d`, that way is `sqrt(d^2 + (2h)^2)`. At 1 m, with both 1.2 m high, it is 2.6 m:

<!-- exit 0 -->
```sh
python3 -m garage_audio.measurement_windowing_fft_engine gate --direct 1 --reflection 2.6
```

```text
Gate
  Direct 1 m, reflection 2.6 m, c 343 m/s
  Reflection-free gate   4.665 ms
  Lowest valid frequency 214.4 Hz
  FDW, 6 cycles, at most 4.665 ms:
       Hz  window ms  resolution Hz  limited by
       63      4.665          214.4  gate
      125      4.665          214.4  gate
      250      4.665          214.4  gate
      500      4.665          214.4  gate
     1000      4.665          214.4  gate
     2000      3.000          333.3  cycles
     4000      1.500          666.7  cycles
     8000      0.750         1333.3  cycles
```

Below 214 Hz this gated measurement says nothing, however smooth it looks. To reach lower, raise the speaker and the microphone, move them away
from walls and cars, or move them closer together.

Set `"traces_gated": true` in your file if the traces were exported with this gate. Peaks and dips below the limit are then classed
`below_gate_limit` and get no EQ. Leave it `false` for a normal long sweep: room modes need the long window.

## Frequency-dependent windowing

One fixed window is a compromise. A frequency-dependent window (FDW) keeps a number of cycles instead: `W(f) = min(t_max_ms, 1000 * cycles / f)`,
with a resolution of `1000 / W(f)` Hz. The table above says for each band whether the cycles or the gate set the limit.

- 6 cycles show the tone of the speaker and leave out most of the room.
- 15 cycles keep more detail, and more of the reflections.

`t_max_ms` is the gate unless you give another. A longer one is allowed, but the report then has `"reflection_free": false`.

## Smoothing

All smoothing averages **power**, not dB, over the points from `f / 2^(1/2N)` to `f * 2^(1/2N)` for 1/N octave. At the ends of a trace only the
points that exist are used. A flat trace stays exactly flat.

`var`, the default, is made for full-range room traces, like the variable smoothing of REW:

| Range | Width |
|---|---|
| up to 100 Hz | 1/48 octave, which keeps sharp room modes |
| 100 Hz to 1 kHz | from 1/48 to 1/6 octave; log2(width) is linear in log2(f) |
| from 1 kHz | 1/6 octave, which removes the hash of comb filters |

<!-- exit 0 -->
```sh
python3 -m garage_audio.measurement_windowing_fft_engine smooth --preset two_car_5pos_workbench_sweep --fraction var
```

```text
two_car_5pos_workbench_sweep: smoothing var
       Hz  width oct  average dB  smoothed dB
     62.6     0.0208       81.76        81.76
    125.2     0.0255       75.64        75.64
    250.3     0.0477       79.97        79.97
    500.7     0.0892       79.92        79.93
   1001.4     0.1667       79.70        80.27
   2002.7     0.1667       80.81        80.82
   4005.5     0.1667       80.64        80.56
   8011.0     0.1667       81.01        80.75
```

With 1/3 octave a narrow mode looks lower and wider than it is, and an EQ made from that is wrong. If the grid of your trace is coarser than the
width, there is nothing to average and the points stay as they are.

## Why several positions prevent bad EQ

An EQ changes the sound in the whole garage. A mode of the room raises the same frequency nearly everywhere, so a cut helps everywhere. A
reflection makes a peak at one place and none at the next: a cut there takes sound away from everybody else.

At each frequency the engine calculates the power average of all positions and `sigma_db`, the population standard deviation of their dB values.
Then it looks for peaks and dips of at least 1.5 dB in the smoothed average:

| Class | When | EQ |
|---|---|---|
| `eq_safe_modal_peak` | Peak, sigma at most 2.5 dB, below the Schroeder frequency | Cut by the excess |
| `spatially_inconsistent_reflection` | Peak, sigma above 2.5 dB, at any frequency | None: treat the surface or move something |
| `above_schroeder_peak` | Peak, sigma at most 2.5 dB, at or above the Schroeder frequency | None: not a room mode |
| `non_minimum_phase_dip` | Dip | Never boosted |
| `below_gate_limit` | Anything below the gate limit of gated traces | None |

Here a car and a corner make a peak of 13 dB at one place and none at another:

<!-- exit 0 -->
```sh
python3 -m garage_audio.measurement_windowing_fft_engine analyze --preset high_variance_reflective_corner
```

```text
high_variance_reflective_corner: no_eq
  Gate 1.458 ms, valid from 686.0 Hz (traces are not gated)
  Schroeder 200.0 Hz (stated), smoothing var
  4 positions, sigma 1.71 dB on average, at most 5.60 dB at 125.2 Hz
       Hz  excess  sigma  class
    125.2    +8.5   5.60  spatially_inconsistent_reflection
    668.3    +2.3   0.55  above_schroeder_peak
   1317.5    +1.9   1.96  above_schroeder_peak
   2597.2    +1.6   3.67  spatially_inconsistent_reflection
   1945.7    +1.6   3.44  spatially_inconsistent_reflection
  Cuts: none
  - spatially_inconsistent_reflection: Differs between positions: do not EQ. Treat the reflecting surface, or move the speaker or the mic.
  - above_schroeder_peak: Above the Schroeder frequency: not a room mode, so no room EQ.
Read-only: no sound was played and no setting was applied.
```

A dip is a cancellation as a rule. A boost adds as much to the reflection as to the direct sound, so the dip stays and the amplifier and the driver
pay for it. The engine cannot see the phase in a magnitude trace, so it treats every dip that way.

Details that matter:

- **Sigma** in the decision is the one at the centre, or the RMS over 1/6 octave around it if that is higher. Two peaks that are shifted between
  positions cross at one frequency, where sigma alone would be 0.
- **Schroeder frequency**: `schroeder_hz`, else `2000 * sqrt(rt60_s / volume_m3)`, else 200 Hz.
- **Target**: flat, `target_db` (one level for each frequency) or `target_curve` (`[Hz, dB]` points). It is moved to the median level from 200 Hz to
  2 kHz unless `target_alignment` is `absolute`.
- **Q** is the centre divided by the width 3 dB below the peak, or at half the excess for peaks under 6 dB, from 0.5 to 10.
- **Overlap**: a weaker peak within 1/3 octave of a stronger one, or with an overlapping band, gets no cut of its own. It is listed in
  `suppressed_peaks`. The five strongest cuts are kept (`max_bands`).
- The first and the last point of a trace are never a peak, because one side is unknown.

## Your own garage

1. Put the microphone at ear height at the place where you listen most, then at 3 to 5 more places, at least 30 cm apart.
2. Use the same sweep level everywhere, at most -12 dBFS, and do not touch the volume in between.
3. Export each trace with the same frequencies and without smoothing.
4. Put them into one JSON file, at most 4 MB and 4096 points for each position. The lists are shortened here:

```json
{
  "name": "my garage",
  "geometry": {"d_direct_m": 2.4, "d_refl_m": 3.6, "fdw_cycles": 15},
  "rt60_s": 0.9,
  "volume_m3": 97,
  "measurement_dbfs": -18,
  "limiter_dbfs": -1,
  "freqs_hz": [20.0, 20.3, "..."],
  "positions": [
    {"name": "bench", "spl_db": [78.1, 78.4, "..."]},
    {"name": "hood", "spl_db": [76.9, 77.2, "..."]}
  ]
}
```

Only `positions` and the frequencies are needed. Each position may have its own `freqs_hz`, but they must all agree. More fields: `smoothing`,
`schroeder_hz`, `traces_gated`, `target_db`, `target_curve`, `target_alignment`, `max_bands`, `layout`, `crossover_hz`, and `requested_eq`, a list of
filters that is only checked against the safety bounds and never written to the configuration.

## The CamillaDSP configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.measurement_windowing_fft_engine dsp --preset clean_modal_peak_cut_only
```

```yaml
# Cut-only modal EQ: clean_modal_peak_cut_only (2.1)
# Outputs: 0 left, 1 right, 2 sub
# Replace both device names, and set the format and channel counts of your interface.
# Not applied. Never add a boost, and never remove the limiter.
# Crossover: 80 Hz. Use the one that was active during the measurement.
---
...
filters:
  modal_cut_1: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 54.96, "q": 5.38, "gain": -6.46}}
  main_highpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 80.0, "order": 4}}
  sub_lowpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 80.0, "order": 4}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
...
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["modal_cut_1"]}
  - {"type": "Mixer", "name": "split"}
  - {"type": "Filter", "channels": [0], "names": ["main_highpass", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["main_highpass", "limiter"]}
  - {"type": "Filter", "channels": [2], "names": ["sub_lowpass", "limiter"]}
```

The cuts come before the split, so left, right and sub all get them. The default layout is 2.1 with a Linkwitz-Riley crossover at `crossover_hz`
(80 Hz). Set it to the crossover that was active during the measurement. `--layout stereo` has only the cuts and the limiter.

The emitted text is read back and checked by the [DSP linter](dsp-linter.md). One violation or one warning is enough to refuse it. Replace the
device names, and measure again after you apply it. For seats with different weights, see the
[multi-seat consensus engine](multi-seat-eq-consensus-engine.md). For the place of the reflecting surface, see the
[early reflection engine](early-reflection-comb-filter-engine.md).

## Hard safety bounds

No option relaxes these. Each one gives exit status 2:

- a reflected path that is not longer than the direct one, or a distance of 0 or less
- `fdw_cycles` of 0 or less
- a measurement level above -12 dBFS
- an EQ gain above 0 dB, or a shelf with a Q above 0.7071
- a limiter outside -12 to -0.1 dBFS
- fewer than 2 positions, or positions with different frequencies
- a boolean, NaN or infinity where a number is expected, an unknown field or an unknown preset

<!-- exit 2 -->
```sh
python3 -m garage_audio.measurement_windowing_fft_engine analyze --preset unsafe_measurement_above_minus12_dbfs
```

```text
error: measurement_dbfs: -6 is above the ceiling of -12 dBFS
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.measurement_windowing_fft_engine gate --direct 2 --reflection 1.5
```

```text
error: d_refl_m: a reflected path must be longer than the direct path
```
