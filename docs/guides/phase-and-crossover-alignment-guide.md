# Phase and crossover alignment guide

The subwoofer plays, the speakers play, and together they have less bass than either should. You turn the sub up, and the hole at 80 Hz stays.
Nothing is broken. Around the crossover two drivers play the same note, and if one pushes while the other pulls, they cancel. This guide shows
how to find out whether polarity, distance or the filters are to blame, and which of them to change. It covers a 2.1 system and active bi-amp.

> **The one rule: align it, never boost it.** A cancellation is not a lack of power. Correct the polarity, delay the driver that arrives first,
> or change the crossover. A boost costs headroom, and the null remains.

> **Status:** the presets are **illustrative, made-up examples**, and everything else is **calculated** from stated values. **Nothing on this
> page was measured or played on speakers.** The script plays nothing and changes no setting. Only a microphone at your seat has the last word.

| You want to | Go to |
|---|---|
| Change a cable without an accident | [Safety first](#safety-first) |
| Get a first answer | [Quick start](#quick-start) |
| Know why it costs 6 dB and more | [Where the 6 dB go](#where-the-6-db-go) |
| Choose polarity and slope | [Slopes and polarity](#slopes-and-polarity) |
| Set a delay for a sub | [Delay: who arrives first](#delay-who-arrives-first) |
| Work with two different slopes | [Mixed slopes](#mixed-slopes) |
| Align a woofer and a tweeter | [Active bi-amp](#active-bi-amp) |
| Understand slow, late bass | [Group delay is something else](#group-delay-is-something-else) |
| Enter your own system | [Use your own values](#use-your-own-values) |
| Know how far to trust the result | [Advisor and verifier limits](#advisor--verifier-limits) |

| File | What it is |
|---|---|
| [`verify_phase_alignment.py`](../../examples/phase-alignment/verify_phase_alignment.py) | The verifier. Standard library only, no network, opens no audio device, writes nothing |
| [`test_phase_alignment.py`](../../examples/phase-alignment/test_phase_alignment.py) | Its tests |

Every phase, sum, null, group delay and verdict comes from [`garage_audio/phase_advisor.py`](../../garage_audio/phase_advisor.py). The verifier
adds the presets, the options and the words `PASS`, `WARN` and `FAIL`. All formulas and fields are in the
[phase advisor reference](../phase-advisor.md).

## The short version

1. **Get the polarity right first.** Second-order slopes (LR2, BW2) need one driver inverted. Fourth-order slopes (LR4, BW4) need none.
2. **Then the time.** Delay the driver that arrives **first**. A delay is never negative.
3. **Use the same slope on both sides.** LR4 is the easy choice: no inversion, and flat when aligned.
4. **A bi-amped tweeter never plays without a high-pass of at least 800 Hz**, whatever that does to the phase.
5. **Do not repair group delay by removing the subsonic filter** of a ported sub.
6. **Measure at the seat, change one thing, measure again.**

## Safety first

- **Turn the amplifiers off before you swap plus and minus** or touch any speaker cable. Follow the
  [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) before they go on again.
- **Never lower or bypass the high-pass of a tweeter** to try out a phase idea. Not even for one test tone.
- **Never bypass the subsonic high-pass of a ported sub:**
  [why the cone needs it](subwoofer-enclosure-and-subsonic-protection.md#why-a-ported-sub-unloads).
- **Start again at a low volume.** When a cancellation goes away, the same knob position gives more bass than before.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. There is nothing to install.

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --list-presets
```

```text
aligned-lr4-80              PASS  2.1 system with an LR4 crossover at 80 Hz, equal arrival times and normal polarity (default)
biamp-lr2-tweeter-inverted  PASS  active bi-amp with an LR2 crossover at 2 kHz and the tweeter inverted, as LR2 needs it
near-sub-late-mains         WARN  sub next to the workbench, mains about 1 m farther away, so they arrive 2.9 ms later
mixed-slope-lr4-bw2         WARN  LR4 low-pass on the sub, but only a BW2 high-pass on the mains: 90 degrees apart at 80 Hz
steep-ported-cascade        WARN  ported sub with a steep subsonic filter and an LR4 low-pass: long group delay at the port tuning
wall-bounce-null            WARN  measured 98 Hz dip from a strong wall reflection: a cancellation that EQ cannot repair
inverted-sub-null           FAIL  BROKEN example: LR4 crossover at 80 Hz with the sub polarity inverted, a null at the crossover
late-corner-sub             FAIL  BROKEN example: sub in a corner about 2.5 m behind the mains, about 7.3 ms late and not aligned
lr2-sub-not-inverted        FAIL  BROKEN example: LR2 crossover at 80 Hz without the inversion that a second-order one needs
biamp-lr2-tweeter-normal    FAIL  BROKEN example: active bi-amp with LR2 at 2 kHz and the tweeter in normal polarity
```

Without options, the script judges the default preset, `aligned-lr4-80`: a sub and two main speakers with an LR4 crossover at 80 Hz, all of them
arriving together. This is what good looks like:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset aligned-lr4-80; echo "exit status: $?"
```

```text
Phase Alignment Verifier: aligned-lr4-80
2.1 system with an LR4 crossover at 80 Hz, equal arrival times and normal polarity
Status: PASS

Summation: PASS
  channels:                   a = sub, b = main
  verdict:                    aligned
  reference_hz:               80
  sum_at_crossover_db:        0
  null_depth_db:              0
  summed_ripple_db:           0
  phase_difference_deg:       0
  polarity_inversion_present: no
  recommended:                no change needed
    delay_channel:            none
    delay_adjust_ms:          0
    flip_channel:             none
    polarity_a, polarity_b:   normal, normal
    sum_at_crossover_db:      0
    null_depth_db:            0
    summed_ripple_db:         0
  Warnings:
    - none
  Recommendations:
    - Keep the polarity and delay as they are.
  Audit: ok

Group delay: PASS
  verdict:                    below_threshold
  peak:                       12.98 ms (0.37 cycles) at 28.2508 Hz, threshold 35.40 ms
  worst:                      8.35 ms (0.59 cycles) at 70.9627 Hz, threshold 14.09 ms
  Warnings:
    - none
  Recommendations:
    - No change is needed for group delay.
  Audit: ok

Notes:
  - The presets are illustrative example values, not measurements. Replace them with your own.
  - The drivers are ideal and the sum holds for one position. Measure again before keeping a change.

Result: PASS
exit status: 0
```

How to read it:

| Line | Meaning |
|---|---|
| `channels` | **`a` gets the low-pass, `b` the high-pass.** `a` is the sub or the woofer, `b` the main speaker or the tweeter |
| `sum_at_crossover_db` | Level of both together at the crossover. 0 is one driver alone at full level |
| `null_depth_db` | **The number to watch.** How far the sum is below what the same two drivers give in phase. 0 is perfect |
| `summed_ripple_db` | Highest minus lowest level, from two octaves below the crossover to two octaves above |
| `phase_difference_deg` | Phase of `b` minus phase of `a` at the crossover. 0 adds up, 180 cancels |
| `recommended` | The best delay and polarity that the advisor found. The indented lines are what to expect with them |
| `Audit` | Whether the report is genuine and its **recommendation** is sound. It does not say that your present setup is good |

The commands below that end in `echo "exit status: $?"` print the exit status as their last line. Where a command ends in `sed` or `grep`, its
output is an excerpt; every line shown is as printed.

## Where the 6 dB go

At the crossover, both drivers play the same note at the same level. An LR4 or LR2 filter has each of them at -6 dB there, which is half the
sound pressure. Two halves make a whole, **if they arrive in step**. For two equal levels, the loss depends only on the angle between them:

```text
null_depth_db = -20 * log10(|cos(angle / 2)|)
```

You can watch it grow. Here the mains arrive later and later behind the sub, at 80 Hz with LR4:

```sh
for ms in 0 1 2 3 4 5 6.25; do
  echo "$ms ms: $(python3 examples/phase-alignment/verify_phase_alignment.py --delay-ms $ms | grep -m1 null_depth_db)"
done
```

```text
0 ms:   null_depth_db:              0
1 ms:   null_depth_db:              0.2773
2 ms:   null_depth_db:              1.1469
3 ms:   null_depth_db:              2.7458
4 ms:   null_depth_db:              5.4195
5 ms:   null_depth_db:              10.2004
6.25 ms:   null_depth_db:              120
```

| Angle | Loss | At 80 Hz | At 2 kHz | What it means |
|---|---|---|---|---|
| 54° | 1 dB | 1.9 ms or 0.64 m | 0.07 ms or 2.6 cm | Up to here the advisor says `aligned` |
| 90° | 3 dB | 3.1 ms or 1.07 m | 0.13 ms or 4.3 cm | `partial_loss` |
| **120°** | **6 dB** | **4.2 ms or 1.43 m** | **0.17 ms or 5.7 cm** | **Above this, `cancellation`** |
| 180° | Everything | 6.25 ms or 2.15 m | 0.25 ms or 8.6 cm | A null |

The distances are for sound at 343.2 m/s, which is air at 20 °C. They are the *difference* between the two ways to your ears.

**Why 6 dB is the line.** At 120°, the two halves together are exactly as loud as one of them alone. Your second driver adds nothing. Beyond that
it takes away: **switch the sub off, and the crossover gets louder.** You paid for that driver and its amplifier, and they work against you. Nor
can you buy the 6 dB back: that takes four times the power, and at 180° no power is enough, because both sides rise together.

### An inverted sub

The most common reason is the simplest: plus and minus swapped, or the phase switch of the sub in the wrong position. Distance, slope and
frequency are all correct here, and only the polarity of the sub is not:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset inverted-sub-null; echo "exit status: $?"
```

```text
Phase Alignment Verifier: inverted-sub-null
BROKEN example: LR4 crossover at 80 Hz with the sub polarity inverted, a null at the crossover
Status: FAIL

Summation: FAIL
  channels:                   a = sub, b = main
  verdict:                    cancellation
  reference_hz:               80
  sum_at_crossover_db:        -120
  null_depth_db:              120
  summed_ripple_db:           119.932
  phase_difference_deg:       180
  polarity_inversion_present: yes
  recommended:                change needed
    delay_channel:            none
    delay_adjust_ms:          0
    flip_channel:             a (sub)
    polarity_a, polarity_b:   normal, normal
    sum_at_crossover_db:      0
    null_depth_db:            0
    summed_ripple_db:         0
  Warnings:
    - sub and main lose 120.0 dB at 80 Hz against an in-phase sum.
  Recommendations:
    - Set the sub polarity to normal.
    - Expected at 80 Hz: 0.0 dB instead of -120.0 dB. Measure again before keeping the change.
    - Never fill a cancellation with an EQ boost: it costs headroom and the null remains.
  Audit: ok

Notes:
  - The presets are illustrative example values, not measurements. Replace them with your own.
  - The drivers are ideal and the sum holds for one position. Measure again before keeping a change.

Result: FAIL
exit status: 1
```

- **-120 dB is a floor and not a measurement.** A perfect null is minus infinity, and the advisor stops at -120.
- **The null is wide.** It is not one missing note: in this model the sum is still 7 dB down at about 63 and 101 Hz.
- **`Audit: ok` next to `FAIL` is correct.** The status judges the setup, and the audit judges the report and what it recommends.

A real null is less deep, because two real drivers never have exactly the same level. With the sub 6 dB quieter:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset inverted-sub-null --level-a-db -6 | grep -m1 null_depth_db
```

```text
  null_depth_db:              9.5699
```

Still a `FAIL`. **So a dip of "only" 10 dB can be a completely wrong polarity.** Do what the report says and check it:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset inverted-sub-null --polarity-a normal | grep -E '^Status|^Given|verdict|null_depth_db'
```

```text
Status: PASS
Given by options: --polarity-a
  verdict:                    aligned
  null_depth_db:              0
    null_depth_db:            0
```

`null_depth_db` is there twice: once for the setup you stated, and once for the recommended one.

## Slopes and polarity

Every filter shifts the phase. What matters is how far apart the low-pass and the high-pass end up:

- **Second order, 12 dB per octave (LR2, BW2):** the two bands are **180° apart at every frequency**. One of them has to be inverted.
- **Fourth order, 24 dB per octave (LR4, BW4):** they are 360° apart, which is **in phase**. Invert nothing.
- **Linkwitz-Riley (LR)** sums to 0 dB when aligned, flat. **Butterworth (BW)** has each band at -3 dB instead of -6 dB at the crossover, so it
  sums to **+3 dB**.

All eight combinations at 80 Hz, with equal arrival times:

```sh
for slope in LR2 BW2 LR4 BW4; do for sub in normal inverted; do
  echo "$slope, sub $sub: $(python3 examples/phase-alignment/verify_phase_alignment.py --crossover-topology $slope --polarity-a $sub | grep -m1 sum_at_crossover_db)"
done; done
```

```text
LR2, sub normal:   sum_at_crossover_db:        -120
LR2, sub inverted:   sum_at_crossover_db:        0
BW2, sub normal:   sum_at_crossover_db:        -120
BW2, sub inverted:   sum_at_crossover_db:        3.0103
LR4, sub normal:   sum_at_crossover_db:        0
LR4, sub inverted:   sum_at_crossover_db:        -120
BW4, sub normal:   sum_at_crossover_db:        3.0103
BW4, sub inverted:   sum_at_crossover_db:        -120
```

| Slope | Invert one driver? | Aligned sum | Remember |
|---|---|---|---|
| `LR4` | No | 0 dB, flat | The default of this project, and the one to choose if in doubt |
| `LR2` | **Yes** | 0 dB, flat | Gentle, so both drivers play together over a wide range |
| `BW4` | No | +3 dB at the crossover | Needs a cut there |
| `BW2` | **Yes** | +3 dB at the crossover | Needs an inversion and a cut |

**A BW crossover can be `aligned` and still too loud.** `null_depth_db` compares with the best that the two drivers can do, and for BW that is +3
dB. The verifier says `PASS`, and tells you about the bump under `Recommendations`:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --crossover-topology BW4 | sed -n '/^Summation/,/Audit/p'
```

```text
Summation: PASS
  channels:                   a = sub, b = main
  verdict:                    aligned
  reference_hz:               80
  sum_at_crossover_db:        3.0103
  null_depth_db:              0
  summed_ripple_db:           2.9765
  phase_difference_deg:       0
  polarity_inversion_present: no
  recommended:                no change needed
    delay_channel:            none
    delay_adjust_ms:          0
    flip_channel:             none
    polarity_a, polarity_b:   normal, normal
    sum_at_crossover_db:      3.0103
    null_depth_db:            0
    summed_ripple_db:         2.9765
  Warnings:
    - none
  Recommendations:
    - Keep the polarity and delay as they are.
    - Aligned Butterworth bands add up to +3.0 dB near the crossover: use a Linkwitz-Riley crossover or a cut there.
  Audit: ok
```

### LR2 without the inversion

Somebody changes an LR4 crossover to LR2, because it "sounds more natural", and forgets the polarity. Both plugs are right, both switches are on
normal, and the bass at 80 Hz is gone:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset lr2-sub-not-inverted; echo "exit status: $?"
```

```text
Phase Alignment Verifier: lr2-sub-not-inverted
BROKEN example: LR2 crossover at 80 Hz without the inversion that a second-order one needs
Status: FAIL

Summation: FAIL
  channels:                   a = sub, b = main
  verdict:                    cancellation
  reference_hz:               80
  sum_at_crossover_db:        -120
  null_depth_db:              120
  summed_ripple_db:           118.913
  phase_difference_deg:       180
  polarity_inversion_present: no
  recommended:                change needed
    delay_channel:            none
    delay_adjust_ms:          0
    flip_channel:             b (main)
    polarity_a, polarity_b:   normal, inverted
    sum_at_crossover_db:      0
    null_depth_db:            0
    summed_ripple_db:         0
  Warnings:
    - sub and main lose 120.0 dB at 80 Hz against an in-phase sum.
  Recommendations:
    - Set the main polarity to inverted.
    - Expected at 80 Hz: 0.0 dB instead of -120.0 dB. Measure again before keeping the change.
    - Never fill a cancellation with an EQ boost: it costs headroom and the null remains.
  Audit: ok

Notes:
  - The presets are illustrative example values, not measurements. Replace them with your own.
  - The drivers are ideal and the sum holds for one position. Measure again before keeping a change.

Result: FAIL
exit status: 1
```

**It says to invert the main, and you may invert the sub instead.** Only the difference between the two counts, and one sub is easier to change
than two main speakers. Both main speakers must keep the **same** polarity, or you trade the hole at 80 Hz for a hollow stereo image:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset lr2-sub-not-inverted --polarity-a inverted | grep -E '^Status|^Given|verdict|null_depth_db'
```

```text
Status: PASS
Given by options: --polarity-a
  verdict:                    aligned
  null_depth_db:              0
    null_depth_db:            0
```

## Delay: who arrives first

Sound needs about 3 ms for a metre. Whoever is closer to you arrives first, and **the first one gets the delay**. You cannot play something
before it arrives, so there are no negative delays anywhere in Garage Audio.

**`--delay-ms` is how much later `b` arrives than `a`.** It describes your setup as it is now. It is not the delay that you dial in; that one is
`delay_adjust_ms` in the answer, and it comes on top of what this channel already has.

| What you have | How to enter it | What you get |
|---|---|---|
| **The mains are late:** the sub is closer to you | `--delay-ms`, or [the two distances](#from-a-tape-measure) | A delay for the sub |
| **The sub is late:** it is farther away, or its own electronics take time | [`--measured-phase-difference`](#late-sub). `--delay-ms` cannot say it | A delay for the mains |

### Late mains

The sub stands next to the workbench where you are, and the speakers hang about 1 m farther away:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset near-sub-late-mains; echo "exit status: $?"
```

```text
Phase Alignment Verifier: near-sub-late-mains
sub next to the workbench, mains about 1 m farther away, so they arrive 2.9 ms later
Status: WARN

Summation: WARN
  channels:                   a = sub, b = main
  verdict:                    partial_loss
  reference_hz:               80
  sum_at_crossover_db:        -2.5459
  null_depth_db:              2.5459
  summed_ripple_db:           3.1561
  phase_difference_deg:       -83.52
  polarity_inversion_present: no
  recommended:                change needed
    delay_channel:            a (sub)
    delay_adjust_ms:          2.9
    flip_channel:             none
    polarity_a, polarity_b:   normal, normal
    sum_at_crossover_db:      0
    null_depth_db:            0
    summed_ripple_db:         0
  Warnings:
    - sub and main lose 2.5 dB at 80 Hz against an in-phase sum.
  Recommendations:
    - Add 2.9 ms of delay to the sub channel.
    - Expected at 80 Hz: 0.0 dB instead of -2.5 dB. Measure again before keeping the change.
    - Never fill a cancellation with an EQ boost: it costs headroom and the null remains.
  Audit: ok

Notes:
  - The presets are illustrative example values, not measurements. Replace them with your own.
  - The drivers are ideal and the sum holds for one position. Measure again before keeping a change.

Result: WARN
exit status: 0
```

2.5 dB is not dramatic, and this is a `WARN` with exit status 0. It is also free to repair. Give the sub 2.9 ms, and both arrive together:
`--delay-ms 0`.

### From a tape measure

For a sub and mains you can give two distances to your ears instead of the delay:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --sub-distance-m 2 --main-distance-m 3 --temperature-c 10 | sed '/^Group delay/,$d'
```

```text
Phase Alignment Verifier: aligned-lr4-80
2.1 system with an LR4 crossover at 80 Hz, equal arrival times and normal polarity
Status: WARN
Given by options: --sub-distance-m, --main-distance-m, --temperature-c
Derived input: delay_ms 2.9646 from 3 m to the mains and 2 m to the sub, at 10 C

Summation: WARN
  channels:                   a = sub, b = main
  verdict:                    partial_loss
  reference_hz:               80
  sum_at_crossover_db:        -2.6739
  null_depth_db:              2.6739
  summed_ripple_db:           3.3081
  phase_difference_deg:       -85.3805
  polarity_inversion_present: no
  recommended:                change needed
    delay_channel:            a (sub)
    delay_adjust_ms:          2.9646
    flip_channel:             none
    polarity_a, polarity_b:   normal, normal
    sum_at_crossover_db:      0
    null_depth_db:            0
    summed_ripple_db:         0
  Warnings:
    - sub and main lose 2.7 dB at 80 Hz against an in-phase sum.
  Recommendations:
    - Add 2.9646 ms of delay to the sub channel.
    - Expected at 80 Hz: 0.0 dB instead of -2.7 dB. Measure again before keeping the change.
    - Never fill a cancellation with an EQ boost: it costs headroom and the null remains.
  Audit: ok

```

- **This is a derived helper.** `crossover_advisor` turns the difference into milliseconds, `delay_ms 2.9646` here. That number becomes the
  input, and nothing else. The figures and the verdict still come from `phase_advisor`, exactly as if you had typed `--delay-ms 2.9646`.
- **Give both distances**, and no `--delay-ms` with them. The temperature is optional, 20 °C if you leave it out. In cold air sound is slower.
- **It knows geometry only.** A sub with its own DSP, or a wireless one, is later than its distance says. Then only a measurement helps.

If the sub is farther away than the mains, the helper refuses, because `--delay-ms` would have to be negative. It still tells you the difference:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --sub-distance-m 4.5 --main-distance-m 2; echo "exit status: $?"
```

```text
error: --sub-distance-m: the sub is farther away and arrives 7.2841 ms after the mains, but --delay-ms cannot be negative; delay the mains by that much, or give --measured-phase-difference
exit status: 2
```

**Delay the mains by those 7.3 ms** as a first value, then measure.

### Late sub

This is the usual case in a garage: the sub goes into the far corner, out of the way. In this preset it is about 2.5 m behind the mains. The
preset states the phase of the mains minus that of the sub, as a measurement would show it:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset late-corner-sub; echo "exit status: $?"
```

```text
Phase Alignment Verifier: late-corner-sub
BROKEN example: sub in a corner about 2.5 m behind the mains, about 7.3 ms late and not aligned
Status: FAIL

Summation: FAIL
  channels:                   a = sub, b = main
  verdict:                    cancellation
  reference_hz:               80
  sum_at_crossover_db:        -11.7401
  null_depth_db:              11.7401
  summed_ripple_db:           13.9068
  phase_difference_deg:       -150
  polarity_inversion_present: no
  recommended:                change needed
    delay_channel:            b (main)
    delay_adjust_ms:          7.2917
    flip_channel:             none
    polarity_a, polarity_b:   normal, normal
    sum_at_crossover_db:      0
    null_depth_db:            0
    summed_ripple_db:         0.1093
  Warnings:
    - sub and main lose 11.7 dB at 80 Hz against an in-phase sum.
  Recommendations:
    - Add 7.2917 ms of delay to the main channel.
    - Expected at 80 Hz: 0.0 dB instead of -11.7 dB. Measure again before keeping the change.
    - Never fill a cancellation with an EQ boost: it costs headroom and the null remains.
  Audit: ok

Notes:
  - The presets are illustrative example values, not measurements. Replace them with your own.
  - The drivers are ideal and the sum holds for one position. Measure again before keeping a change.
  - The measured phase difference already contains the filters, delay and polarity, so within its range it decides the phase and those inputs do not.

Result: FAIL
exit status: 1
```

- **The mains get the delay, not the sub.** Delaying the sub further, as many do first, makes it later still.
- **-150 is the same as +210.** 7.3 ms are 210° at 80 Hz, and the report prints angles from -180 to 180. So the sign alone does not say who is
  late. The distances do.
- **All other full-range outputs get the same delay.** With two subs, treat them as a group:
  [align the group with the mains](multi-sub-walkthrough.md#align-the-group-with-the-mains).
- **Picture and sound:** 7 ms more on the mains is harmless with a film. For larger delays, see [lip sync](av-lipsync-and-codec-latency.md).

### Polarity is not a delay

Turning the phase switch and adding 6.25 ms both give 180° at 80 Hz. They are different things: the switch turns **every** frequency by 180°, and
a delay turns high ones more than low ones. So one cannot stand in for the other. For the same reason, a delay that is wrong by a **whole
period** looks fine at the crossover, and only there:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --delay-ms 12.5 | sed -n '/^Summation/,/Audit/p'
```

```text
Summation: PASS
  channels:                   a = sub, b = main
  verdict:                    aligned
  reference_hz:               80
  sum_at_crossover_db:        0
  null_depth_db:              0
  summed_ripple_db:           3.9215
  phase_difference_deg:       0
  polarity_inversion_present: no
  recommended:                change needed
    delay_channel:            a (sub)
    delay_adjust_ms:          12.5
    flip_channel:             none
    polarity_a, polarity_b:   normal, normal
    sum_at_crossover_db:      0
    null_depth_db:            0
    summed_ripple_db:         0
  Warnings:
    - none
  Recommendations:
    - Add 12.5 ms of delay to the sub channel.
    - Expected at 80 Hz: 0.0 dB instead of 0.0 dB. Measure again before keeping the change.
  Audit: ok
```

12.5 ms is one period of 80 Hz. The verdict is `aligned`, but `summed_ripple_db` is 3.9 dB, and the advisor would rather have the 12.5 ms on the
sub. **Read the ripple and compare the arrival times, not only the verdict.**

## Mixed slopes

A sub amplifier with a fixed 24 dB per octave, and speakers behind a gentle 12 dB per octave high-pass: that happens easily, and often without a
filter of yours. A small sealed speaker already falls by 12 dB per octave below its resonance. The bands are then neither in phase nor opposite.
LR4 with BW2 is 90° apart at the corner:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset mixed-slope-lr4-bw2; echo "exit status: $?"
```

```text
Phase Alignment Verifier: mixed-slope-lr4-bw2
LR4 low-pass on the sub, but only a BW2 high-pass on the mains: 90 degrees apart at 80 Hz
Status: WARN

Summation: WARN
  channels:                   a = sub, b = main
  verdict:                    partial_loss
  reference_hz:               80
  sum_at_crossover_db:        -3.0103
  null_depth_db:              3.0103
  summed_ripple_db:           3.4778
  phase_difference_deg:       -90
  polarity_inversion_present: no
  recommended:                change needed
    delay_channel:            b (main)
    delay_adjust_ms:          3.0208
    flip_channel:             b (main)
    polarity_a, polarity_b:   normal, inverted
    sum_at_crossover_db:      -0.003
    null_depth_db:            0.003
    summed_ripple_db:         0.1502
  Warnings:
    - sub and main lose 3.0 dB at 80 Hz against an in-phase sum.
  Recommendations:
    - Set the main polarity to inverted.
    - Add 3.0208 ms of delay to the main channel.
    - Expected at 80 Hz: -0.0 dB instead of -3.0 dB. Measure again before keeping the change.
    - Never fill a cancellation with an EQ boost: it costs headroom and the null remains.
  Audit: ok

Notes:
  - The presets are illustrative example values, not measurements. Replace them with your own.
  - The drivers are ideal and the sum holds for one position. Measure again before keeping a change.
  - The measured phase difference already contains the filters, delay and polarity, so within its range it decides the phase and those inputs do not.
  - The advisor models both filters with one slope: the levels are modelled, the phase is the stated one.

Result: WARN
exit status: 0
```

- **Neither polarity is right here.** At 90°, both lose 3 dB at the crossover. It takes an inversion **and** a delay, and it fits less well than
  a matched pair.
- **The better repair is the same slope on both sides.** Set LR4 on both, then look at time and polarity again.
- **This preset states its phase values.** The advisor has only one `--crossover-topology` for both filters, so it cannot model such a pair by
  itself. The preset names LR4 and overrides the phase with the one that LR4 and BW2 have. The **levels** are still those of LR4 on both sides,
  where a real BW2 is 3 dB louder at the corner. The loss of the real filters is about 2.9 instead of 3.0 dB, close enough here, but not in
  general.

For your own mixed system, enter a [measured phase difference](#use-your-own-values).

## Active bi-amp

Between a woofer and a tweeter, everything is the same and much smaller. At 2 kHz, half a wavelength is 8.6 cm. **The width of a hand is the
difference between a flat sum and a null.** And one new thing matters more than any null: the tweeter has no passive crossover in front of it any
more.

> **The high-pass of the tweeter is mandatory, at 800 Hz or more.** Below that, the advisor refuses to calculate at all. 800 Hz is the lowest
> corner that is accepted, and not a safe one for your tweeter: take the highest of 800 Hz, twice the resonance, and what the maker allows. See
> [active bi-amp and tweeter protection](active-biamp-guide.md#why-bi-amp-and-what-can-go-wrong).

LR2 at 2 kHz, with both drivers wired as the plus signs suggest:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset biamp-lr2-tweeter-normal; echo "exit status: $?"
```

```text
Phase Alignment Verifier: biamp-lr2-tweeter-normal
BROKEN example: active bi-amp with LR2 at 2 kHz and the tweeter in normal polarity
Status: FAIL

Summation: FAIL
  channels:                   a = woofer, b = tweeter
  verdict:                    cancellation
  reference_hz:               2000
  sum_at_crossover_db:        -120
  null_depth_db:              120
  summed_ripple_db:           118.913
  phase_difference_deg:       180
  polarity_inversion_present: no
  recommended:                change needed
    delay_channel:            none
    delay_adjust_ms:          0
    flip_channel:             b (tweeter)
    polarity_a, polarity_b:   normal, inverted
    sum_at_crossover_db:      0
    null_depth_db:            0
    summed_ripple_db:         0
  Warnings:
    - woofer and tweeter lose 120.0 dB at 2000 Hz against an in-phase sum.
  Recommendations:
    - Set the tweeter polarity to inverted.
    - Expected at 2000 Hz: 0.0 dB instead of -120.0 dB. Measure again before keeping the change.
    - Never fill a cancellation with an EQ boost: it costs headroom and the null remains.
  Audit: ok

Notes:
  - The presets are illustrative example values, not measurements. Replace them with your own.
  - The drivers are ideal and the sum holds for one position. Measure again before keeping a change.

Result: FAIL
exit status: 1
```

Voices sound hollow and distant, and no level control helps. Inverting **both** tweeters repairs it, which is the preset
`biamp-lr2-tweeter-inverted`:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset biamp-lr2-tweeter-inverted | sed -n '/^Summation/,/Audit/p'
```

```text
Summation: PASS
  channels:                   a = woofer, b = tweeter
  verdict:                    aligned
  reference_hz:               2000
  sum_at_crossover_db:        0
  null_depth_db:              0
  summed_ripple_db:           0
  phase_difference_deg:       0
  polarity_inversion_present: yes
  recommended:                no change needed
    delay_channel:            none
    delay_adjust_ms:          0
    flip_channel:             none
    polarity_a, polarity_b:   normal, inverted
    sum_at_crossover_db:      0
    null_depth_db:            0
    summed_ripple_db:         0
  Warnings:
    - none
  Recommendations:
    - Keep the polarity and delay as they are.
  Audit: ok
```

**For a tweeter, LR4 is the better choice anyway.** It needs no inversion, and 24 dB per octave keeps far more bass away from the tweeter than
12.

### Horns, domes and centimetres

The driver of a horn sits at its back end, and a dome sits flush on the front. So one of the two is rarely exactly as far away as the woofer. If
the tweeter is only 3.4 cm farther, 0.1 ms:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset biamp-lr2-tweeter-inverted --delay-ms 0.1 | sed -n '/^Summation/,/Audit/p'
```

```text
Summation: WARN
  channels:                   a = woofer, b = tweeter
  verdict:                    partial_loss
  reference_hz:               2000
  sum_at_crossover_db:        -1.8408
  null_depth_db:              1.8408
  summed_ripple_db:           3.8491
  phase_difference_deg:       -72
  polarity_inversion_present: yes
  recommended:                change needed
    delay_channel:            a (woofer)
    delay_adjust_ms:          0.1
    flip_channel:             none
    polarity_a, polarity_b:   normal, inverted
    sum_at_crossover_db:      0
    null_depth_db:            0
    summed_ripple_db:         0
  Warnings:
    - woofer and tweeter lose 1.8 dB at 2000 Hz against an in-phase sum.
  Recommendations:
    - Add 0.1 ms of delay to the woofer channel.
    - Expected at 2000 Hz: 0.0 dB instead of -1.8 dB. Measure again before keeping the change.
    - Never fill a cancellation with an EQ boost: it costs headroom and the null remains.
  Audit: ok
```

Here the woofer gets the delay. That holds for one height of your ears: stand up from the bench, and the two distances change by centimetres.
**Align at the height where you listen**, and do not chase the last tenth of a dB.

The protection capacitor of the tweeter also shifts the phase, by about 27° at the crossover in the
[bi-amp guide](active-biamp-guide.md#2-fit-the-capacitor). It stays in. Measure with it in place.

## The safety limits

These are not preferences of this guide. The advisor refuses the values, and the live system has limits of its own:

| Limit | In the advisor and verifier | In the live system |
|---|---|---|
| **A delay is never negative** | `--delay-ms` from 0 to 200, `delay_adjust_ms` from 0 to 20 | 0 to 20 ms for each speaker or sub, otherwise refused |
| **A bi-amped tweeter has a high-pass of 800 Hz or more** | Lower is refused, and a missing one fails the audit | Required, 800 to 8000 Hz. The owner can only raise the floor |
| **No boost** | Trims from -60 to 0 dB, `max_eq_gain_db` is always 0 | Trims and EQ only cut |

Where each one is enforced: [safety invariants](safety-invariants.md#the-table), with notes on [delays](safety-invariants.md#delays) and
[tweeters and ported subs](safety-invariants.md#tweeters-and-ported-subs). **An advisor is not the enforcement.** On a CamillaDSP of your own,
nothing in this project stops a wrong configuration.

### What a refusal looks like

An invalid value gives exactly one line, `error: ...`, on **standard error**, nothing on standard output, and exit status 2. It is not raised or
clamped to something that would work.

A negative delay:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --delay-ms -1; echo "exit status: $?"
```

```text
error: --delay-ms must be from 0 to 200
exit status: 2
```

A crossover for a tweeter below 800 Hz:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset biamp-lr2-tweeter-inverted --crossover-hz 500; echo "exit status: $?"
```

```text
error: the tweeter high-pass (--crossover-hz) must be at least 800 Hz
exit status: 2
```

The same for a separate high-pass corner:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset biamp-lr2-tweeter-inverted --tweeter-hpf-hz 500; echo "exit status: $?"
```

```text
error: --tweeter-hpf-hz must be from 800 to 20000
exit status: 2
```

To see that the line is on standard error, throw standard error away. Only the exit status is left:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --delay-ms -1 2>/dev/null; echo "exit status: $?"
```

```text
exit status: 2
```

A bi-amp pair without any crossover is accepted as input, but it fails the audit, and the exit status is 1. The sum would be perfect, and the
tweeter would get all the bass:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset biamp-lr2-tweeter-inverted --crossover-topology none --polarity-b normal | grep -E '^Status|^Summation|verdict: +aligned|high-pass'
```

```text
Status: FAIL
Summation: FAIL
  verdict:                    aligned
    - The tweeter has no modelled high-pass. Never play it without one of at least 800 Hz.
  Audit: FAILED: plan: the tweeter has no high-pass of at least 800 Hz
```

## Group delay is something else

Cancellation is about **two** drivers. Group delay is about **one** chain of filters that holds some frequencies back longer than others. A steep
subsonic filter, a port and a steep low-pass add up:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset steep-ported-cascade; echo "exit status: $?"
```

```text
Phase Alignment Verifier: steep-ported-cascade
ported sub with a steep subsonic filter and an LR4 low-pass: long group delay at the port tuning
Status: WARN

Group delay: WARN
  verdict:                    bass_overhang
  peak:                       49.38 ms (1.11 cycles) at 22.4404 Hz, threshold 44.56 ms
  worst:                      45.65 ms (1.22 cycles) at 26.6704 Hz, threshold 37.49 ms
  audible range:              21.1851 to 39.9052 Hz
  Warnings:
    - Group delay is 45.65 ms (1.22 cycles) at 26.6704 Hz, above the threshold of 37.49 ms.
  Recommendations:
    - Audible bass overhang is likely: use gentler or fewer high-pass sections, a lower tuning or a lower Q.
  Audit: ok

Notes:
  - The presets are illustrative example values, not measurements. Replace them with your own.
  - The drivers are ideal and the sum holds for one position. Measure again before keeping a change.

Result: WARN
exit status: 0
```

- **A delay setting does not repair this.** It moves every frequency by the same time. What is long at 27 Hz stays long.
- **The threshold is a rule of thumb:** one period in the bass, and 1.6 ms from 625 Hz up. That is why it only gives a `WARN`, never a `FAIL`.
- **"Fewer high-pass sections" is never the subsonic filter.** It protects the cone. It costs time, and it stays. Aim for 0.8 times the port
  tuning, which is 24 Hz for this port, and keep 24 dB per octave:
  [subsonic protection](subwoofer-enclosure-and-subsonic-protection.md#why-a-ported-sub-unloads).

At 24 Hz, the result hardly changes:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset steep-ported-cascade --sections '[{"type": "ported", "fb_hz": 30, "ql": 7}, {"type": "highpass", "topology": "BW4", "freq_hz": 24}, {"type": "lowpass", "topology": "LR4", "freq_hz": 80}]' | grep -E '^Status|worst|audible range'
```

```text
Status: WARN
  worst:                      45.00 ms (1.20 cycles) at 26.6704 Hz, threshold 37.49 ms
  audible range:              21.1851 to 37.673 Hz
```

So accept this `WARN` with such a ported sub. A lower port tuning mostly moves the slow range further down. If it bothers you, a sealed cabinet
is the honest way out. Here is one with a resonance of 44 Hz:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset steep-ported-cascade --sections '[{"type": "sealed", "fc_hz": 44, "qtc": 0.707}, {"type": "lowpass", "topology": "LR4", "freq_hz": 80}]' | grep -E '^Status|worst|audible range'
```

```text
Status: PASS
  worst:                      8.58 ms (0.61 cycles) at 70.9627 Hz, threshold 14.09 ms
```

### A dip that no setting repairs

Not every hole near the crossover comes from the crossover. This preset is a measured dip at 98 Hz from a strong wall reflection:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset wall-bounce-null; echo "exit status: $?"
```

```text
Phase Alignment Verifier: wall-bounce-null
measured 98 Hz dip from a strong wall reflection: a cancellation that EQ cannot repair
Status: WARN

Group delay: WARN
  verdict:                    not_evaluated
  measured dip:               98 Hz, 15.8 dB deep: non_minimum_phase
  Warnings:
    - none
  Recommendations:
    - 98 Hz: this is a cancellation. Change placement, delay, polarity or treatment; EQ cannot repair it.
  Audit: ok

Notes:
  - The presets are illustrative example values, not measurements. Replace them with your own.
  - The drivers are ideal and the sum holds for one position. Measure again before keeping a change.

Result: WARN
exit status: 0
```

`non_minimum_phase` means that the sound arrives twice and cancels itself. Move the speaker or the sub:
[the SBIR guide](sbir-and-workbench-reflection-guide.md) shows which wall it is. A quick test: **mute the sub. If the dip stays, it is not the
alignment.**

## All presets and what to expect

| Preset | Shows | Status | Exit status |
|---|---|---|---|
| `aligned-lr4-80` (default) | 2.1, LR4 at 80 Hz, everything right | `PASS` | 0 |
| `biamp-lr2-tweeter-inverted` | Bi-amp, LR2 at 2 kHz with the inversion it needs | `PASS` | 0 |
| `near-sub-late-mains` | Mains 2.9 ms late: delay the sub | `WARN` | 0 |
| `mixed-slope-lr4-bw2` | Two different slopes, 90° apart | `WARN` | 0 |
| `steep-ported-cascade` | Long group delay at the port tuning | `WARN` | 0 |
| `wall-bounce-null` | A reflection that EQ cannot repair | `WARN` | 0 |
| `inverted-sub-null` | LR4 with an inverted sub | `FAIL` | 1 |
| `late-corner-sub` | Sub about 7.3 ms late: delay the mains | `FAIL` | 1 |
| `lr2-sub-not-inverted` | LR2 without its inversion | `FAIL` | 1 |
| `biamp-lr2-tweeter-normal` | Bi-amp, LR2 without its inversion | `FAIL` | 1 |

Four of them are broken on purpose. `--all` runs all ten and exits with the worst status, so **it always ends with 1**:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --all | tail -n 13
```

```text
All presets:
  PASS  aligned-lr4-80 (expected PASS)
  PASS  biamp-lr2-tweeter-inverted (expected PASS)
  WARN  near-sub-late-mains (expected WARN)
  WARN  mixed-slope-lr4-bw2 (expected WARN)
  WARN  steep-ported-cascade (expected WARN)
  WARN  wall-bounce-null (expected WARN)
  FAIL  inverted-sub-null (expected FAIL)
  FAIL  late-corner-sub (expected FAIL)
  FAIL  lr2-sub-not-inverted (expected FAIL)
  FAIL  biamp-lr2-tweeter-normal (expected FAIL)

Worst result: FAIL
```

### How a verdict becomes a status

The advisor gives a verdict, and the verifier only translates it. The worst part decides:

| Part | Verdict of the advisor | Status |
|---|---|---|
| Summation | `aligned`: up to 1 dB lost at the crossover | `PASS` |
| | `partial_loss`: up to 6 dB | `WARN` |
| | `cancellation`: more than 6 dB | `FAIL` |
| Group delay | `below_threshold`, or `not_evaluated` without any `sections` | `PASS` |
| | `bass_overhang`, `transient_smear` or both | `WARN` |
| Measured dip | `minimum_phase`, `inconclusive` | No change |
| | `non_minimum_phase` | `WARN` |
| Audit | Failed | `FAIL` |
| Any | A verdict that the verifier does not know | `FAIL` |

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`, and also `--help` and `--list-presets` |
| 1 | `FAIL` |
| 2 | An invalid or refused value. Nothing was judged |

**A script that has to stop on a `WARN` must read `status`**, because the exit status is 0.

## Use your own values

The options replace single values of a preset, and the rest stays. So start from the preset that is closest to your system, and check in the
output what `Given by options` lists.

| Option | What to enter |
|---|---|
| `--pair` | `sub_main`, `biamp` or `stereo` |
| `--crossover-topology`, `--crossover-hz` | The slope and corner that are really in place, on both sides |
| `--delay-ms` | How much later `b` arrives than `a`, 0 to 200 |
| `--sub-distance-m`, `--main-distance-m`, `--temperature-c` | Instead of `--delay-ms`, for a sub and mains |
| `--polarity-a`, `--polarity-b` | `normal` or `inverted` |
| `--level-a-db`, `--level-b-db` | How much quieter one driver is, -60 to 0. Leave out a trim that only makes two drivers equally loud |
| `--tweeter-hpf-hz` | Bi-amp only: the corner of the tweeter high-pass if it is not the crossover, 800 or more |
| `--measured-phase-difference` | Phase of `b` minus phase of `a`, such as `60:10,80:-20` |
| `--sections`, `--measured` | JSON lists for group delay and dips, as in the [reference](../phase-advisor.md#group-delay) |

`--help` lists the others.

### With a measured phase

A measurement beats every assumption above, because it contains the real drivers, their distance and the room. Measure the sub alone and the
mains alone, **with the filters, delays and polarity in place**, subtract the phase of the sub from that of the mains, and enter a few points
around the crossover:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset near-sub-late-mains --measured-phase-difference 60:10,80:-20,100:-35 | sed -n '/^Summation/,$p'
```

```text
Summation: PASS
  channels:                   a = sub, b = main
  verdict:                    aligned
  reference_hz:               80
  sum_at_crossover_db:        -0.133
  null_depth_db:              0.133
  summed_ripple_db:           0.6254
  phase_difference_deg:       -20
  polarity_inversion_present: no
  recommended:                change needed
    delay_channel:            a (sub)
    delay_adjust_ms:          0.7812
    flip_channel:             none
    polarity_a, polarity_b:   normal, normal
    sum_at_crossover_db:      -0.0021
    null_depth_db:            0.0021
    summed_ripple_db:         0.2005
  Warnings:
    - none
  Recommendations:
    - Add 0.7812 ms of delay to the sub channel.
    - Expected at 80 Hz: -0.0 dB instead of -0.1 dB. Measure again before keeping the change.
  Audit: ok

Notes:
  - The presets are illustrative example values, not measurements. Replace them with your own.
  - The drivers are ideal and the sum holds for one position. Measure again before keeping a change.
  - The measured phase difference already contains the filters, delay and polarity, so within its range it decides the phase and those inputs do not.

Result: PASS
```

- **Both measurements need the same time reference.** A USB microphone has none: do not judge phase with it. You need an interface with a
  [loopback](measurement-mic-and-sweep-qa.md), and the Docker stack does not support one. Without it, trust the level of both together more than
  any phase: try a delay, and keep the one with the fullest crossover.
- **Within its range, the measurement replaces the modelled phase.** From 60 to 100 Hz, the 2.9 ms of the preset no longer count. Outside, the
  model goes on from the nearest point, **with those 2.9 ms**, and that still changes the ripple and the recommended delay a little. So state
  filters, delay and polarity as they were during the measurement, and cover an octave to each side if you can.
- **A measurement goes stale.** Change a filter, a delay or a polarity, and you have to measure again. The verifier refuses to combine the
  measured phase of a preset with such a change:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset late-corner-sub --delay-ms 3; echo "exit status: $?"
```

```text
error: --delay-ms: the measured phase of the preset late-corner-sub was taken without this change; give a new --measured-phase-difference, or "none" for the model alone
exit status: 2
```

### JSON for scripts

`--json` prints everything: the values that were judged, the full reports of the advisor with their curves, and the audits. That is long, 1256
lines for the default preset, so this picks some fields:

```sh
python3 examples/phase-alignment/verify_phase_alignment.py --preset near-sub-late-mains --json | python3 -c 'import json, sys
result = json.load(sys.stdin)
report = result["reports"]["summation"]
picked = {key: result[key] for key in ("preset", "status", "exit_code", "part_statuses", "applied", "live_sound_changed")}
picked["null_depth_db"] = report["null_depth_db"]
picked["recommended"] = report["recommended"]
print(json.dumps(picked, indent=2))'
```

```text
{
  "preset": "near-sub-late-mains",
  "status": "WARN",
  "exit_code": 0,
  "part_statuses": {
    "summation": "WARN"
  },
  "applied": false,
  "live_sound_changed": false,
  "null_depth_db": 2.5459,
  "recommended": {
    "change_needed": true,
    "delay_adjust_ms": 2.9,
    "delay_channel": "a",
    "flip_channel": null,
    "max_eq_gain_db": 0.0,
    "max_sum_db": 0.0,
    "min_sum_db": 0.0,
    "null_depth_db": 0.0,
    "polarity_a": "normal",
    "polarity_b": "normal",
    "sum_at_crossover_db": 0.0,
    "summed_ripple_db": 0.0
  }
}
```

- `payloads` has the exact input of the advisor. You can give `payloads.summation` to `garage-audio phase summation`, or to the MCP tool
  `phase_crossover_align`, and get the same report.
- `applied` and `live_sound_changed` are always `false`.
- **Errors are not JSON.** They are one line on standard error with exit status 2, also with `--json`.

### Put it into your system

The verifier applies nothing. On the Docker stack, these are the [fields for it](../audio-configuration.md#runtime-correction-contract):

| Recommendation | 2.1 | Bi-amp |
|---|---|---|
| Delay for `a` | `delay_ms` of the sub | `delay_ms` of **both** woofers |
| Delay for `b` | `mains_delay_ms` | `delay_ms` of **both** tweeters |
| Flip `a` or `b` | `invert` of the sub, for either one | **There is no field.** Only subs can be inverted |
| Slope | Always LR4 | `LR4`, `BW4` or `BW2`. There is no LR2 |

So on the Docker stack, use **LR4 for bi-amp**. The LR2 presets are for a CamillaDSP of your own, or for other equipment. Otherwise you would
have to swap plus and minus at both tweeters, with the amplifiers off, and label the cables for whoever comes next.

Then, in this order:

1. **Check the wiring.** If two drivers that should be alike differ in polarity, correct the cable and not the DSP.
2. **Change one thing**, polarity first, then delay.
3. **Measure at the seat, at a moderate level:** [measurement walkthrough](measurement-walkthrough.md#have-a-sub-align-it-first).
4. **Do the reverse test.** Invert the sub on purpose. **The deeper and more even the hole at the crossover, the better the alignment was.** Then
   turn it back.
5. **Compare a second seat.** An alignment that is perfect in one chair and bad in the next is worth less than a good compromise.
6. **Only then EQ, and only cuts.**

## Advisor & Verifier Limits

The verifier is a calculator with clear rules. It knows the values that you type in and nothing else:

- **The drivers are ideal.** Flat, without a roll-off or a phase of their own. Real ones have both, and so does every cabinet. An electrical LR4
  on a real speaker is rarely an acoustic LR4.
- **One listening position.** Each seat has other distances and so another sum. No room modes, no reflections, no directivity.
- **The presets are illustrative.** Their numbers are made up to show one problem each. They are not measurements, not even the ones that are
  entered as a "measured" phase.
- **One slope for both filters.** The mixed-slope preset gets around this with stated phase values. Its levels are those of LR4, and the 90° are
  calculated, not measured.
- **A measured phase is only as good as its timing.** Without a common time reference, with smoothing or with too few points, the result is wrong
  and still has four decimals. Outside the measured range it is an extrapolation.
- **A whole period looks like an alignment.** So does a phase angle with the wrong sign. Compare it with the distances.
- **The search is limited** to one period of the crossover and at most 20 ms, and to one delay and one inversion. If that is not enough, the
  report has a warning.
- **The thresholds for group delay are rules of thumb**, and not limits of hearing in your garage. The 1 dB and 6 dB for the summation are fixed
  lines as well: nothing changes suddenly at 6.0 dB.
- **`PASS` does not mean flat.** A BW crossover passes with its +3 dB, and a whole period passes with its ripple.
- **800 Hz is a floor for any tweeter and no recommendation for yours.** The verifier does not ask for its resonance. The
  [crossover advisor](../crossover-advisor.md#tweeter-protection) does.
- **It does not check the subsonic filter** of a ported sub, its cone travel or its port.
- **It is read-only.** It sets no delay, flips no polarity and cannot see how your cables are connected.
- **It does not replace a measurement.** It tells you what to try first.

## Run the tests

```sh
python3 -B -m unittest discover -s examples/phase-alignment -p 'test_*.py'
```

153 tests, standard library only, with no network and no audio.

## See also

- [Phase advisor](../phase-advisor.md): all formulas, fields and limits, the `garage-audio phase` commands and the MCP tools
- [Crossover advisor](../crossover-advisor.md): choosing the frequency, [slopes and polarity](../crossover-advisor.md#slopes-and-polarity), and
  the [subwoofer delay](../crossover-advisor.md#subwoofer-delay)
- [Active bi-amp and tweeter protection](active-biamp-guide.md): the whole two-way system, from the capacitor to the first power-on
- [Subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): the filter that has to stay
- [Add a second subwoofer](multi-sub-walkthrough.md): align the subs with each other first, then with the mains
- [SBIR and workbench reflections](sbir-and-workbench-reflection-guide.md): when the hole comes from a wall
- [Thin bass near the crossover](sound-troubleshooting.md#thin-bass-near-the-crossover): start from what you hear
- [Measure, improve, verify](measure-improve-verify.md): what to do after the alignment
- [Safety invariants](safety-invariants.md): every hard limit and where it is enforced
