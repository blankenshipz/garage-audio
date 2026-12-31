# Dual subwoofer phase alignment

Two subwoofers can give up to 6 dB more bass than one, or almost none at some frequencies. It depends on when and with which phase their sound
reaches you. This engine takes the distance, enclosure and sensitivity of two subs and finds the delay, polarity and level trim that make them
add up. It can write a matching CamillaDSP configuration. The code is in `garage_audio/dual_sub_phase_solver_engine.py` (standard library and
repository modules only).

It is read-only: it opens no audio device, does not use the network, plays nothing, writes no file and applies nothing.

**It is a calculation, not a measurement.** It models the direct sound at one position, without room modes or reflections. In a garage these
are strong below 100 Hz, so treat the result as a starting point and measure both subs together.

## Placement in a garage

| Garage | Common placement | What to expect |
|---|---|---|
| 2-car, about 6 m deep | Both subs side by side at the front wall | Equal paths, no delay needed |
| 2-car | Opposite corners | Often 2 to 4 m path difference, 6 to 12 ms |
| 3-car, about 9 m wide | One sub per side, you in one bay | Often 3 to 6 m path difference, 9 to 17 ms |

- Measure from the centre of each driver (for a ported sub between driver and port) to where your head is.
- Path differences above 6.86 m need more than 20 ms at 343 m/s and are refused. Move a sub instead.
- The alignment holds for one listening position. Elsewhere the path difference is another one.
- Corners excite the room modes most. `--room-length-m` lists the modes along one length for orientation; they do not enter the calculation.

To level the response over several seats, use the [multi-sub optimizer](multisub-optimizer.md). To send less bass to the neighbors, see
[subwoofer arrays](subwoofer-array-cardioid-engine.md).

## Why unaligned subs cancel

A path difference `d` delays one sub by `d / c`. Where this is half a period, at `f = c / (2 d)`, two equal subs cancel. For 2.5 m this is
68.6 Hz, in the middle of the bass range. The remedy is to delay the **closer** sub until both arrive together.

```sh
python3 -m garage_audio.dual_sub_phase_solver_engine --preset matched_dual_sealed_asymmetric_2_5m_vs_5_0m; echo "exit $?"
```

```text
Dual-sub alignment: PASS
  sub1  2.5 m, sealed (f3 30 Hz), high-pass 18 Hz, trim 0 dB, delay 7.25 ms, normal
  sub2  5 m, sealed (f3 30 Hz), high-pass 18 Hz, trim 0 dB, delay 0.00 ms, normal
  Path difference    7.289 ms, closer: sub1
  Passband           30 to 80 Hz
                       before     after
  Mean summation       -12.41      0.00 dB
  Worst dip            -52.80      0.00 dB
  Ripple                50.57      0.00 dB
  Over one sub          -6.39      6.02 dB
  Phase coherence        0.00    100.00 %
  Improvement        12.41 dB
  Hz       before dB  after dB  before deg  after deg
  25           -1.51      0.00       -65.6       -0.3
  31.5         -2.49      0.00       -82.7       -0.4
  40           -4.31      0.00      -105.0       -0.6
  50           -7.68      0.00      -131.2       -0.7
  63          -17.86      0.00      -165.3       -0.9
  80          -11.76      0.00       150.1       -1.1
  100          -3.63      0.00        97.6       -1.4
  125          -0.34      0.00        32.0       -1.7
  160          -1.24      0.00       -59.8       -2.2
  [DUAL_SUB_ALIGNMENT_OPTIMAL] Mean summation is within 0.5 dB of fully coherent and no dip is deeper than 3 dB.
  [CLOSER_SUB_DELAY_APPLIED] sub1 is delayed by 7.25 ms.
  [UNALIGNED_PASSBAND_CANCELLATION_SEVERE] Without alignment the subs cancel by 52.8 dB at 68.5 Hz.
Assumptions:
  - Direct sound at one listening position; room modes, walls and reflections are not modeled.
  - Enclosures are ideal Butterworth alignments. Measure both subs together before you trust a number.
  - The time alignment of the subs against the mains is not calculated.
Read-only: nothing was applied and no sound was played.
exit 0
```

Mean summation and dips are relative to perfectly coherent subs: 0 dB is the best possible, -6 dB is half of it. `Over one sub` is the same
number plus 6.02 dB. The delay is 7.25 and not 7.289 ms because the solver works in steps of 0.25 ms.

## Why mixing sealed and ported is a risk

Below its corner a sealed sub turns the phase by up to 180 degrees (2nd order), a ported one by up to 360 degrees (4th order). With the same
corner they are 90 degrees apart at the port tuning Fb and approach 180 degrees below it. A delay turns the phase in proportion to the
frequency, so it cannot follow this difference everywhere.

