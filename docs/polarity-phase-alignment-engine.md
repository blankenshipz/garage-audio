# Polarity and phase alignment engine

Bass that gets weaker when you switch the second speaker on is usually not a broken driver or a bad room. Two sources are cancelling: one is
wired with + and - swapped, one arrives late, or the crossover leaves them in opposition. This engine finds which, and solves the
polarity and delay that undo it. It never boosts anything to fill the hole.

```sh
python3 -m garage_audio.polarity_phase_alignment_engine --preset inverted_right_main_wiring
```

**It is read-only.** It opens no audio device, writes no file and applies no setting. It calculates with the values you give it, so it is only
as good as your measurement.

## Find swapped wiring

1. Turn the amplifiers down. Measure the impulse response of one speaker at a time, from the same microphone position.
2. Look at the first large peak. Up is `peak_sign` 1, down is `peak_sign` -1. Note its time as `arrival_ms`, with the same time reference for
   every speaker, or measure the distance to the microphone as `distance_m`.
3. Run the engine. A negative peak gets the flag `POLARITY_INVERTED`.
4. Check + and - at both ends of the cable first. **Correct the wiring or invert in the DSP, never both.** After a change of the wiring,
   measure again before you use any polarity from an earlier report.

A subwoofer has a slow impulse whose first peak is hard to read. Filters can also turn the peak of a correctly wired speaker over, and
some speakers have a driver reversed on purpose. Treat a negative peak as a reason to check the cable, not as proof.

This is the output of the command above:

```text
Right main speaker wired with + and - swapped
Reference: R (speed of sound 343.42 m/s at 20 C)
Flags: POLARITY_INVERTED, DELAY_MISALIGNED, PHASE_NULL_RISK

channel      peak  arrival ms  delay ms  invert  flags
L              +1       8.153     0.582      no  DELAY_MISALIGNED
R              -1       8.736     0.000     yes  POLARITY_INVERTED

Summation over 0.5 to 2 Fc, dB relative to one source (+6.02 is ideal):
pair              Fc Hz   before   worst   after   worst  recovery  flags before
L+R                80.0    -9.38  -16.70   +6.02   +6.02    +15.40  POLARITY_INVERTED, DELAY_MISALIGNED, PHASE_NULL_RISK
overall                    -9.38  -16.70   +6.02   +6.02    +15.40

Do:
- L: delay by 0.582 ms.
- R: the impulse peak is negative. Check + and - at the amplifier and the speaker first. Correct the wiring or invert in the DSP, never both.
- R: invert the polarity.

Read-only: nothing was played or applied. Recovery comes from delay and polarity only, never from a boost.
```

## Solve a null at the crossover

A ported sub is often far out of phase with the mains at the crossover, although it is wired correctly:

```sh
python3 -m garage_audio.polarity_phase_alignment_engine --preset ported_sub_180_phase_null
```

```text
Ported sub in opposition to the mains at the crossover
Reference: Sub1 (speed of sound 343.42 m/s at 20 C)
Flags: POLARITY_INVERTED, DELAY_MISALIGNED, PHASE_NULL_RISK

channel      peak  arrival ms  delay ms  invert  flags
L              +1       8.736     0.582      no  DELAY_MISALIGNED
R              +1       8.736     0.582      no  DELAY_MISALIGNED
Sub1           +1       9.318     0.000     yes  -

Summation over 0.5 to 2 Fc, dB relative to one source (+6.02 is ideal):
pair              Fc Hz   before   worst   after   worst  recovery  flags before
L+R                80.0    +6.02   +6.02   +6.02   +6.02     +0.00  -
L+Sub1             80.0   -17.11  -30.00   +5.95   +5.95    +23.05  POLARITY_INVERTED, DELAY_MISALIGNED, PHASE_NULL_RISK
R+Sub1             80.0   -17.11  -30.00   +5.95   +5.95    +23.05  POLARITY_INVERTED, DELAY_MISALIGNED, PHASE_NULL_RISK
overall                    +1.29  -30.00   +5.97   +5.95     +4.68

Do:
- L: delay by 0.582 ms.
- R: delay by 0.582 ms.
- Sub1: invert the polarity.

Read-only: nothing was played or applied. Recovery comes from delay and polarity only, never from a boost.
```

The mains are delayed to the sub, which arrives last, and the sub is inverted. The remaining 15 degrees cost less than 0.1 dB.

To use your own system, write a setup and give it with `--input FILE`, or `--input -` for stdin:

```sh
python3 -m garage_audio.polarity_phase_alignment_engine --input - <<'JSON'
{"label": "Garage 2.1", "sample_rate_hz": 48000, "temperature_c": 12, "limiter_dbfs": -3.0, "channels": [
  {"name": "L", "peak_sign": 1, "arrival_ms": 8.4, "crossover_hz": 90},
  {"name": "R", "peak_sign": 1, "arrival_ms": 9.1, "crossover_hz": 90},
  {"name": "Sub1", "peak_sign": -1, "arrival_ms": 12.6, "crossover_hz": 90, "gain_db": -2.0}]}
JSON
```

```text
Garage 2.1
Reference: Sub1 (speed of sound 338.57 m/s at 12 C)
Flags: POLARITY_INVERTED, DELAY_MISALIGNED

channel      peak  arrival ms  delay ms  invert  flags
L              +1       8.400     4.200      no  DELAY_MISALIGNED
R              +1       9.100     3.500      no  DELAY_MISALIGNED
Sub1           -1      12.600     0.000     yes  POLARITY_INVERTED

Summation over 0.5 to 2 Fc, dB relative to one source (+6.02 is ideal):
pair              Fc Hz   before   worst   after   worst  recovery  flags before
L+R                90.0    +5.79   +5.32   +6.02   +6.02     +0.23  DELAY_MISALIGNED
L+Sub1             90.0    +4.56   +0.98   +6.02   +6.02     +1.46  DELAY_MISALIGNED
R+Sub1             90.0    +4.25   -0.45   +6.02   +6.02     +1.77  DELAY_MISALIGNED
overall                    +4.92   -0.45   +6.02   +6.02     +1.10

Do:
- L: delay by 4.200 ms.
- R: delay by 3.500 ms.
- Sub1: the impulse peak is negative. Check + and - at the amplifier and the speaker first. Correct the wiring or invert in the DSP, never both.
- Sub1: invert the polarity.

Read-only: nothing was played or applied. Recovery comes from delay and polarity only, never from a boost.
```

## Read the summation

Levels are relative to **one** source of the pair, averaged as power from half to twice the crossover frequency.

| Level | Meaning |
|---|---|
| +6.02 dB | Both sources in phase: the best there is |
| 0 dB | The second source adds nothing (120 degrees apart) |
| Below -6 dB | A null: `PHASE_NULL_RISK` |
| -30 dB | The floor of the model. Real rooms and drivers do not cancel further |

`recovery` is the average after the correction minus the average before. It is a prediction for equal levels at the microphone, without
reflections, and so an upper limit rather than a promise. The `overall` line is the mean over all pairs, not the level of everything playing
together. Recovery can be negative: a late arrival may have been hiding a phase offset. The report then says not to apply the correction.

## Flags

| Flag | Set when |
|---|---|
| `POLARITY_INVERTED` | The main peak is negative, or a pair is at least 135 degrees apart at the crossover |
| `DELAY_MISALIGNED` | Arrivals differ by more than 0.1 ms, or by 20 degrees or more at the crossover |
| `PHASE_NULL_RISK` | The summation falls below -6 dB anywhere from half to twice the crossover frequency |

For a pair, `POLARITY_INVERTED` describes the phase, not the cable. If only the arrival time explains it, the report says
`(arrival time only)` and the JSON has `"opposition_cause": "arrival_time"`: a delay solves it, so do not swap any wires.

## The model

- Speed of sound: `c = 331.3 + 0.606 * T` m/s, with T in Celsius. It is 331.3 at 0, 343.42 at 20 and 352.51 at 35 C.
- Time of flight: `arrival_ms = distance_m / c * 1000`.
- Phase of a channel: `offset + (180 if inverted) - 360 * f * arrival_s` degrees.
- Summation of a pair: `20 * log10(|1 + exp(j * phase difference)|)` dB, at 49 log-spaced points from `0.5 * Fc` to `2 * Fc`.
  `Fc` is the geometric mean of the crossovers of both channels.
- Delay: `latest arrival - own arrival`. The latest channel is the reference and gets 0 ms, so no delay is ever negative.
- Polarity: every combination is compared after the delays, and the one with the best average summation wins, then the best worst case.
  A tie takes the fewest flips, so a system in which everything is inverted is flagged but not flipped.

`crossover_phase_offset_deg` is what the crossover and the driver add at the crossover, without wiring and without the time of flight. Leave it
at 0 for both sides of a fourth-order Linkwitz-Riley crossover. Use 180 on one side of a second-order one. The engine takes it as constant over
the band, and it takes equal levels, which is the worst case for a null. Gain trims therefore do not change the summation.

A distance only covers the way through the air. DSP latency, such as in a powered sub or a wireless link, is missing from it, so prefer a
measured `arrival_ms`.

## Input fields

An unknown field is refused, so a typing error cannot pass silently.

