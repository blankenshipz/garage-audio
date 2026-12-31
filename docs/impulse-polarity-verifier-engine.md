# Impulse polarity verifier engine

One speaker with its + and - wires swapped still plays, and sounds almost right. This engine finds that fault from impulse
responses, along with speakers that arrive at different times and a subwoofer that works against the mains. It then offers a
CamillaDSP configuration that inverts and delays, and **never adds gain**. The code is in
`garage_audio/impulse_polarity_verifier_engine.py` (standard library only).

It is read-only: it plays nothing, applies nothing, writes no file and opens no audio device.

## Why one flipped wire matters

With one speaker flipped, its cone moves in while the other moves out.

- **The phantom image goes.** A voice that is the same in both channels should appear between the speakers. With one of them
  inverted it becomes wide, vague and hard to place.
- **The bass goes.** At low frequencies the two waves are long compared with the distance between the speakers, so they arrive
  nearly opposite and cancel. EQ does not help: a boost raises both, and they still cancel.

If both speakers are flipped, the image and the bass remain, but the absolute polarity is wrong, and a subwoofer that is wired
correctly now opposes them.

## Measure at a safe level

1. Turn the amplifier down. Identify each speaker with a signal at **-20 dBFS or lower**.
2. Measure one speaker at a time at **-12 dBFS or lower**, starting at -18 dBFS.
3. For **polarity**, put the microphone close to each speaker, at the same place in front of it.
4. For **timing**, leave the microphone at the listening position and use the same time reference for every speaker. Without a
   common reference, the difference between the arrivals means nothing.
5. Export the responses with the same sample rate and the same length, from 32 to 4096 samples.

The engine checks the levels you state. It cannot hear how loud the measurement really was.

## How it decides

| Value | Meaning |
|---|---|
| `idx_left`, `idx_right`, `idx_sub` | The sample with the largest magnitude, the first on a tie. Its sign is the polarity. |
| `delta_ms` | `(idx_right - idx_left) / sample_rate_hz * 1000`: how much later the right speaker arrives |
| `lr_correlation` | Correlation of both responses after their peaks are aligned: +1 is in phase, -1 is inverted |
| `mono_sum_vs_diff_db` | `20 * log10(rms(L + R) / rms(L - R))`: clearly positive if the bass adds, negative if it cancels |
| `sub_mains_correlation` | The sub against L + R, aligned, with the mains already corrected |

A negative peak alone is not enough to call a speaker inverted; the correlation has to agree. If it does not, nothing is inverted
and a warning asks for a better measurement. The ideal presets reach about +/-162 dB in the sum/difference ratio because their
speakers are identical. Real speakers give far smaller numbers.

| Flag | Condition |
|---|---|
| `POLARITY_AND_TIMING_OPTIMAL` | Correlation of 0.7 or more, both peaks positive, at most 0.25 ms apart, sub not opposed |
| `SINGLE_CHANNEL_INVERTED_POLARITY` | Correlation below -0.5 and peaks of opposite sign |
| `ABSOLUTE_POLARITY_INVERTED` | Correlation above 0.5 and both peaks negative |
| `SUB_OPPOSED_TO_MAINS_POLARITY` | Sub correlation below -0.3 and a peak opposite to the corrected mains |
| `ASYMMETRIC_ARRIVAL_DELAY_APPLIED` | Left and right more than 0.25 ms apart |
| `MEASUREMENT_AND_IDENTIFY_CEILINGS_VERIFIED` | Both stated levels are within their ceilings |
| `NON_NEGATIVE_DELAY_VERIFIED` | Every delay is from 0 to 20 ms |

`POLARITY_AND_TIMING_OPTIMAL` judges the timing of left and right only. A sub with the right polarity can still get a delay, which
is in `delays_ms` and in the recommendations.

## Quick start

Run every command from the root of the checkout. Without `--preset`, all safe presets are evaluated.

<!-- exit 0 -->
```sh
python3 -m garage_audio.impulse_polarity_verifier_engine --preset right_speaker_swapped_wires_inverted
```

