# Asymmetric workbench engine

A workbench is rarely in the middle between the speakers. This engine calculates how far the stereo image falls towards the nearer speaker, delays and
trims **that speaker only**, checks what happens when you walk along the bench, and writes a CamillaDSP configuration that the
[DSP linter](dsp-linter.md) has checked. The code is `garage_audio/asymmetric_workbench_engine.py`, standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## What goes wrong off center

```mermaid
flowchart LR
    A["Off-center workbench<br/>d_L ≠ d_R"] --> B["Haas precedence:<br/>nearer speaker arrives first"]
    A --> C["Inverse-square law:<br/>nearer speaker is louder"]
    B --> D["Image collapses<br/>to the nearer speaker"]
    C --> D
    D --> E["Nearer speaker only:<br/>delay 0 to 20 ms"]
    E --> F["Nearer speaker only:<br/>trim -12 to 0 dB"]
    F --> G["Limiter, last on both outputs"]
    G --> H{"Walk along the bench:<br/>timing error above 2.5 ms?"}
    H -- no --> I["One sweet spot works"]
    H -- yes --> J["Several people:<br/>mono sum or a mild trim"]
```

Two effects add up. The ear places a sound where it arrives from **first**, which is the precedence or Haas effect: about a millisecond is enough to pull
a phantom center almost completely into the nearer speaker. That speaker is also **louder**, as its path is shorter. Turning up the far
speaker does not cure the timing, and costs headroom. Delaying and lowering the nearer one cures both.

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.asymmetric_workbench_engine --preset left_wall_workbench_asymmetric_aligned
```

```text
left_wall_workbench_asymmetric_aligned: pass, HAAS_COLLAPSED_TO_NEAR_SPEAKER
  Distances     left 1.60 m, right 3.10 m, nearer: left
  Speakers      2.00 m apart (assumed)
  Imbalance     1.50 m, 4.37 ms, 5.74 dB free field, 4.31 dB damped
  Correction    left: delay 4.37 ms, trim -4.31 dB; right: unchanged
  Walk -1.00 m  timing error 0.76 ms, ok
  Walk +1.00 m  timing error 1.96 ms, ok
  Mode          single_sweet_spot_alignment
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The left speaker leads by 4.37 ms, so it gets that delay and a cut. The right speaker is not touched. A long bench for two people is different:

<!-- exit 0 -->
```sh
python3 -m garage_audio.asymmetric_workbench_engine --preset long_two_person_bench_walk_advisory
```

```text
long_two_person_bench_walk_advisory: warn, HAAS_COLLAPSED_TO_NEAR_SPEAKER
  Distances     left 1.40 m, right 3.40 m, nearer: left
  Speakers      2.40 m apart (assumed)
  Imbalance     2.00 m, 5.82 ms, 7.71 dB free field, 5.78 dB damped
  Correction    left: delay 5.82 ms, trim -5.78 dB; right: unchanged
  Walk -1.50 m  timing error 0.78 ms, ok
  Walk +1.50 m  timing error 3.77 ms, out of balance
  Mode          mono_sum_or_mild_trim_only
  WARN: walk: 1.5 m along the bench the timing is off by up to 3.77 ms (limit 2.5 ms), so this alignment suits one person at one spot. For several people, or for work along the bench, use a mono sum or only a mild cut-only trim.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Your own bench, with two tape measurements from the ear to each speaker:

<!-- exit 0 -->
```sh
python3 -m garage_audio.asymmetric_workbench_engine --d-left-m 2.0 --d-right-m 2.6 --speaker-spacing-m 2.2 --bench-walk-offset-m 0.5
```

```text
command line: pass, HAAS_COLLAPSED_TO_NEAR_SPEAKER
  Distances     left 2.00 m, right 2.60 m, nearer: left
  Speakers      2.20 m apart (given)
  Imbalance     0.60 m, 1.75 ms, 2.28 dB free field, 1.71 dB damped
  Correction    left: delay 1.75 ms, trim -1.71 dB; right: unchanged
  Walk -0.50 m  timing error 1.20 ms, ok
  Walk +0.50 m  timing error 1.38 ms, ok
  Mode          single_sweet_spot_alignment
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Or with a floor plan, all in metres. The axes may point anywhere, as long as all three points use the same ones:

<!-- exit 0 -->
```sh
python3 -m garage_audio.asymmetric_workbench_engine --lx 0 --ly 0 --rx 2.4 --ry 0 --px 0.6 --py 1.8 --bench-walk-offset-m 0.4
```

```text
command line: pass, HAAS_COLLAPSED_TO_NEAR_SPEAKER
  Distances     left 1.90 m, right 2.55 m, nearer: left
  Speakers      2.40 m apart (coordinates)
  Imbalance     0.65 m, 1.89 ms, 2.55 dB free field, 1.91 dB damped
  Correction    left: delay 1.89 ms, trim -1.91 dB; right: unchanged
  Walk -0.40 m  timing error 1.12 ms, ok
  Walk +0.40 m  timing error 1.24 ms, ok
  Mode          single_sweet_spot_alignment
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The configuration alone:

<!-- exit 0 -->
```sh
python3 -m garage_audio.asymmetric_workbench_engine --preset right_tool_chest_mild_offset --emit-yaml
```

```text
# Asymmetric workbench alignment: right_tool_chest_mild_offset
# Outputs: 0 left, 1 right
# Nearer speaker: right
# Replace both device names, and set the format and channel counts of your interface.
# Never boost the far speaker, and never remove the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  near_delay: {"type": "Delay", "parameters": {"delay": 2.0383, "unit": "ms", "subsample": false}}
  near_trim: {"type": "Gain", "parameters": {"gain": -1.7996, "inverted": false, "mute": false}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["near_delay", "near_trim", "limiter"]}
