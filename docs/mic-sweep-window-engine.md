# Microphone sweep and gate window engine

Before you sweep a speaker in the garage, three things decide whether the curve means anything: when the first reflection
arrives, how far the sweep is above the noise, and whether the microphone points the way its calibration file expects. This
engine calculates all three and offers a CamillaDSP configuration that cannot play a sweep above **-12 dBFS**. The code is in
`garage_audio/mic_sweep_window_engine.py` (standard library only).

It is read-only: it plays nothing, records nothing, applies nothing and writes no file. The result is an estimate from the
values you type in, not a measurement. See the [limits of the model](#limits-of-the-model).

```mermaid
flowchart LR
    G[Speaker + mic geometry] --> F[Floor reflection]
    G --> C[Ceiling reflection]
    G --> S[Sidewall reflection]
    F --> E[Earliest arrival]
    C --> E
    S --> E
    E --> W[Gate window t_window<br/>and f_min]
    W --> N[Nearfield or ground-plane<br/>splice below f_min]
    A[Ambient noise + sweep SPL] --> R[SNR class]
    R --> P[Sweep length and averages<br/>never more level]
    P --> Y[Safe CamillaDSP YAML<br/>-12 dBFS sweep, -20 dBFS identify<br/>limiter last]
    N --> Y
```

## Command line

Run from the root of the checkout.

```sh
python3 -m garage_audio.mic_sweep_window_engine                  # all presets
python3 -m garage_audio.mic_sweep_window_engine --list-presets
python3 -m garage_audio.mic_sweep_window_engine --preset center_bay_1m_quasi_anechoic_sweep
python3 -m garage_audio.mic_sweep_window_engine --preset workbench_room_average_90deg_sweep --emit-yaml
python3 -m garage_audio.mic_sweep_window_engine --speaker-height-m 1.3 --mic-height-m 1.3 --mic-distance-m 0.8 \
    --ceiling-height-m 2.6 --sidewall-distance-m 1.8 --ambient-noise-floor-dba 48 --json
```

Values given together with `--preset` replace those of the preset. Without a preset they replace the defaults.

| Option | Default | Meaning |
|---|---|---|
| `--speaker-height-m`, `--mic-height-m` | 1.2, 1.2 | Above the floor, below the ceiling |
| `--mic-distance-m` | 1.0 | Speaker to microphone |
| `--ceiling-height-m`, `--sidewall-distance-m` | 2.7, 1.5 | Room height; nearest wall to the line from speaker to microphone |
| `--temp-c` | 20 | Air temperature |
| `--woofer-diameter-m` | 0.165 | For the nearfield distance |
| `--ambient-noise-floor-dba`, `--estimated-sweep-spl-dba` | 45, 80 | Both at the microphone, the sweep at the level below |
| `--mode` | sweep | `sweep` or `identify` |
| `--sweep-level-dbfs` | ceiling of the mode | At most -12 (`sweep`) or -20 (`identify`) |
| `--mic-orientation` | what the measurement needs | `0deg` or `90deg` |
| `--cal-file-orientation` | not given | `0deg` or `90deg`, of the loaded file |
| `--measurement-type` | from the mode | `single_speaker_quasi_anechoic`, `room_average`, `multi_speaker`, `subwoofer_mmm`, `channel_identify` |
| `--fb-hz`, `--subsonic-hpf-hz` | none | Port tuning and subsonic high-pass; with only `--fb-hz` the lowest allowed corner is used |
| `--limiter-dbfs` | -12 | From -12 to -0.1 |
| `--output-channels` | 2 | 1 to 8, passed through one to one |

| Exit status | Meaning |
|---|---|
| 0 | Evaluated, with or without advisories |
| 2 | Refused as unsafe or unusable; `error: ...` on stderr, and with `--json` also on stdout |

### Example

```text
$ python3 -m garage_audio.mic_sweep_window_engine --preset center_bay_1m_quasi_anechoic_sweep
== center_bay_1m_quasi_anechoic_sweep ==
speed of sound   343.42 m/s
direct           1.000 m, 2.91 ms
floor            2.973 m, 5.75 ms after the direct sound (first)
ceiling          3.353 m, 6.85 ms after the direct sound
sidewall         4.512 m, 10.23 ms after the direct sound
gate window      5.45 ms, valid from 183.6 Hz
nearfield        at most 18.1 mm from the woofer
level            -14 dBFS, mode sweep, ceiling -12 dBFS
SNR              42.0 dB: EXCELLENT_THD_AND_EQ
...
- Gate at 5.45 ms. Below 184 Hz splice in a nearfield sweep, at most 18 mm from the woofer, or a ground-plane sweep.
```

A refusal:

```text
$ python3 -m garage_audio.mic_sweep_window_engine --sweep-level-dbfs -6; echo "exit $?"
error: sweep_level_dbfs: -6 dBFS is above the -12 dBFS ceiling of mode sweep
exit 2
```

## Reflections and the gate

| Quantity | Equation |
|---|---|
| Speed of sound | `c = 331.3 + 0.606 * temp_c` |
| Direct path | `d_direct = mic_distance_m` |
| Floor | `d_floor = hypot(mic_distance_m, speaker_height_m + mic_height_m)` |
| Ceiling | `d_ceil = hypot(mic_distance_m, (ceiling_height_m - speaker_height_m) + (ceiling_height_m - mic_height_m))` |
| Sidewall | `d_side = hypot(mic_distance_m, 2 * sidewall_distance_m)` |
| First reflection | `t_first_reflection_ms = 1000 * (d_earliest - d_direct) / c` |
| Gate window | `t_window_ms = max(0.5, t_first_reflection_ms - 0.3)` |
| Lowest valid frequency | `f_min_window_hz = 1000 / t_window_ms` |
| Nearfield distance | `d_nearfield_max_m = 0.11 * woofer_diameter_m` |
| Nearfield range | up to about `c / (pi * woofer_diameter_m)`, where `ka = 1` |

The 0.3 ms are a margin for the start of the reflection. `f_min` is also the frequency resolution of the gated curve: a gate
of 5.45 ms has one independent point every 184 Hz, however smooth the curve looks.

Below `f_min`, measure separately and splice:

- **Nearfield**: the microphone almost touches the centre of the woofer cone. Closer is better. At the limit of 0.11 diameters
  an ideal piston already reads about 2 dB low at low frequencies; matching the level at the splice removes that offset. A port needs its own
  nearfield sweep, and the baffle step is missing from the curve.
- **Ground plane**: speaker and microphone both on the floor, far from the walls. The floor reflection then arrives with the
  direct sound.

To get a longer window, raise speaker and microphone to half the ceiling height and move away from the walls. Moving the
microphone closer also helps.

The engine warns in three cases: `WINDOW_CONTAINS_REFLECTION` when the 0.5 ms minimum is longer than the time to the reflection,
`UNEQUAL_HEIGHTS` when the direct path is longer than the equation assumes, with the shorter gate to use, and
`SPLICE_ABOVE_NEARFIELD_RANGE`.

Do not gate a room average. For those the reflections belong to the result, and the window is only information.

## Signal to noise ratio

`snr_db = estimated_sweep_spl_dba - ambient_noise_floor_dba`

| SNR | Class | Use |
|---|---|---|
| 35 dB or more | `EXCELLENT_THD_AND_EQ` | Distortion and EQ |
| 25 to below 35 dB | `GOOD_FOR_EQ` | EQ |
| 15 to below 25 dB | `MARGINAL_USE_LONGER_SWEEP_OR_AVERAGES` | Only with the plan below |
| below 15 dB | `UNUSABLE_TOO_NOISY` | Remove the noise first |

The plan aims at 25 dB. The model counts from one sweep of 262144 samples:

`effective_snr_db = snr_db + 3 * log2(sweep_length / 262144) + 3 * log2(averages)`

| Samples | Seconds at 48 kHz | Gain |
|---|---|---|
| 262144 | 5.5 | 0 dB |
| 524288 | 10.9 | +3 dB |
| 1048576 | 21.8 | +6 dB |

It takes the fewest averages, then the shortest sweep, up to 16 averages. The JSON output lists the alternatives under
`snr.options`. If 16 of the longest sweeps are not enough, the flag is `SNR_TARGET_NOT_REACHED`. **The level is never part of the
plan.**

The +3 dB hold for random noise. A steady hum from a compressor may not average out, so switch it off if you can. Averages are
coherent only if the sweeps are aligned: a USB microphone runs on its own clock, so use a timing reference.

## UMIK-1: 0 or 90 degrees

| | 0deg | 90deg |
|---|---|---|
| Points at | The speaker | The ceiling |
| Calibration file | 0deg | 90deg |
| Use | One speaker, on axis, gated | Room average, several speakers, subwoofer with the moving microphone method (MMM) |
| `--measurement-type` | `single_speaker_quasi_anechoic` | `room_average`, `multi_speaker`, `subwoofer_mmm` |

| Flag | Meaning |
|---|---|
| `ORIENTATION_MEASUREMENT_MISMATCH` | The microphone does not point the way this measurement needs |
| `CAL_FILE_ORIENTATION_MISMATCH` | The file is for the other direction, so the treble is wrong |

A mismatch is an advisory with exit status 0; an unknown orientation gives 2. For `channel_identify` the direction of the
microphone does not matter. To check the calibration file itself, use the
[microphone calibration engine](mic-calibration-engine.md).

## Presets

| Preset | First reflection | Window | f_min | SNR | Plan | Level |
|---|---|---|---|---|---|---|
| `center_bay_1m_quasi_anechoic_sweep` | Floor, 5.75 ms | 5.45 ms | 183.6 Hz | 42.0 dB, excellent | 1 x 262144 | -14 dBFS |
| `workbench_room_average_90deg_sweep` | Floor, 3.07 ms | 2.77 ms | 360.5 Hz | 37.0 dB, excellent | 1 x 262144 | -12 dBFS |
| `direct_channel_identify_minus20_safe` | Floor, 4.66 ms | 4.36 ms | 229.4 Hz | 29.0 dB, good | 1 x 262144 | -20 dBFS |
| `noisy_hvac_garage_averaging_advisory` | Floor, 3.27 ms | 2.97 ms | 336.3 Hz | 15.5 dB, marginal | 4 x 1048576: 27.5 dB | -12 dBFS |

For the noisy garage, 8 x 524288 samples give the same 27.5 dB. The second and third preset have a 21 Hz subsonic high-pass for a
port tuned to 28 Hz.

| Preset that is always refused | Reason |
|---|---|
| `unsafe_sweep_above_minus_12_dbfs` | A sweep at -6 dBFS |
| `unsafe_identify_above_minus_20_dbfs` | A channel identification at -12 dBFS |
| `unsafe_limiter_bypass` | No limiter |

`--all-presets` evaluates the first four, shows the other three as refused, and exits with 0.

## Safety invariants

- A sweep is at most -12 dBFS and an identification at most -20 dBFS. Exactly these values are allowed.
- Every output ends with a Limiter from -12 to -0.1 dBFS, -12 by default.
- With a port, every output has a fourth-order Butterworth high-pass at `max(18, 0.75 * fb_hz)` Hz or above.
- `--allow-sweep-over-minus-12`, `--allow-identify-over-minus-20` and `--bypass-limiter` exist only to be refused clearly.
- The emitted YAML is read back, checked against these rules and passed through the DSP linter. One violation or warning refuses it.

The gain in the YAML expects a **full-scale (0 dBFS) sweep** from the measurement program. If that program already plays at -12
dBFS, the result is -24 dBFS, which is safe but noisier.

The configuration has no crossover. Do not use it for an active speaker: a tweeter wired directly to an amplifier needs its
high-pass. Replace the placeholder devices in a copy, turn the amplifier down, and raise it slowly to the level you want.

## Limits of the model

- Only the first reflection of the floor, the ceiling and one sidewall. A car, a bench or a cabinet can reflect earlier: look at the
  impulse response.
- Speaker and microphone are taken to be equally far from the sidewall, and the speaker to be a point.
- One dBA number describes neither the bass noise nor a hum. Compare the noise floor and the sweep per band.
- The sweep SPL is your estimate at the level you gave. The engine does not know the amplifier or the sensitivity.

See also the [measurement workflow](measurement-workflow.md) and the
[spatial averaging engine](multi-mic-spatial-averaging-engine.md).