```text
right_speaker_swapped_wires_inverted
  peak sample (sign):    left 48 (+), right 48 (-)
  right minus left:      0.000 ms
  L/R correlation:       -1.000
  mono sum vs diff:      -161.9 dB
  delay:                 left 0.000 ms, right 0.000 ms
  inverted:              right
  flags:                 SINGLE_CHANNEL_INVERTED_POLARITY
  verified:              MEASUREMENT_AND_IDENTIFY_CEILINGS_VERIFIED, NON_NEGATIVE_DELAY_VERIFIED
  do:                    Invert the right channel (inverted: true, gain: 0.0 dB), or swap its wires. Do one, not both.
  check:                 Check the + and - speaker wire terminals of the right speaker, at the amplifier and at the speaker, with the amplifier off.
```

**Correct it once.** Swap the wires with the amplifier off, or use the inverted channel in CamillaDSP. With both, the speaker is
wrong again. Swapping the wires is better, because it also holds when the DSP is bypassed.

## Speakers at different distances

On a workbench one speaker is often closer. You cannot make the far one play earlier, so the **near one is delayed**. Sound travels
about 34 cm in 1 ms. Here the right speaker is about 1 m further away:

<!-- exit 0 -->
```sh
python3 -m garage_audio.impulse_polarity_verifier_engine --preset asymmetric_workbench_offset_3ms
```

```text
asymmetric_workbench_offset_3ms
  peak sample (sign):    left 48 (+), right 192 (+)
  right minus left:      3.000 ms
  L/R correlation:       +1.000
  mono sum vs diff:      +161.9 dB
  delay:                 left 3.000 ms, right 0.000 ms
  inverted:              none
  flags:                 ASYMMETRIC_ARRIVAL_DELAY_APPLIED
  verified:              MEASUREMENT_AND_IDENTIFY_CEILINGS_VERIFIED, NON_NEGATIVE_DELAY_VERIFIED
  do:                    Delay left by 3 ms, so that every speaker arrives with the latest one.
```

More than 20 ms is almost 7 m. In a garage that is a wrong measurement rather than a distance, so it is refused.

## Subwoofer in a 2.1 system

All three channels are aligned to the latest one, which is often the sub because of its filters and its own processing:

<!-- exit 0 -->
```sh
python3 -m garage_audio.impulse_polarity_verifier_engine --preset two_one_ported_sub_opposed_polarity
```

```text
two_one_ported_sub_opposed_polarity
  peak sample (sign):    left 48 (+), right 48 (+), sub 144 (-)
  right minus left:      0.000 ms
  L/R correlation:       +1.000
  mono sum vs diff:      +161.9 dB
  sub/mains correlation: -0.847
  delay:                 left 2.000 ms, right 2.000 ms, sub 0.000 ms
  inverted:              sub
  flags:                 SUB_OPPOSED_TO_MAINS_POLARITY
  verified:              MEASUREMENT_AND_IDENTIFY_CEILINGS_VERIFIED, NON_NEGATIVE_DELAY_VERIFIED
  do:                    Invert the sub channel (inverted: true, gain: 0.0 dB), or correct its wiring or phase switch. Do one, not both.
  do:                    Delay left by 2 ms, right by 2 ms, so that every speaker arrives with the latest one.
  check:                 Check the + and - terminals of the subwoofer and its 0/180 degree phase switch.
```

- The sub is compared with the mains *after* their own correction. With one main flipped, L + R as measured would cancel and say
  nothing about the sub.
- Many subs have a 0/180 degree phase switch. Try it before you open the wiring.
- A sub responds slowly, and its crossover shifts its phase and its peak. Treat the result as a hint, and confirm it with both
  settings of the switch: the right one is louder at the crossover frequency.
- The configuration contains **no crossover**. The sub must keep the low-pass it has now, in its amplifier or in your existing
  configuration.
- `--enclosure` and `--fb` describe the sub if there is one, else the mains.

## Your own measurements

The command line works with the presets. For measured responses, use the module with two lists of samples:

```python
from garage_audio import impulse_polarity_verifier_engine as engine

values = {'left_ir': left_ir, 'right_ir': right_ir, 'sample_rate_hz': 48000, 'measurement_level_dbfs': -18.0}
report = engine.analyze_impulse_polarity(**values)
print(report['flags'], report['delays_ms'], report['inverted'])
print(engine.emit_camilladsp_yaml(**values))
```

An unusable value raises `ImpulsePolarityError`; one that breaks a safety limit raises its subclass `ImpulsePolaritySafetyError`.

## Presets

<!-- exit 0 -->
```sh
python3 -m garage_audio.impulse_polarity_verifier_engine --list-presets
```

```text
matched_stereo_in_phase_optimal       Both speakers wired correctly and at the same distance
right_speaker_swapped_wires_inverted  The + and - wires of the right speaker are swapped
asymmetric_workbench_offset_3ms       The right speaker is about 1 m further away and arrives 3 ms later
two_one_ported_sub_opposed_polarity   2.1 with a ported sub that is wired against the mains and arrives 2 ms later
unsafe_measurement_above_neg12_dbfs   Refused: a measurement at -6 dBFS
unsafe_identify_above_neg20_dbfs      Refused: an identify tone at -12 dBFS
unsafe_negative_delay_override        Refused: a request to allow negative delays
```

| Preset | Result |
|---|---|
| `matched_stereo_in_phase_optimal` | `POLARITY_AND_TIMING_OPTIMAL`, correlation +1.0 |
| `right_speaker_swapped_wires_inverted` | `SINGLE_CHANNEL_INVERTED_POLARITY`, right inverted |
| `asymmetric_workbench_offset_3ms` | `ASYMMETRIC_ARRIVAL_DELAY_APPLIED`, left delayed by 3.0 ms |
| `two_one_ported_sub_opposed_polarity` | `SUB_OPPOSED_TO_MAINS_POLARITY`, sub inverted, mains delayed by 2.0 ms |
| `unsafe_measurement_above_neg12_dbfs` | Refused, exit 2 |
| `unsafe_identify_above_neg20_dbfs` | Refused, exit 2 |
| `unsafe_negative_delay_override` | Refused, exit 2 |

## CamillaDSP configuration

```sh
python3 -m garage_audio.impulse_polarity_verifier_engine --preset two_one_ported_sub_opposed_polarity --emit-yaml
```

Every channel gets a subsonic high-pass, its delay, its polarity with a gain of 0.0 dB, and the limiter last. Outputs 0 and 1 are
left and right, and output 2 is the sub. The [DSP linter](dsp-linter.md) must pass it without a violation or a warning, or it is
not printed. Both devices are placeholders. Replace them, run `camilladsp --check`, and start at a low volume.

## Safety bounds

| Value | Allowed |
|---|---|
| Gain | 0 dB or lower; the engine only uses 0.0 dB for the speakers |
| Delay | 0 to 20 ms, never negative |
| Limiter | -12.0 to -0.1 dBFS, last on every channel |
| Measurement level | -12 dBFS or lower |
| Identify level | -20 dBFS or lower |
| Subsonic high-pass, ported | At least `max(18.0, 0.75 * Fb)` Hz |
| Subsonic high-pass, otherwise | At least 18 Hz; 20 Hz by default |
| Sample rate | 44100, 48000 or 96000 Hz |

A value outside these bounds is refused with exit status 2, and no result or configuration is printed. The options
`--allow-negative-delay` and `--allow-positive-gain-compensation` exist only to be refused:

<!-- exit 2 -->
```sh
python3 -m garage_audio.impulse_polarity_verifier_engine --preset unsafe_measurement_above_neg12_dbfs
```

```text
safety refusal: measurement_level_dbfs: -6 dBFS is refused; it must be from -120 to -12 dBFS
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.impulse_polarity_verifier_engine --preset asymmetric_workbench_offset_3ms --allow-negative-delay
```

```text
safety refusal: allow_negative_delay: is refused; a delay below 0 ms cannot be played, and hides which speaker is early; delay the earlier speaker instead
```

For the rules behind these limits, see the [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).