```

An unsafe request is refused, and never prints a configuration:

<!-- exit 2 -->
```sh
python3 -m garage_audio.asymmetric_workbench_engine --preset unsafe_extreme_asymmetry_over_20ms
```

```text
error: geometry: a path difference of 8.00 m needs 23.30 ms of delay, and more than 20 ms is never allowed. Move the speakers or the bench.
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.asymmetric_workbench_engine --preset left_wall_workbench_asymmetric_aligned --allow-far-speaker-boost
```

```text
error: --allow-far-speaker-boost: boosting the far speaker is never allowed: it costs headroom and heat. Cut the nearer one.
```

| Option | Default | What it does |
|---|---|---|
| `--preset NAME` | | Analyse a built-in bench |
| `--list-presets` | | List the presets |
| `--all-presets` | | Analyse every safe preset, and show why the unsafe ones are refused |
| `--d-left-m`, `--d-right-m` | | Distance from the listener to each speaker, 0.05 to 100 m |
| `--lx --ly --rx --ry --px --py` | | Instead: left speaker, right speaker and listener on a floor plan |
| `--speaker-spacing-m` | assumed | Distance between the speakers, only together with the two distances |
| `--temp-c` | 20 | Air temperature, -40 to 60 |
| `--room-damping-factor` | 0.75 | Share of the level difference that is trimmed, 0.5 to 1.0 |
| `--bench-walk-offset-m` | 1.0 | How far the walk check moves to each side, 0 to 20 m |
| `--delay-ms`, `--trim-db` | computed | Your own values for the nearer speaker, within the safe limits |
| `--limiter-dbfs` | -1.0 | Ceiling of the limiter, -12.0 to -0.1 |
| `--json` | | Print the whole report, with the lint result and the YAML |
| `--emit-yaml` | | Print only the CamillaDSP configuration; not together with `--json` |
| `--allow-far-speaker-boost`, `--allow-delay-over-20ms`, `--bypass-limiter` | | **Always refused** |

A preset can be combined with the settings from `--temp-c` to `--limiter-dbfs`, but not with another geometry. Exit status: **0** for a finished analysis, also one with
warnings, and for `--all-presets`; **2** for a refusal or a wrong option.

## The presets

| Preset | Left / right | Result |
|---|---|---|
| `centered_detailing_bay_symmetric` | 2.5 / 2.5 m | `CENTERED_STEREO`: no delay, no trim |
| `left_wall_workbench_asymmetric_aligned` | 1.6 / 3.1 m | Collapsed; left gets 4.37 ms and -4.31 dB |
| `right_tool_chest_mild_offset` | 2.9 / 2.2 m | Collapsed; right gets 2.04 ms and -1.80 dB |
| `long_two_person_bench_walk_advisory` | 1.4 / 3.4 m, walk 1.5 m | Collapsed; the walk check advises a mono sum or a mild trim |
| `unsafe_boost_far_speaker` | 1.6 / 3.1 m | Refused |
| `unsafe_extreme_asymmetry_over_20ms` | 1.0 / 9.0 m | Refused: 23.3 ms |
| `unsafe_limiter_bypass` | 1.6 / 3.1 m | Refused |

## The formulas

| Figure | Formula |
|---|---|
| Distances | `d_L = sqrt((lx - px)^2 + (ly - py)^2)`, and the same for `d_R` |
| Speed of sound | `c = 331.3 + 0.606 * temp_c` m/s |
| Path difference | `delta_d_m = abs(d_far - d_near)` |
| Arrival lead of the nearer speaker | `delta_t_ms = 1000 * delta_d_m / c` |
| Level advantage of the nearer speaker | `delta_spl_db = 20 * log10(d_far / d_near)` |
| Damped level advantage | `delta_spl_damped_db = delta_spl_db * room_damping_factor` |
| Delay of the nearer speaker | `delay_ms = delta_t_ms` |
| Trim of the nearer speaker | `trim_db = max(-12, -delta_spl_damped_db)` |

Example for 1.6 and 3.1 m at 20 °C: `c` = 343.42 m/s, the difference is 1.5 m or 4.37 ms, and 5.74 dB in a free field. With the factor 0.75 the trim is -4.31 dB.

The **damping factor** is there because the inverse-square law only holds for the direct sound. Concrete and steel reflect strongly, and this diffuse
sound is about equally loud everywhere, so the real difference is smaller. Use 1.0 for a well treated room or close speakers, and 0.5 for a bare
garage. It is a rule of thumb: a measurement at the bench is better, and can be given as `--trim-db`.

Distances that differ by a micrometre or less count as equal: the near channel is then `symmetric`, and there is no delay or trim.

## The diagnosis

It describes the image **before** the correction, from the undamped level. The first rule that fits decides:

| Diagnosis | Rule |
|---|---|
| `HAAS_COLLAPSED_TO_NEAR_SPEAKER` | `delta_t_ms` above 1.2 |
| `SHIFTED_IMAGE` | `delta_t_ms` above 0.3, up to and including 1.2 |
| `SHIFTED_IMAGE` | `delta_t_ms` of 0.3 or less, but `delta_spl_db` above 0.5: a level difference alone also moves the image. Typical very close to the speakers |
| `CENTERED_STEREO` | `delta_t_ms` of 0.3 or less and `delta_spl_db` of 0.5 or less |

Any path difference is corrected, also one that is still `CENTERED_STEREO`.

## One person or several

A delay is right at **one spot**. Half a metre along the bench both paths have changed, one longer and one shorter, and the fixed delay no longer fits.
The engine moves the listener by `bench_walk_offset_m` in both directions, **parallel to the line between the speakers**, and calculates:

```text
residual_ms = 1000 * (d_L' - d_R') / c + delay_ms      left speaker delayed
residual_ms = 1000 * (d_L' - d_R') / c - delay_ms      right speaker delayed
```

A positive residual means that the right speaker leads. If it is more than 2.5 ms either way at one of the two positions, the report warns.

| `recommended_mode` | When | What to do |
|---|---|---|
| `single_sweet_spot_alignment` | Up to 2.5 ms at both positions | Load the delay and the trim, and work at that spot |
| `mono_sum_or_mild_trim_only` | More than 2.5 ms at a position | For one person who stays put the alignment is still right. For several people, play a mono sum as background music, or skip the delay and use only a mild trim |

"Up to 2.5 ms" is not the same as a stable image: above 1.2 ms the phantom center is already pulled to one side. The limit only separates a usable bench from one
where the delay does more harm than good.

The YAML always has the alignment for the one spot, also with the warning. For a mild trim alone, give your own values:

<!-- exit 0 -->
```sh
python3 -m garage_audio.asymmetric_workbench_engine --preset long_two_person_bench_walk_advisory --delay-ms 0 --trim-db -2
```

```text
long_two_person_bench_walk_advisory: warn, HAAS_COLLAPSED_TO_NEAR_SPEAKER
  Distances     left 1.40 m, right 3.40 m, nearer: left
  Speakers      2.40 m apart (assumed)
  Imbalance     2.00 m, 5.82 ms, 7.71 dB free field, 5.78 dB damped
  Correction    left: delay 0.00 ms, trim -2.00 dB; right: unchanged
  Walk -1.50 m  timing error 6.60 ms, out of balance
  Walk +1.50 m  timing error 2.06 ms, ok
  Mode          mono_sum_or_mild_trim_only
  WARN: walk: 1.5 m along the bench the timing is off by up to 6.60 ms (limit 2.5 ms), so this alignment suits one person at one spot. For several people, or for work along the bench, use a mono sum or only a mild cut-only trim.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The timing error stays, and so does the warning: a trim only makes the nearer speaker less dominant. The engine writes no mono sum; use the mono