| Setup field | Default | Allowed |
|---|---|---|
| `sample_rate_hz` | required | Whole number, 8000 to 768000 |
| `channels` | required | 2 to 8 channels |
| `temperature_c` | 20 | -40 to 60 |
| `limiter_dbfs` | -1.0 | -12.0 to -0.1 |
| `master_gain_db` | 0 | -60 to 0 |
| `reference_channel` | Latest arrival | A channel name. Refused if another channel arrives later |
| `label` | `setup` | 1 to 120 printable characters |

| Channel field | Default | Allowed |
|---|---|---|
| `name` | required | 1 to 32 letters, digits, `_` or `-`, with a letter first; unique, whatever the case |
| `peak_sign` | required | 1 or -1 |
| `arrival_ms` or `distance_m` | required, one of them | 0 to 1000 ms, or above 0 to 100 m |
| `crossover_hz` | required | Above 0 and below half the sample rate |
| `crossover_phase_offset_deg` | 0 | -360 to 360 |
| `gain_db` | 0 | -60 to 0 |
| `requested_delay_ms` | The solved delay | 0 to 20. It replaces the solved delay, and the result is judged with it |
| `role` | `sub` if the name starts with `sub` or `lfe` | `main` or `sub` |
| `source` | From the name | `left`, `right` or `mono` (both inputs at -6.02 dB). Subs are `mono` |

## CamillaDSP configuration

```sh
python3 -m garage_audio.polarity_phase_alignment_engine --preset ported_sub_180_phase_null --emit-yaml
```

The filters and the pipeline of the sub:

```yaml
filters:
  Sub1_level:
    type: "Gain"
    parameters:
      gain: 0.0
      scale: "dB"
      inverted: true
  Sub1_delay:
    type: "Delay"
    parameters:
      delay: 0.0
      unit: "ms"
      subsample: true
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: "Filter"
    channels: [2]
    names: ["Sub1_level", "Sub1_delay", "output_limiter"]
```

Every output gets a `Gain` with `inverted` stated as true or false, a `Delay` in ms and the `Limiter` last. The
[DSP linter](dsp-linter.md) has to pass the configuration without a warning, or it is not written.

**The configuration has no crossover, no subsonic high-pass and no tweeter high-pass.** Keep the ones that you measured with. If they are in
CamillaDSP, merge these filters into that configuration, before its limiter. Do not replace it: a ported sub without its subsonic
high-pass can be damaged, and so can a tweeter without its high-pass. Lint the merged file, with the ported sub and tweeter outputs stated.
Replace both device names as well.

Then start quietly, measure again and compare. See the [crossover designer](crossover-designer-engine.md) for the crossover itself and the
[multi-sub optimizer](multisub-optimizer-engine.md) for more than one seat.

## Presets

| Preset | Shows |
|---|---|
| `inverted_right_main_wiring` | The right main is inverted and gets flipped; the left one is delayed by 0.58 ms |
| `ported_sub_180_phase_null` | A null between the sub and both mains; the sub gets flipped |
| `dual_sub_asymmetric_garage_alignment` | Subs at 1.5 m and 5 m; delays align everything, without a flip |
| `aligned_2_1_baseline` | Nothing to do: no flags and +6.02 dB |
| `unsafe_negative_delay` | Refused: asks for -2 ms |
| `unsafe_excessive_delay_25ms` | Refused: needs 25 ms |

`--list-presets` lists them.

## Safety bounds and exit codes

| Refused | Code in the JSON error |
|---|---|
| A delay below 0 ms, requested or because of `reference_channel` | `negative_delay` |
| A delay above 20 ms, requested or solved | `excessive_delay` |
| A channel or master gain above 0 dB | `unsafe_gain` |
| A limiter outside -12.0 to -0.1 dBFS | `unsafe_limiter` |
| A sample rate, crossover, distance, temperature or peak sign that is not allowed | `invalid_sample_rate`, `invalid_crossover`, `invalid_distance`, `invalid_temperature`, `invalid_peak_sign` |
| NaN, infinities, and texts or booleans in place of numbers | `invalid_value`, or `invalid_input` for NaN in a JSON file |

Nothing is clamped to a bound. If a delay of more than 20 ms is needed, move a speaker or remove the latency from the late one.

| Exit code | Meaning |
|---|---|
| 0 | The report or configuration was made, also if it has flags |
| 2 | Refused, or wrong usage |

With `--json` a refusal is an object on stdout. Without it, it is one line on stderr. Wrong usage is always on stderr.

```sh
python3 -m garage_audio.polarity_phase_alignment_engine --preset unsafe_excessive_delay_25ms --json
```

```json
{
  "error": {
    "code": "excessive_delay",
    "message": "Sub1.delay_ms (reference L): 25 ms is excessive; a delay is 0 to 20 ms"
  }
}
```
