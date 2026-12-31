# Crossover phase-slope engine

A subwoofer and the main speakers can each measure well and still leave a hole at the crossover, because they arrive with a
different phase. This engine adds both as complex numbers, finds the delay and the polarity that make the sum flattest, reports
the group delay, and offers a CamillaDSP configuration that **only cuts**. The code is in
[`garage_audio/crossover_phase_slope_engine.py`](../garage_audio/crossover_phase_slope_engine.py) (standard library only).

It is read-only: it plays nothing, applies nothing and writes no file. The result is an estimate from the values you type in,
not a measurement. See the [limits of the model](#limits-of-the-model).

```mermaid
flowchart LR
    A[Mains + sub acoustic roll-off<br/>+ electrical crossover<br/>+ distance] --> B[Complex phase slope<br/>delay and polarity sweep]
    B --> C[Coherent sum<br/>+ group-delay report]
    C --> D[Cut-only CamillaDSP<br/>+ limiter, always last]
```

## Command line

Run from the root of the checkout.

```sh
python3 -m garage_audio.crossover_phase_slope_engine                  # all presets
python3 -m garage_audio.crossover_phase_slope_engine --list-presets
python3 -m garage_audio.crossover_phase_slope_engine --preset lr2_80hz_polarity_flip_required
python3 -m garage_audio.crossover_phase_slope_engine --preset lr4_70hz_ported_28hz_sub_phase_matched --emit-yaml
python3 -m garage_audio.crossover_phase_slope_engine --crossover-type LR4 --crossover-hz 90 \
    --mains-distance-m 2.5 --sub-distance-m 3.8 --sub-enclosure ported --sub-fb-hz 30 --json
```

Values given together with `--preset` replace those of the preset. Without a preset they replace the defaults.

| Option | Default | Meaning |
|---|---|---|
| `--crossover-type` | LR4 | LR2, LR4, BW2 or BW4 |
| `--crossover-hz` | 80 | 40 to 200 Hz |
| `--mains-enclosure`, `--mains-f3-hz` | sealed, 55 | Natural roll-off of the mains and its -3 dB point |
| `--sub-enclosure`, `--sub-f3-hz` | sealed, 28 | The -3 dB point is used for a sealed subwoofer |
| `--sub-fb-hz` | 28 | Port tuning, used for a ported subwoofer |
| `--subsonic-hpf-hz` | the floor | Ported only; at least the larger of 18 Hz and 0.75 × port tuning |
| `--mains-distance-m`, `--sub-distance-m` | 3, 3 | From the listening position |
| `--temperature-c` | none | Without it, c is 343.0 m/s; with it, 331.3 + 0.606 T |
| `--delay-ms`, `--polarity` | swept | Judge a fixed delay (0 to 20 ms) or polarity (1 or -1) instead |
| `--mains-trim-db`, `--sub-trim-db` | 0, 0 | -24 to 0 dB, to bring both to the same level |
| `--limiter-db` | -1 | -12 to -0.1 dBFS |
| `--json`, `--emit-yaml` | off | Everything as JSON; the CamillaDSP configuration |

The exit status is 0 for a result and 2 for a refusal, with `error: ...` on stderr.

Output for the LR2 preset:

```text
== lr2_80hz_polarity_flip_required ==
crossover     LR2 at 80 Hz
mains         sealed f3 30 Hz, 3 m away
subwoofer     sealed f3 25 Hz, 3 m away
alignment     sub +0.00 ms (optimized; distance alone 0.00 ms), subwoofer polarity -1
baseline      RMS 12.80 dB, dip -26.30 dB at 80 Hz, phase error 174.4 deg, peak group delay 44.02 ms
optimized     RMS 0.26 dB, dip -0.76 dB at 40 Hz, phase error -5.6 deg, peak group delay 7.28 ms
limiter       -1 dBFS, last on every output
dsp_linter    pass, 0 violations, 0 warnings
flags         SUB_POLARITY_INVERTED, DELAY_AT_RANGE_END
- Invert the subwoofer in the DSP only, not at the cable as well.
- The best delay is at the end of the range, 0 ms. Moving the subwoofer may improve the sum further.
```

## Presets

Left of each arrow is the baseline, without delay and with normal polarity; right of it is the optimized result. All values are
from 0.5 to 2 times the crossover.

| Preset | Alignment | RMS deviation, dB | Deepest dip, dB | Phase error at the crossover, degrees | Peak group delay, ms |
|---|---|---|---|---|---|
| `lr4_80hz_sealed_sub_aligned` | sub 2.40 ms, +1 | 2.02 → 0.63 | -3.31 → -1.23 | 68.7 → -0.5 | 8.51 → 9.91 |
| `lr2_80hz_polarity_flip_required` | sub 0.00 ms, -1 | 12.80 → 0.26 | -26.30 → -0.76 | 174.4 → -5.6 | 44.02 → 7.28 |
| `lr4_70hz_ported_28hz_sub_phase_matched` | mains 6.20 ms, +1 | 6.10 → 0.36 | -13.73 → -1.07 | -151.1 → 5.1 | 29.34 → 29.97 |
| `bw4_100hz_compact_workbench_satellites` | sub 1.95 ms, +1 | 1.21 → 0.30 | -0.81 → -0.91 | -5.6 → -75.8 | 7.11 → 8.93 |

* **`lr4_80hz_sealed_sub_aligned`**: the subwoofer is 1.2 m closer, which is 3.50 ms. The best delay is shorter, because the
  roll-off of the mains at 55 Hz already advances their phase at 80 Hz. A tape measure alone would miss this.
* **`lr2_80hz_polarity_flip_required`**: equal distances. No delay is needed, only the inverted polarity.
* **`lr4_70hz_ported_28hz_sub_phase_matched`**: the subwoofer is 2.1 m farther away, so the mains wait for it.
* **`bw4_100hz_compact_workbench_satellites`**: the optimized phase error is *larger*, on purpose; see
  [Butterworth](#butterworth).

Alignment does not lower the group delay as such. The delay left over is that of the crossover, the boxes and the subsonic
high-pass; what disappears is the extreme value next to a null, as with LR2.

Three more presets exist to show the refusals, and end with exit status 2: `unsafe_negative_sub_delay` (-3 ms),
`unsafe_delay_over_20ms` (24 ms) and `unsafe_ported_subsonic_below_floor` (15 Hz for a port at 28 Hz, which needs 21 Hz).
`--all-presets` lists them as refused and ends with 0.

## The transfer functions

With s = j f / f<sub>c</sub>:

| Type | Low-pass | High-pass | Each branch at f<sub>c</sub> |
|---|---|---|---|
| LR2 | 1 / (1 + s)² | s² / (1 + s)² | -6 dB |
| LR4 | 1 / (s² + √2 s + 1)² | s⁴ / (s² + √2 s + 1)² | -6 dB |
| BW2 | 1 / (s² + √2 s + 1) | s² / (s² + √2 s + 1) | -3 dB |
| BW4 | two sections, Q = 0.5412 and 1.3066 | the same × s⁴ | -3 dB |

LR4 is a Butterworth filter of order 2, squared. The form 1 / (1 + s)⁴ that is sometimes quoted for it is a different filter: it
is at -12 dB at the crossover, and its sum is not flat.

Each branch is multiplied by its acoustic roll-off and by its flight time, exp(-j 2π f d / c). Sealed boxes are a Butterworth
high-pass of order 2, ported ones of order 4; a ported subwoofer also gets its subsonic high-pass of order 4.

### LR2 needs the inverted polarity, LR4 does not

At the crossover s = j. For LR2, HP / LP = s² = -1 at that point, and s² is negative at every frequency: the branches are always
180 degrees apart. Added, they cancel completely at the crossover. Subtracted, they give (1 - s) / (1 + s), whose level is 0 dB
everywhere. For LR4, HP / LP = s⁴ is always positive, so the branches are in phase and the plain sum is flat.

The roll-off of the real speakers changes this. A sealed box at 55 Hz advances the mains at 80 Hz by about 60 degrees, which is why
the engine sweeps both polarities for every type instead of relying on the rule.

### Butterworth

Both branches are at -3 dB at the crossover. In phase they add up to +3 dB; the sum is flat only when they are about 90
degrees apart. The sweep looks for the flattest sum, so with BW2 and BW4 it ends near that angle.

## The sweep

* The delay goes on the closer speaker: the subwoofer or the mains. At equal distances it is the subwoofer.
* Both polarities are tried from 0 to 20 ms in steps of 0.2 ms, then ±0.2 ms around the best in steps of 0.05 ms.
* The best is the one with the smallest RMS deviation from 0 dB. Between equal results the smaller phase error wins.
* Group delay is -dφ / d(2πf), from differences of the unwrapped phase, without the flight time of the farther speaker. The peak
  is the value with the largest magnitude. Points in a null below -60 dB are left out, as the phase jumps there.

## Safety

These limits hold for every configuration, and there is no switch to lift them:

* Delay from 0 to 20 ms, never negative.
* Trims of 0 dB or less. No filter boosts.
* A ported subwoofer always has a subsonic high-pass, at the larger of 18 Hz and 0.75 × port tuning, or above.
* A limiter from -12 to -0.1 dBFS, last on all three outputs.
* Crossover from 40 to 200 Hz.
* The [DSP linter](../garage_audio/dsp_linter.py) must report no violation and no warning.

`--allow-negative-delay`, `--allow-delay-over-20ms`, `--allow-positive-trim` and `--bypass-limiter` are recognized only to be
refused.

The device names in the YAML are placeholders. Replace them, start at a low volume and measure the result before you rely on it.

## Limits of the model

* Both branches are taken as equally loud once the trims are applied. The trims go into the configuration, not into the sum.
* The boxes are ideal Butterworth alignments. A real port or a high Qtc has a different phase.
* No room: modes and reflections often move the response at 80 Hz by more than the crossover does. Check with a measurement.
* Left and right mains are taken as equally far away.
* The filters are analog prototypes. At 48 kHz the digital ones differ negligibly below 200 Hz.