```sh
python3 -m garage_audio.dual_sub_phase_solver_engine --preset mixed_sealed_12_and_ported_15_phase_risk; echo "exit $?"
```

```text
Dual-sub alignment: PASS
  sub1  3 m, sealed (f3 35 Hz), high-pass 18 Hz, trim 0 dB, delay 9.25 ms, normal
  sub2  4.2 m, ported (Fb 32 Hz), high-pass 24 Hz, trim -5 dB, delay 0.00 ms, inverted
  Path difference    3.499 ms, closer: sub1
  Passband           30 to 80 Hz
                       before     after
  Mean summation        -0.66     -0.05 dB
  Worst dip             -3.29     -0.15 dB
  Ripple                 3.29      0.15 dB
  Over one sub           5.37      5.97 dB
  Phase coherence       62.38    100.00 %
  Improvement        0.61 dB
  Hz       before dB  after dB  before deg  after deg
  25           -6.82     -0.42       133.3       36.5
  31.5         -2.47     -0.02        82.4        7.3
  40           -0.35     -0.07        32.3      -14.5
  50            0.00     -0.09        -3.0      -16.5
  63           -0.38      0.00       -33.7       -3.9
  80           -1.49     -0.15       -65.2       21.2
  100          -3.62     -1.06       -97.6       55.4
  125          -8.29     -3.98      -134.7      101.5
  160         -29.71    -20.41       176.3      169.1
  [DUAL_SUB_ALIGNMENT_OPTIMAL] Mean summation is within 0.5 dB of fully coherent and no dip is deeper than 3 dB.
  [CLOSER_SUB_DELAY_APPLIED] sub1 is delayed by 9.25 ms.
  [SUB2_POLARITY_INVERT_BENEFICIAL] Inverting sub2 scores better than leaving it normal.
  [MIXED_SEALED_PORTED_PHASE_RISK] Sealed and ported differ by 83 degrees at the 32 Hz port tuning; one delay cannot correct this at every frequency.
  [PORTED_SUBSONIC_GUARD_ACTIVE] Every ported sub has a subsonic high-pass at max(18 Hz, 0.75 * Fb) or above.
Assumptions:
  - Direct sound at one listening position; room modes, walls and reflections are not modeled.
  - Enclosures are ideal Butterworth alignments. Measure both subs together before you trust a number.
  - The time alignment of the subs against the mains is not calculated.
Read-only: nothing was applied and no sound was played.
exit 0
```

Here a delay of 9.25 ms with sub 2 inverted fits the passband, although the paths differ by only 3.5 ms. Above the passband, at 125 and
160 Hz, the same setting cancels. The crossover low-pass hides most of this, but a result like this depends on the real phase of both subs:
verify it with a measurement. Two subs of the same type avoid the problem. See also the [group delay advisor](group-delay-advisor.md).

## How the solver works

1. The louder sub is cut to the level of the quieter one. The quieter one is never boosted, so at least one trim is 0 dB.
2. The baseline is 0 ms and normal polarity on both subs, after this trim.
3. Every delay from 0 to 20 ms in 0.25 ms steps is tried on the closer sub, with sub 2 normal and inverted. With equal distances sub 1 counts
   as the closer one.
4. The passband goes from 30 Hz, or the highest subsonic high-pass if that is higher, to the crossover. It is evaluated every 0.5 Hz.
5. The highest `mean summation gain - 0.5 * ripple` wins, where ripple is peak to dip in dB. A candidate with a lower mean than the baseline is
   not eligible. Equal scores go to normal polarity and then to the shorter delay.

Phase coherence is the share of the passband in which the subs are within 45 degrees of each other. With `--requested-delay-ms` the closer sub
gets exactly this delay, only the polarity is solved, and the improvement can be negative.

| Flag | Meaning |
|---|---|
| `DUAL_SUB_ALIGNMENT_OPTIMAL` | Mean at least -0.5 dB and no dip below -3 dB after alignment |
| `CLOSER_SUB_DELAY_APPLIED` | The closer sub gets a delay above 0 ms |
| `SUB2_POLARITY_INVERT_BENEFICIAL` | Sub 2 is inverted |
| `MIXED_SEALED_PORTED_PHASE_RISK` | One sub is sealed and the other ported |
| `PORTED_SUBSONIC_GUARD_ACTIVE` | At least one sub is ported and has its mandatory subsonic high-pass |
| `UNALIGNED_PASSBAND_CANCELLATION_SEVERE` | The baseline dips to -4 dB or lower and the alignment improves it |

## Your own subs