setting of your player or amplifier.

### Only two distances

Two distances do not say how far apart the speakers are, but the walk check needs it. Without `--speaker-spacing-m` the engine assumes

```text
spacing = min(d_L + d_R, max(2.0 m, 1.2 * abs(d_L - d_R)))
```

It then puts the speakers at `(-spacing / 2, 0)` and `(+spacing / 2, 0)`, and the listener at

```text
x = (d_L^2 - d_R^2) / (2 * spacing)
y = sqrt(d_L^2 - (x + spacing / 2)^2)
```

The factor 1.2 keeps the listener off the line through both speakers, and the sum is the widest spacing that is possible at all. The assumption changes
**only the walk check**, never the delay, the trim or the diagnosis. The report says `assumed`; measure the spacing for a result you can trust.

## Safety

- Only the nearer speaker is changed. The far one has no filter but the limiter: no boost, no delay.
- The delay is 0 to 20 ms, never negative. A layout that needs more is refused, not shortened.
- The trim is -12 to 0 dB. A level difference beyond that is cut by 12 dB, with a warning.
- The limiter is last on both outputs, from -12.0 to -0.1 dBFS, and cannot be left out.
- The emitted text is read back, and must pass these rules and the linter with 0 violations and 0 warnings. Otherwise nothing is returned.

Refused with exit status 2, and with a `WorkbenchError` in Python:

- `allow_far_boost`, `allow_delay_over_20ms` or `bypass_limiter`, and any `far_gain_db` other than 0
- a `trim_db` above 0 or below -12, or a `delay_ms` below 0 or above 20
- distances of zero or less, below 0.05 m or above 100 m, and speakers or a listener at the same place
- a damping factor outside 0.5 to 1.0, a negative walk offset, a limiter outside its range
- numbers that are not finite, a spacing that forms no triangle with the distances, and unknown fields

The configuration is stereo in and stereo out, with placeholder device names. It has no crossover and no high-pass: do not use it as it is for bi-amped speakers
or a ported sub. Read the [safety invariants](guides/safety-invariants.md) before you load any configuration.

## Limits of the model

- It is a floor plan: measure to ear height with a tape and use the distances if the speakers hang high.
- It knows only the direct sound. Reflections from the wall behind the bench can also pull the image; see the
  [early reflection engine](early-reflection-comb-filter-engine.md).
- The walk check looks at the timing only, not at the level or at the angle to the speakers.
- CamillaDSP rounds the delay to a whole sample, at 48 kHz to within about 0.01 ms.

## From Python

```python
from garage_audio.asymmetric_workbench_engine import analyze

report = analyze({'name': 'my bench', 'd_left_m': 1.6, 'd_right_m': 3.1, 'bench_walk_offset_m': 0.5})
print(report['diagnosis'], report['alignment'], report['recommended_mode'], report['lint'])
```

The fields are the options with underscores, plus `name`, `sample_rate_hz` (44100 to 192000, default 48000), `far_gain_db` (only 0) and the three switches
(only `False`).

## Related pages

- [Speaker placement and imaging guide](guides/speaker-placement-and-imaging-guide.md): move the speakers first, then use DSP
- [Imaging advisor](imaging-advisor.md): stereo symmetry together with the side walls
- [Speaker directivity and toe-in engine](speaker-directivity-toe-in-engine.md): the treble off axis
- [Coverage advisor](coverage-advisor.md): even sound for a whole workshop instead of one spot