```sh
python3 -m garage_audio.dual_sub_phase_solver_engine --sub1-distance-m 2 --sub2-distance-m 4 --sub1-sens-db 91 --sub2-sens-db 88 --crossover-hz 90 | head -n 13; echo "exit ${PIPESTATUS[0]}"
```

```text
Dual-sub alignment: PASS
  sub1  2 m, sealed (f3 30 Hz), high-pass 18 Hz, trim -3 dB, delay 5.75 ms, normal
  sub2  4 m, sealed (f3 30 Hz), high-pass 18 Hz, trim 0 dB, delay 0.00 ms, normal
  Path difference    5.831 ms, closer: sub1
  Passband           30 to 90 Hz
                       before     after
  Mean summation       -10.52      0.00 dB
  Worst dip            -46.78      0.00 dB
  Ripple                45.40      0.00 dB
  Over one sub          -4.50      6.02 dB
  Phase coherence        0.00    100.00 %
  Improvement        10.52 dB
  Hz       before dB  after dB  before deg  after deg
exit 0
```

`--sub1-fb-hz` and `--sub2-fb-hz` are the port tuning of a ported sub, which is required, or the f3 of a sealed one (default 30 Hz).
Sensitivity defaults to 90 dB, the crossover to 80 Hz and the limiter to -1 dBFS. Options replace the values of a `--preset`. `--json` prints
the whole report as JSON; `--help` lists every option.

## CamillaDSP configuration

`--emit-yaml` prints the configuration to standard output. Outputs are 0 left, 1 right, 2 sub1 and 3 sub2.

```sh
python3 -m garage_audio.dual_sub_phase_solver_engine --preset mixed_sealed_12_and_ported_15_phase_risk --emit-yaml | grep -A 4 -E "sub1_delay:|sub2_gain:"; echo "exit ${PIPESTATUS[0]}"
```

```text
  sub1_delay:
    type: Delay
    parameters:
      delay: 9.25
      unit: ms
--
  sub2_gain:
    type: Gain
    parameters:
      gain: -5.0
      inverted: true
exit 0
```

Each sub gets its subsonic high-pass, the crossover low-pass, its trim and polarity and a limiter; the closer one also gets the delay. The DSP
linter checks the configuration, and nothing is printed unless it finds no violation and no warning. Replace the placeholder device names,
lint it again and start with the amplifiers turned down.

## Presets

```sh
python3 -m garage_audio.dual_sub_phase_solver_engine --list-presets; echo "exit $?"
```

```text
matched_dual_sealed_asymmetric_2_5m_vs_5_0m  Two equal sealed subs, one at 2.5 m and one at 5.0 m
diagonal_dual_ported_30hz_garage_corners     Two ported subs tuned to 30 Hz in opposite garage corners
mixed_sealed_12_and_ported_15_phase_risk     Sealed 12 inch with a louder ported 15 inch: their phase differs near the port tuning
co_located_front_wall_subs_zero_delay        Two equal sealed subs side by side at the front wall
unsafe_delay_exceeds_20ms_cap                REFUSED: 8 m path difference needs more than 20 ms
unsafe_ported_hpf_below_floor                REFUSED: 18 Hz subsonic high-pass on a sub tuned to 30 Hz
exit 0
```

## Safety limits

Nothing is clamped. A value outside its limit is refused with exit 2 and one line on standard error, and no configuration is printed.

| Input | Allowed |
|---|---|
| Delay, solved or requested | 0 to 20 ms, never negative |
| Path difference | At most 20 ms |
| Level trim | Cut only; `--allow-positive-sub-boost` is always refused |
| Subsonic high-pass, ported | At least `max(18, 0.75 * Fb)` Hz |
| Subsonic high-pass, sealed | At least 18 Hz |
| Port tuning or f3 | 5 to 200 Hz |
| Crossover | 40 to 200 Hz, and at least 5 Hz above the lower end of the passband |
| Limiter | -12 to -0.1 dBFS |
| Distances and room length | Above 0 and at most 100 m |
| Speed of sound | 300 to 400 m/s |
| Sensitivity | 60 to 130 dB |

```sh
python3 -m garage_audio.dual_sub_phase_solver_engine --preset unsafe_delay_exceeds_20ms_cap; echo "exit $?"
```

```text
error: path difference: 23.324 ms is above the 20 ms delay limit; move the subs to more equal distances
exit 2
```

```sh
python3 -m garage_audio.dual_sub_phase_solver_engine --preset unsafe_ported_hpf_below_floor; echo "exit $?"
```

```text
error: sub1_hpf_hz: 18 Hz is below 22.5 Hz, max(18, 0.75 * 30 Hz port tuning)
exit 2
```

Exit 0 means solved, 2 refused or invalid, including wrong arguments and unknown presets. Flags do not change the exit status.
More on the limits of this repository: [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).
