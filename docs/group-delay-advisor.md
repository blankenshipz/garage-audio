# Group delay advisor

A subwoofer that plays loud and deep enough can still sound slow: the kick drum is a thump without an edge, and every bass line hums on the
same note. Often no single part is to blame. The crossover, the subsonic high-pass, the room cuts and the port each hold the bass back a
little, and **the delays add up**. This advisor calculates the sum, compares it with what is roughly audible, and names the stage that costs the
most. It also checks whether subwoofer and mains arrive together at the crossover. The code is in `garage_audio/group_delay_advisor.py` (standard
library only) and is used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it opens no file or device, does not use the network, plays nothing, writes nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

**It is a calculation from the values you type in, not a measurement.** Read the [model and physics limits](#model--physics-limits) too.

## When to use it

| Where | What you hear or plan | What to look at |
|---|---|---|
| A sealed 12 inch subwoofer under bookshelf speakers, LR4 at 80 Hz | A first setup that should just be right | The [PASS example](#a-sealed-12-inch-subwoofer-pass) |
| A ported 15 or 18 inch PA subwoofer in the garage | Plenty of level, but the kick drum drags | [Your own values](#your-own-garage-pa) and the [stages](#delays-add-up) |
| Cuts on room modes | Narrow filters from an automatic EQ, and the bass still rings | [Notches](#notches-early-in-the-middle-late-beside-it) |
| A subsonic high-pass on a ported box | How close to the port tuning `fb` it may be | [Subsonic high-pass](#the-subsonic-high-pass-and-the-port-tuning) |
| Subwoofer and mains together | Each sounds fine alone, but not both | [Arrival](#subwoofer-against-mains) |

Other pages look at the same system from another side:

- The [phase advisor](phase-advisor.md) adds up two channels with their phase and finds delay and polarity. Its `group-delay` command judges a
  free list of filters against a simpler threshold of one cycle, without a box and mains that belong together. The two can differ.
- The [crossover advisor](crossover-advisor.md) helps to choose the crossover, and the
  [phase and crossover alignment guide](guides/phase-and-crossover-alignment-guide.md) to align it.
- [Subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md) and the
  [driver excursion advisor](driver-excursion-advisor.md) cover what protects the cone.

## Quickstart

Run every command from the root of the checkout. The outputs on this page are complete and unchanged.

### A sealed 12 inch subwoofer: PASS

The usual start for a bookshelf system: a sealed subwoofer with a resonance of 42 Hz, LR4 at 80 Hz and sealed mains with a resonance of 55 Hz.

```sh
python3 -m garage_audio.group_delay_advisor --preset sealed-tight-lr4-pass; echo "exit $?"
```

```text
Group delay: PASS
  Box                sealed, 42 Hz
  Crossover          LR4, 80 Hz
  Subsonic           none
  Notches            0
  Largest delay      12.7 ms or 0.38 cycles at 30.18 Hz
  Worst for the ear  7.4 ms at 80 Hz, 0.62 of the threshold
  Arrival            subwoofer 7.4 ms, mains 8.0 ms, difference -0.6 ms
  Limits             limiter -1 dBFS, play cap 240 min
Stages at 80 Hz:
  crossover_lpf          5.6 ms    76.3 %   peak 6.8 ms (dominant)
  subsonic_hpf           0.0 ms     0.0 %   peak 0.0 ms
  peq_notches            0.0 ms     0.0 %   peak 0.0 ms
  acoustic_enclosure     1.8 ms    23.7 %   peak 6.5 ms
  Hz         level dB  delay ms    cycles  threshold ms
  20            -13.1      12.2      0.24          50.0
  25             -9.6      12.6      0.31          45.0
  31.5           -6.4      12.7      0.40          32.0
  40             -4.0      12.2      0.49          25.0
  50             -3.0      11.1      0.55          20.0
  63             -3.6       9.5      0.60          16.0
  80             -6.3       7.4      0.59          12.0
  100           -10.9       5.3      0.53          10.0
  125           -16.9       3.4      0.43           8.0
  160           -24.6       2.0      0.33           6.0
  200           -32.1       1.3      0.25           4.0
  250           -39.7       0.8      0.20           4.0
Checks:
  [PASS] GROUP_DELAY_OK: At 80 Hz the subwoofer branch lags by 7.4 ms or 0.59 cycles, 0.62 of the threshold of 12.0 ms.
  [PASS] CROSSOVER_ALIGNED: At 80 Hz the subwoofer arrives 0.6 ms or 0.05 periods before the mains.
  [PASS] LIMITS_OK: The limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
Assumptions:
  - The thresholds are a rule of thumb. For the bass they are extrapolated from tests at higher frequencies, and music in a room hides more than single clicks do.
  - The box is an ideal high-pass. The room, the port at high level and the inductance of the driver are left out.
  - The ported box has a compliance ratio of 1.414.
  - The delay of a room mode is not included. A cut that matches a mode takes that ringing away.
  - Latency that is the same for all channels is left out.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a filter or a delay, and measure the sum at the crossover afterwards.
exit 0
```

- **Largest delay** is the peak in ms. It is mostly at the lowest frequencies, where the ear forgives most.
- **Worst for the ear** is the frequency where the delay is largest in relation to the [threshold](#the-threshold). It decides the verdict.
- **Arrival** compares subwoofer and mains at the crossover frequency. A negative difference means that the subwoofer is early.
- **Stages** split the delay at the worst frequency. **peak** is the largest delay of that stage alone, which may be at another frequency.

Ratios are rounded up, so that 1.004 does not look like the 1.00 it exceeds. The JSON report has six decimals.

### Your own garage PA

An 18 inch subwoofer in a box tuned to 38 Hz, LR4 at 100 Hz to a pair of PA tops, a BW4 subsonic high-pass at 0.75 of the tuning, and one cut of
6 dB on a room mode at 48 Hz. The mains are delayed by 6 ms because somebody once read that this helps:

```sh
python3 -m garage_audio.group_delay_advisor --enclosure-type ported --enclosure-hz 38 --fs-hz 35 --crossover-hz 100 --subsonic-topology BW4 --subsonic-hz 28.5 --main-fc-hz 60 --main-delay-ms 6 --peq 48:4:-6; echo "exit $?"
```

```text
Group delay: WARN
  Box                ported, 38 Hz
  Crossover          LR4, 100 Hz
  Subsonic           BW4, 28.5 Hz
  Notches            1
  Largest delay      41.6 ms or 1.09 cycles at 26.31 Hz
  Worst for the ear  33.7 ms at 37.48 Hz, 1.26 of the threshold
  Arrival            subwoofer 7.7 ms, mains 12.1 ms, difference -4.4 ms
  Limits             limiter -1 dBFS, play cap 240 min
Stages at 37.48 Hz:
  crossover_lpf          5.0 ms    14.9 %   peak 5.4 ms
  subsonic_hpf          11.9 ms    35.4 %   peak 21.8 ms
  peq_notches            2.7 ms     8.1 %   peak 2.8 ms
  acoustic_enclosure    14.0 ms    41.5 %   peak 14.4 ms (dominant)
  Hz         level dB  delay ms    cycles  threshold ms
  20            -34.7      38.2      0.76          50.0
  25            -21.0      41.4      1.03          45.0
  31.5          -10.3      39.1      1.23          32.0
  40             -5.3      30.8      1.23          25.0
  50             -6.6       7.5      0.37          20.0
  63             -2.3      15.4      0.97          16.0
  80             -3.2      10.6      0.85          12.0
  100            -6.1       7.7      0.77          10.0
  125           -10.7       5.3      0.66           8.0
  160           -17.6       3.3      0.53           6.0
  200           -24.6       2.1      0.41           4.0
  250           -32.1       1.3      0.32           4.0
Checks:
  [WARN] GROUP_DELAY_AUDIBLE: At 37.48 Hz the subwoofer branch lags by 33.7 ms or 1.26 cycles, 1.26 of the threshold of 26.9 ms. The largest part is the box itself with 14.0 ms. It can be heard on dry, short bass notes.
  [WARN] CROSSOVER_MISMATCH: At 100 Hz the subwoofer arrives 4.4 ms or 0.45 periods before the mains. Transients lose their edge.
  [PASS] PEQ_OK: All notches only cut and have a Q below 8.
  [PASS] SUBSONIC_OK: The subsonic high-pass at 28.5 Hz is at 0.750 of the port tuning.
  [PASS] LIMITS_OK: The limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
Recommendations:
  - Consider a sealed alignment, here with fc 38 Hz and Qtc 0.707. That alone brings the worst ratio from 1.26 to 0.99.
  - Set sub_delay_ms to 0.0 and main_delay_ms to 1.6. Then check level and polarity at the crossover with a measurement, as equal group delay does not make the phases equal.
Assumptions:
  - The thresholds are a rule of thumb. For the bass they are extrapolated from tests at higher frequencies, and music in a room hides more than single clicks do.
  - The box is an ideal high-pass. The room, the port at high level and the inductance of the driver are left out.
  - The ported box has a compliance ratio of 1.414.
  - The delay of a room mode is not included. A cut that matches a mode takes that ringing away.
  - Latency that is the same for all channels is left out.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a filter or a delay, and measure the sum at the crossover afterwards.
exit 0
```

The 6 ms are too much: 1.6 ms do. The other `WARN` is mostly the price of a ported box with a steep high-pass. With
the delay corrected and a BW2 high-pass at the same corner, the worst ratio is 1.025, still just a `WARN`. That is also a trade, as
[BW2 holds the cone less](#the-subsonic-high-pass-and-the-port-tuning). **Never take the high-pass out to improve this number.**

## Presets

| Preset | Setup | Worst ratio | At | Delay there | Largest delay | Subwoofer minus mains | Largest stage | Status |
|---|---|---|---|---|---|---|---|---|
| `sealed-tight-lr4-pass` | Sealed 12 inch subwoofer with an LR4 crossover at 80 Hz and sealed mains | 0.615 | 80 Hz | 7.38 ms | 12.72 ms at 30.18 Hz | -0.58 ms, -0.046 periods | `crossover_lpf` | `PASS` |
| `sealed-bessel-reference-pass` | Sealed low-Q subwoofer with a Bessel crossover, the shortest delay here | 0.514 | 200 Hz | 2.06 ms | 10.58 ms at 20 Hz | -0.35 ms, -0.031 periods | `crossover_lpf` | `PASS` |
| `ported-balanced-lr4-pass` | Ported subwoofer tuned to 32 Hz with a safe subsonic high-pass and delayed mains | 0.849 | 31.5 Hz | 27.18 ms | 33.12 ms at 20 Hz | -1.31 ms, -0.118 periods | `acoustic_enclosure` | `PASS` |
| `ported-narrow-notch-warn` | Ported subwoofer with a very narrow cut on a 45 Hz room mode | 1.067 | 41.17 Hz | 25.98 ms | 33.58 ms at 20 Hz | -1.17 ms, -0.106 periods | `acoustic_enclosure` | `WARN` |
| `ported-stacked-subsonic-warn` | Ported subwoofer with the subsonic high-pass right on the port tuning | 1.245 | 31.75 Hz | 39.55 ms | 42.57 ms at 26.7 Hz | -0.27 ms, -0.025 periods | `subsonic_hpf` | `WARN` |
| `garage-pa-crossover-mismatch-warn` | Garage PA with the subwoofer delayed although it is late already | 0.594 | 80 Hz | 7.13 ms | 10.91 ms at 31.5 Hz | 3.67 ms, 0.367 periods | `crossover_lpf` | `WARN` |
| `ported-lr8-ringing-fail` | Ported subwoofer with an LR8 crossover at 65 Hz and a steep subsonic high-pass | 1.596 | 62.59 Hz | 25.72 ms | 55.59 ms at 22.78 Hz | -0.66 ms, -0.043 periods | `crossover_lpf` | `FAIL` |
| `ported-missing-subsonic-fail` | Ported subwoofer without any subsonic high-pass | 0.674 | 36.68 Hz | 18.56 ms | 22.66 ms at 25 Hz | 0.04 ms, 0.004 periods | `acoustic_enclosure` | `FAIL` |
| `one-note-bass-fail` | LR8, a subsonic high-pass on the tuning and narrow cuts, all stacked on an underdamped port | 2.164 | 57.39 Hz | 38.12 ms | 53.98 ms at 31.29 Hz | 11.41 ms, 0.799 periods | `crossover_lpf` | `FAIL` |

The figures are `worst_ratio_to_threshold`, `worst_freq_hz`, `gd_ms_at_worst`, `peak_gd_ms`, `peak_freq_hz` and `dominant_stage` from `audibility`, and
`delta_tau_g_ms` and `delta_cycles` from `crossover` in the JSON report, rounded to the nearest digit shown. The status comes from:

| Preset | Findings that did not pass |
|---|---|
| `ported-narrow-notch-warn` | `GROUP_DELAY_AUDIBLE` (WARN), `PEQ_NARROW` (WARN) |
| `ported-stacked-subsonic-warn` | `GROUP_DELAY_AUDIBLE` (WARN), `SUBSONIC_STACKED` (WARN) |
| `garage-pa-crossover-mismatch-warn` | `CROSSOVER_MISMATCH` (WARN) |
| `ported-lr8-ringing-fail` | `GROUP_DELAY_EXCESSIVE` (FAIL) |
| `ported-missing-subsonic-fail` | `SUBSONIC_MISSING` (FAIL) |
| `one-note-bass-fail` | `GROUP_DELAY_EXCESSIVE` (FAIL), `CROSSOVER_SPLIT` (FAIL), `PEQ_NARROW` (WARN), `SUBSONIC_STACKED` (WARN) |

`ported-missing-subsonic-fail` has the shortest delay of all ported presets and fails all the same, because nothing protects the driver.

```sh
python3 -m garage_audio.group_delay_advisor --list-presets; echo "exit $?"
```

```text
Presets:
  sealed-tight-lr4-pass              sealed 12 inch subwoofer with an LR4 crossover at 80 Hz and sealed mains
  sealed-bessel-reference-pass       sealed low-Q subwoofer with a Bessel crossover, the shortest delay here
  ported-balanced-lr4-pass           ported subwoofer tuned to 32 Hz with a safe subsonic high-pass and delayed mains
  ported-narrow-notch-warn           ported subwoofer with a very narrow cut on a 45 Hz room mode
  ported-stacked-subsonic-warn       ported subwoofer with the subsonic high-pass right on the port tuning
  garage-pa-crossover-mismatch-warn  garage PA with the subwoofer delayed although it is late already
  ported-lr8-ringing-fail            ported subwoofer with an LR8 crossover at 65 Hz and a steep subsonic high-pass
  ported-missing-subsonic-fail       ported subwoofer without any subsonic high-pass
  one-note-bass-fail                 LR8, a subsonic high-pass on the tuning and narrow cuts, all stacked on an underdamped port
exit 0
```

With `--json`, `--list-presets` prints the values too. Every other option replaces a value of the preset. A value of a preset cannot be taken
away, only replaced; `--subsonic-topology none` switches a high-pass off.

### A cut that is too narrow: WARN

```sh
python3 -m garage_audio.group_delay_advisor --preset ported-narrow-notch-warn; echo "exit $?"
```

```text
Group delay: WARN
  Box                ported, 32 Hz
  Crossover          LR4, 90 Hz
  Subsonic           BW2, 22 Hz
  Notches            1
  Largest delay      33.6 ms or 0.67 cycles at 20 Hz
  Worst for the ear  26.0 ms at 41.17 Hz, 1.07 of the threshold
  Arrival            subwoofer 7.7 ms, mains 8.8 ms, difference -1.2 ms
  Limits             limiter -1 dBFS, play cap 240 min
Stages at 41.17 Hz:
  crossover_lpf          5.8 ms    22.3 %   peak 6.0 ms
  subsonic_hpf           3.5 ms    13.4 %   peak 11.1 ms
  peq_notches            6.3 ms    24.1 %   peak 6.3 ms
  acoustic_enclosure    10.5 ms    40.2 %   peak 17.3 ms (dominant)
  Hz         level dB  delay ms    cycles  threshold ms
  20            -21.2      33.6      0.67          50.0
  25            -12.7      32.1      0.80          45.0
  31.5           -6.5      28.5      0.90          32.0
  40             -3.9      26.1      1.05          25.0
  50             -3.1      20.0      1.00          20.0
  63             -2.5      12.2      0.77          16.0
  80             -4.5       9.0      0.72          12.0
  100            -8.2       6.5      0.65          10.0
  125           -13.5       4.4      0.55           8.0
  160           -20.9       2.7      0.43           6.0
  200           -28.1       1.7      0.33           4.0
  250           -35.7       1.0      0.26           4.0
Checks:
  [WARN] GROUP_DELAY_AUDIBLE: At 41.17 Hz the subwoofer branch lags by 26.0 ms or 1.07 cycles, 1.07 of the threshold of 24.4 ms. The largest part is the box itself with 10.5 ms. It can be heard on dry, short bass notes.
  [PASS] CROSSOVER_ALIGNED: At 90 Hz the subwoofer arrives 1.2 ms or 0.11 periods before the mains.
  [WARN] PEQ_NARROW: Very narrow notches at 45 Hz (Q 10). If one misses its room mode, which moves with the temperature, only its own ringing beside the cut is left.
  [PASS] SUBSONIC_OK: The subsonic high-pass at 22 Hz is at 0.688 of the port tuning.
  [PASS] LIMITS_OK: The limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
Not judged:
  - negative group delay: -32.4 ms at 45 Hz, inside a cut. It makes up for the ringing of a room mode there, which is not known here.
Recommendations:
  - Widen the notches of Q 8 and above to Q 6 or less, if the measured mode allows it. That alone brings the worst ratio from 1.07 to 0.99.
  - Consider a sealed alignment, here with fc 32 Hz and Qtc 0.707. That alone brings the worst ratio from 1.07 to 0.85.
  - Widen them to Q 6 or less, unless a decay measurement shows that a mode is this narrow.
Assumptions:
  - The thresholds are a rule of thumb. For the bass they are extrapolated from tests at higher frequencies, and music in a room hides more than single clicks do.
  - The box is an ideal high-pass. The room, the port at high level and the inductance of the driver are left out.
  - The ported box has a compliance ratio of 1.414.
  - The delay of a room mode is not included. A cut that matches a mode takes that ringing away.
  - Latency that is the same for all channels is left out.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a filter or a delay, and measure the sum at the crossover afterwards.
exit 0
```

### The same cut, wider: PASS

`--peq` takes frequency, Q and gain. It can be repeated, and together the cuts replace those of the preset:

```sh
python3 -m garage_audio.group_delay_advisor --preset ported-narrow-notch-warn --peq 45:4:-6; echo "exit $?"
```

```text
Group delay: PASS
  Box                ported, 32 Hz
  Crossover          LR4, 90 Hz
  Subsonic           BW2, 22 Hz
  Notches            1
  Largest delay      34.2 ms or 0.68 cycles at 20 Hz
  Worst for the ear  27.0 ms at 35.38 Hz, 0.95 of the threshold
  Arrival            subwoofer 7.8 ms, mains 8.8 ms, difference -1.0 ms
  Limits             limiter -1 dBFS, play cap 240 min
Stages at 35.38 Hz:
  crossover_lpf          5.6 ms    20.9 %   peak 6.0 ms
  subsonic_hpf           4.8 ms    17.7 %   peak 11.1 ms
  peq_notches            2.9 ms    10.9 %   peak 2.9 ms
  acoustic_enclosure    13.6 ms    50.5 %   peak 17.3 ms (dominant)
  Hz         level dB  delay ms    cycles  threshold ms
  20            -21.3      34.2      0.68          50.0
  25            -13.0      32.9      0.82          45.0
  31.5           -7.1      29.6      0.93          32.0
  40             -6.1      19.9      0.80          25.0
  50             -5.4      13.6      0.68          20.0
  63             -3.1      12.8      0.81          16.0
  80             -4.7       9.3      0.74          12.0
  100            -8.3       6.7      0.67          10.0
  125           -13.6       4.5      0.56           8.0
  160           -20.9       2.7      0.44           6.0
  200           -28.1       1.7      0.34           4.0
  250           -35.7       1.1      0.26           4.0
Checks:
  [PASS] GROUP_DELAY_OK: At 35.38 Hz the subwoofer branch lags by 27.0 ms or 0.95 cycles, 0.95 of the threshold of 28.6 ms.
  [PASS] CROSSOVER_ALIGNED: At 90 Hz the subwoofer arrives 1.0 ms or 0.09 periods before the mains.
  [PASS] PEQ_OK: All notches only cut and have a Q below 8.
  [PASS] SUBSONIC_OK: The subsonic high-pass at 22 Hz is at 0.688 of the port tuning.
  [PASS] LIMITS_OK: The limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
Not judged:
  - negative group delay: -2.5 ms at 45 Hz, inside a cut. It makes up for the ringing of a room mode there, which is not known here.
Assumptions:
  - The thresholds are a rule of thumb. For the bass they are extrapolated from tests at higher frequencies, and music in a room hides more than single clicks do.
  - The box is an ideal high-pass. The room, the port at high level and the inductance of the driver are left out.
  - The ported box has a compliance ratio of 1.414.
  - The delay of a room mode is not included. A cut that matches a mode takes that ringing away.
  - Latency that is the same for all channels is left out.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a filter or a delay, and measure the sum at the crossover afterwards.
exit 0
```

### One-note bass: FAIL

Everything at once: LR8 at 70 Hz, a subsonic high-pass right on the tuning, two narrow cuts and a driver with a weak motor in a ported box:

```sh
python3 -m garage_audio.group_delay_advisor --preset one-note-bass-fail; echo "exit $?"
```

```text
Group delay: FAIL
  Box                ported, 38 Hz
  Crossover          LR8, 70 Hz
  Subsonic           LR4, 38 Hz
  Notches            2
  Largest delay      54.0 ms or 1.69 cycles at 31.29 Hz
  Worst for the ear  38.1 ms at 57.39 Hz, 2.17 of the threshold
  Arrival            subwoofer 28.2 ms, mains 16.8 ms, difference 11.4 ms
  Limits             limiter -1 dBFS, play cap 240 min
Stages at 57.39 Hz:
  crossover_lpf         17.5 ms    45.8 %   peak 17.8 ms (dominant)
  subsonic_hpf           6.3 ms    16.4 %   peak 14.3 ms
  peq_notches            6.1 ms    15.9 %   peak 14.5 ms
  acoustic_enclosure     8.3 ms    21.9 %   peak 20.5 ms
  Hz         level dB  delay ms    cycles  threshold ms
  20            -41.8      47.8      0.96          50.0
  25            -28.1      49.5      1.24          45.0
  31.5          -19.1      53.9      1.70          32.0
  40             -9.0      42.3      1.69          25.0
  50             -7.1      26.6      1.33          20.0
  63             -1.5      33.3      2.10          16.0
  80             -9.1      21.4      1.71          12.0
  100           -23.1      12.0      1.20          10.0
  125           -38.9       6.8      0.85           8.0
  160           -56.5       3.8      0.61           6.0
  200           -72.3       2.3      0.47           4.0
  250           -88.1       1.5      0.36           4.0
Checks:
  [FAIL] GROUP_DELAY_EXCESSIVE: At 57.39 Hz the subwoofer branch lags by 38.1 ms or 2.19 cycles, 2.17 of the threshold of 17.6 ms. The largest part is the crossover low-pass with 17.5 ms. The bass rings and trails behind.
  [FAIL] CROSSOVER_SPLIT: At 70 Hz the subwoofer arrives 11.4 ms or 0.80 periods after the mains. Kick drums lose their attack.
  [WARN] PEQ_NARROW: Very narrow notches at 34 Hz (Q 12), 52 Hz (Q 10). If one misses its room mode, which moves with the temperature, only its own ringing beside the cut is left.
  [WARN] SUBSONIC_STACKED: The subsonic high-pass at 38 Hz is at 1.000 of the port tuning, above 0.95. Its delay is stacked onto that of the port, and it takes away the bass that the port is there for.
  [PASS] LIMITS_OK: The limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
Not judged:
  - negative group delay: -83.0 ms at 34 Hz, inside a cut. It makes up for the ringing of a room mode there, which is not known here.
  - main_fc_hz: not given, so the mains are taken as flat down to the lowest bass.
Recommendations:
  - Use LR4 instead of LR8 for the crossover. That alone brings the worst ratio from 2.17 to 1.60.
  - Widen the notches of Q 8 and above to Q 6 or less, if the measured mode allows it. That alone brings the worst ratio from 2.17 to 2.12.
  - Move the subsonic high-pass down to 28.5 Hz, 0.75 of the port tuning. That alone brings the worst ratio from 2.17 to 2.07.
  - Consider a sealed alignment, here with fc 38 Hz and Qtc 0.707. That alone brings the worst ratio from 2.17 to 1.87.
  - Set sub_delay_ms to 0.0 and main_delay_ms to 11.4. Then check level and polarity at the crossover with a measurement, as equal group delay does not make the phases equal.
  - Widen them to Q 6 or less, unless a decay measurement shows that a mode is this narrow.
Assumptions:
  - The thresholds are a rule of thumb. For the bass they are extrapolated from tests at higher frequencies, and music in a room hides more than single clicks do.
  - The box is an ideal high-pass. The room, the port at high level and the inductance of the driver are left out.
  - The ported box has a compliance ratio of 1.414.
  - The delay of a room mode is not included. A cut that matches a mode takes that ringing away.
  - Latency that is the same for all channels is left out.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a filter or a delay, and measure the sum at the crossover afterwards.
exit 1
```

Each change in the recommendations is calculated on its own. None is enough here, so the setup has to change in several places. The first is the
crossover: LR4 costs far less than LR8.

### JSON

`--json` prints the whole [report](#report). This shows its key figures and one stage:

```sh
python3 -m garage_audio.group_delay_advisor --preset ported-stacked-subsonic-warn --json | python3 -c 'import json, sys; report = json.load(sys.stdin); heard = report["audibility"]; print(json.dumps({**{key: report[key] for key in ("status", "applied", "live_sound_changed", "recommended_subsonic_hz")}, "audibility": {key: heard[key] for key in ("worst_freq_hz", "gd_ms_at_worst", "threshold_ms_at_worst", "worst_ratio_to_threshold", "dominant_stage")}, "subsonic_stage": heard["stages"][1], "delta_tau_g_ms": report["crossover"]["delta_tau_g_ms"], "warnings": report["warnings"]}, indent=2))'
```

```json
{
  "status": "WARN",
  "applied": false,
  "live_sound_changed": false,
  "recommended_subsonic_hz": 24.0,
  "audibility": {
    "worst_freq_hz": 31.748021,
    "gd_ms_at_worst": 39.551737,
    "threshold_ms_at_worst": 31.770189,
    "worst_ratio_to_threshold": 1.244932,
    "dominant_stage": "subsonic_hpf"
  },
  "subsonic_stage": {
    "stage": "subsonic_hpf",
    "group_delay_ms": 18.476904,
    "share_percent": 46.715785,
    "peak_ms": 20.01866,
    "peak_freq_hz": 28.284271
  },
  "delta_tau_g_ms": -0.274388,
  "warnings": [
    "At 31.75 Hz the subwoofer branch lags by 39.6 ms or 1.26 cycles, 1.25 of the threshold of 31.8 ms. The largest part is the subsonic high-pass with 18.5 ms. It can be heard on dry, short bass notes.",
    "The subsonic high-pass at 31 Hz is at 0.969 of the port tuning, above 0.95. Its delay is stacked onto that of the port, and it takes away the bass that the port is there for."
  ]
}
```

### A refused value

```sh
python3 -m garage_audio.group_delay_advisor --preset sealed-tight-lr4-pass --peq 45:4:3; echo "exit $?"
```

```text
error: peq_notches[0].gain_db: must not be above 0 dB, notches may only cut
exit 2
```

With `--json`, the refusal is also printed as an object with `code` and `message` on stdout. A wrong option is not: it only prints the line on
stderr.

### From Python

```python
from garage_audio.group_delay_advisor import audit_group_delay

report = audit_group_delay(enclosure_type='sealed', enclosure_hz=45, qtc=0.8, crossover_hz=80, main_fc_hz=60,
                           peq_notches=[{'freq_hz': 38, 'q': 4, 'gain_db': -5}])
print(report.status, round(report.audibility.worst_ratio_to_threshold, 2), report.audibility.dominant_stage)
print(round(report.crossover.delta_tau_g_ms, 1), 'ms at the crossover')
```

```text
PASS 0.67 crossover_lpf
-0.3 ms at the crossover
```

An invalid value raises `GroupDelayAdvisorError`, a `ValueError` with `code` and `message`. The parts can be used on their own:

| Function | Result |
|---|---|
| `audit_group_delay(preset=None, **values)` | The `GroupDelayReport`; `to_dict()` is the JSON report |
| `lowpass_biquad(freq_hz, q)`, `highpass_biquad(freq_hz, q)`, `peaking_biquad(freq_hz, q, gain_db)` | Coefficients of one filter; a boost is refused |
| `crossover_biquads(topology, kind, freq_hz)` | All biquads of a `lowpass` or `highpass` |
| `biquad_h(coefficients, freq_hz)` | The complex response of one biquad |
| `biquad_response(coefficients, freq_hz)`, `cascade_response(biquads, freq_hz)` | Level, phase and group delay |
| `sealed_response(freq_hz, fc_hz, qtc)`, `ported_response(freq_hz, fb_hz, fs_hz, ql, qts)` | The same for a box |
| `audibility_threshold_ms(freq_hz)` | The threshold, 20 to 250 Hz |
| `alignment_delays_ms(minimum_phase_delta_ms, sub_delay_ms, main_delay_ms)` | Delays that let both arrive together |
| `recommended_subsonic_hz(fb_hz)` | 0.75 of the port tuning |
| `assert_cut_only(peq_notches)` | The checked cuts, or an error if one could boost |
| `list_presets()` | The values of all presets |

The filter functions also take a `sample_rate_hz`, 48000 by default.

## Options

`--enclosure-type` and `--enclosure-hz` are required, from the options or a preset. The Python names are the same with underscores, except
`sample_rate_hz` and `peq_notches`.

| Option | Range | Meaning |
|---|---|---|
| `--preset` | [see above](#presets) | Start from these values |
| `--enclosure-type` | `sealed`, `ported` | The box of the subwoofer |
| `--enclosure-hz` | 10 to 150 Hz | Resonance `fc` of a sealed box, or tuning `fb` of a ported one |
| `--qtc` | 0.3 to 2, default 0.707 | Total Q of a sealed box |
| `--ql` | 1 to 100, default 7 | Leakage Q of a ported box |
| `--fs-hz` | 10 to 150 Hz, default: the tuning | Resonance of the driver in a ported box |
| `--qts` | 0.1 to 1.5, default 0.38 | Q of the driver in a ported box |
| `--crossover-topology` | `LR2`, `LR4`, `LR8`, `BW2`, `BW4`, `BS2`, `BS4`, `none`, default `LR4` | Linkwitz-Riley, Butterworth or Bessel, with its order |
| `--crossover-hz` | 30 to 250 Hz, default 80 | Crossover frequency |
| `--subsonic-topology` | `none`, `BW2`, `BW4`, `LR4`, default `none` | The subsonic high-pass. Needs `--subsonic-hz` |
| `--subsonic-hz` | 5 to 120 Hz, below the crossover | Its corner |
| `--peq` | `FREQ:Q:GAIN_DB`: 20 to 250 Hz, 0.3 to 20, -24 to 0 dB | A cut in the subwoofer branch, up to 16 |
| `--sub-delay-ms`, `--main-delay-ms` | 0 to 100 ms, default 0 | Alignment delays |
| `--main-fc-hz` | 20 to 250 Hz, default: flat | Resonance of sealed mains |
| `--main-qtc` | 0.3 to 2, default 0.707 | Total Q of sealed mains |
| `--limiter-dbfs` | -12.0 to -0.1 dBFS, default -1 | Limiter ceiling |
| `--play-cap-min` | Above 0, up to 240 min, default 240 | Play cap |
| `--sample-rate` | 8000 to 384000 Hz, default 48000 | Sample rate of the filters |
| `--json` | | Print JSON |
| `--list-presets` | | Print the presets and exit |

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL` |
| 2 | Invalid value or wrong option, with one `error:` line on stderr |
| 141 | The reader of the output left early, as with `head`. It says nothing about the setup |

## Why stacked filters sound slow

### Delays add up

Group delay is the negative slope of the phase: how much later than the input the envelope of a tone at this frequency comes out.

```text
tau_g(f) = -d(phase) / d(2 pi f)
total    = crossover low-pass + subsonic high-pass + notches + box
```

In a chain the phases add up, and so do the delays. It does not matter whether a stage is a filter in the DSP or the air in a port. This is
`ported-stacked-subsonic-warn` at its worst frequency, 31.75 Hz, where the threshold is 31.8 ms:

| Stage | Group delay |
|---|---|
| LR4 low-pass at 90 Hz | 5.5 ms |
| BW4 subsonic high-pass at 31 Hz | 18.5 ms |
| Ported box tuned to 32 Hz | 15.5 ms |
| **Together** | **39.6 ms** |

Each is well below the threshold, and so are the filters without the box. Together they are above it. A steady tone hides this. A short note does
not: its lowest part starts late and stops late. If that happens around the same frequency for every note, the tail of each note has the same
pitch, and that is **one-note bass**. (A room mode does the same, see [below](#notches-early-in-the-middle-late-beside-it).)

The delay of a filter goes with its order and with one over its corner. These are the low-pass and high-pass alike, at their corner:

| Topology | At 60 Hz | At 80 Hz | At 100 Hz |
|---|---|---|---|
| `LR2` | 2.65 ms | 1.99 ms | 1.59 ms |
| `LR4` | 7.50 ms | 5.63 ms | 4.50 ms |
| `LR8` | 19.61 ms | 14.70 ms | 11.76 ms |
| `BW2` | 3.75 ms | 2.81 ms | 2.25 ms |
| `BW4` | 9.80 ms | 7.35 ms | 5.88 ms |
| `BS2` | 2.92 ms | 2.19 ms | 1.75 ms |
| `BS4` | 5.51 ms | 4.13 ms | 3.30 ms |

At 80 Hz, LR8 costs 9.1 ms more than LR4 and buys a steeper slope that a subwoofer under normal mains rarely needs. Bessel (`BS2`, `BS4`) is the
shortest for its order beside LR2, but its two bands do not sum flat.

The box is a high-pass as well: a sealed one of second order, a ported one of fourth order. Both lag most around their resonance. That is why a
ported box starts with less room for filters.

### The threshold

| Hz | 20 | 25 | 31.5 | 40 | 50 | 63 | 80 | 100 | 125 | 160 | 200 | 250 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ms | 50 | 45 | 32 | 25 | 20 | 16 | 12 | 10 | 8 | 6 | 4 | 4 |

Between them it is linear over the logarithm of the frequency. This is about one cycle of the tone. It is a rule of thumb in the tradition of Blauert and
Laws, and for the bass it is [extrapolated](#model--physics-limits).

The advisor looks for the largest ratio of delay to threshold from 20 to 250 Hz. The curve in the report has 1/6 octaves, the corner frequencies
and the peaks that a finer scan finds in between. Alignment delays are not counted: they move everything alike and ring nowhere.

### Notches: early in the middle, late beside it

A cut has a **negative** group delay at its centre. That is no time travel: the envelope changes shape because the filter
takes away what is steady. Beside the centre, on both skirts, the delay is **positive**. For a cut of gain `G` at `f0`:

```text
tau_g(f0) = 2 Q (A - 1/A) / (2 pi f0)        A = 10^(G / 40), so below 0 for a cut
```

Both grow with Q. This is a cut of 6 dB at 45 Hz in the ported preset `ported-balanced-lr4-pass`:

| Q | In the middle | On the lower skirt | On the upper skirt | Worst ratio | Status |
|---|---|---|---|---|---|
| 2 | -10.0 ms | +1.9 ms at 29.3 Hz | +0.8 ms at 69.1 Hz | 0.899 | `PASS` |
| 4 | -19.9 ms | +2.9 ms at 36.1 Hz | +1.9 ms at 56.0 Hz | 0.943 | `PASS` |
| 6 | -29.9 ms | +4.0 ms at 38.9 Hz | +3.0 ms at 52.1 Hz | 0.981 | `PASS` |
| 8 | -39.9 ms | +5.1 ms at 40.3 Hz | +4.1 ms at 50.2 Hz | 1.025 | `WARN` |
| 10 | -49.8 ms | +6.3 ms at 41.2 Hz | +5.2 ms at 49.1 Hz | 1.067 | `WARN` |
| 12 | -59.8 ms | +7.4 ms at 41.8 Hz | +6.4 ms at 48.4 Hz | 1.112 | `WARN` |

- **On a room mode of the same frequency and width, a cut helps.** The mode is a peak with a positive delay at its centre, and the cut takes away
  level and ringing together. The advisor does not know the mode, so it does not count this. It lists the negative delay under
  `Not judged`.
- **If it misses, the lag of the skirts stays** and the mode still rings. A very narrow cut misses easily, because modes move with the
  temperature and with the open garage door. From a Q of 8 up the advisor warns.
- **Several narrow cuts next to each other** add up between them. One wider cut is often better.
- **A dip is no reason for a filter.** Never fill it with a boost; every gain above 0 dB is refused here.

Look at the decay before and after a cut with [room decay](room-decay.md).

### The subsonic high-pass and the port tuning

Below `fb` the port no longer holds the cone, so a ported box **always** needs a subsonic high-pass. But the high-pass lags most around and just below its own corner. If
that is on the port tuning, both peaks of delay meet.

| Corner / `fb` | Status | Why |
|---|---|---|
| None | `FAIL` | Nothing holds the cone below the tuning |
| Below 0.55 | `FAIL` | Too low to hold it |
| 0.55 to 0.95 | `PASS` | 0.75 is recommended |
| Above 0.95 | `WARN` | Its delay is stacked onto that of the port, and it takes usable bass away |

This is `ported-balanced-lr4-pass`, tuned to 32 Hz, with other high-passes. The ratio is that of the whole branch, and the status that of the
whole report:

| Corner | / `fb` | BW2: lag at 32 Hz | BW2: worst ratio | BW4: lag at 32 Hz | BW4: worst ratio |
|---|---|---|---|---|---|
| 17 Hz | 0.531 | 4.4 ms | 0.805 `FAIL` | 8.0 ms | 0.966 `FAIL` |
| 20 Hz | 0.625 | 5.3 ms | 0.833 `PASS` | 10.2 ms | 1.029 `WARN` |
| 24 Hz | 0.750 | 6.3 ms | 0.863 `PASS` | 13.7 ms | 1.107 `WARN` |
| 28 Hz | 0.875 | 6.9 ms | 0.883 `PASS` | 17.0 ms | 1.211 `WARN` |
| 31 Hz | 0.969 | 7.0 ms | 0.891 `WARN` | 18.3 ms | 1.245 `WARN` |

**BW4 protects better and lags more.** Below its corner it falls by 24 dB per octave instead of 12. The advisor recommends BW4 if there is none, and
accepts BW2 as sound for the ear. Whether BW2 is enough for your driver and level is a question of excursion: check it with the
[driver excursion advisor](driver-excursion-advisor.md). If in doubt, take the protection and live with the `WARN`.

### Subwoofer against mains

At the crossover both play the same note. The advisor compares their group delays there, with the alignment delays:

```text
difference = (subwoofer branch + sub_delay_ms) - (main high-pass + main box + main_delay_ms)
```

The low-pass and high-pass of LR and BW crossovers of one order lag alike, so the difference comes from the boxes, the subsonic high-pass, the cuts and the
alignment delays.

| Difference | Status | At 80 Hz |
|---|---|---|
| Up to 1/4 period | `PASS` | Up to 3.1 ms |
| Above 1/4 period | `WARN` | Above 3.1 ms |
| Above 1/2 period | `FAIL` | Above 6.3 ms |

These limits are a convention of this advisor. **A late subwoofer cannot be made earlier.** Shorten a delay that it has, then delay the mains;
the recommendation does it in this order. `garage-pa-crossover-mismatch-warn` is this case: 2.5 ms on a subwoofer that is late already.

**The path through the air is not included.** 1 m is about 2.9 ms. If the subwoofer is 1 m farther away than the mains, add 2.9 ms to the
`main_delay_ms` that is recommended. The [crossover advisor](crossover-advisor.md#subwoofer-delay) calculates this from distances. Then measure
level and polarity at the crossover: equal group delay does not make the phases equal.

### Judgements

| Check | `PASS` | `WARN` | `FAIL` |
|---|---|---|---|
| Worst ratio to the threshold | Up to 1 | Above 1 | Above 1.5 |
| Difference at the crossover | Up to 1/4 period | Above 1/4 period | Above 1/2 period |
| Q of the cuts | Below 8 | 8 and above | |
| Subsonic high-pass, ported | 0.55 to 0.95 of `fb` | Above 0.95 | Below 0.55, or none |

The worst one is the status of the report. Without a crossover, the arrival is reported but not judged.

## Safety invariants

The advisor refuses what is outside of these limits, with exit status 2. The missing high-pass is a `FAIL` with exit status 1.

| Rule | Limit |
|---|---|
| **Cuts only** | Every PEQ gain is 0 dB or less. `assert_cut_only()` refuses a boost, however small, with the code `unsafe_filter` |
| **A ported box has a subsonic high-pass** | None, or one below 0.55 of `fb`, always fails, however short the delay is |
| **No negative delays** | `sub_delay_ms` and `main_delay_ms` are from 0 to 100 ms, also in recommendations |
| **Limiter** | -12.0 to -0.1 dBFS |
| **4-hour play cap** | At most 240 min |

- **A shorter delay never justifies less protection.** The advisor adds the high-pass and tells you what that costs. It never recommends to take it out.
- **Limiter and play cap are only checked as numbers.** The advisor sets no limiter and stops no music. Staying below the cap does not make a
  level safe for the ears: see the [hearing safety advisor](hearing-safety-advisor.md).
- **Turn the volume down before you change a filter or a delay.** Then raise it slowly.

These are rules of the whole project: see [safety invariants](guides/safety-invariants.md).

## Report

| Field | Content |
|---|---|
| `status`, `ok` | The worst finding; `ok` is false only for `FAIL` |
| `preset`, `inputs` | The values used. Given again, `inputs` lead to the same judgement |
| `audibility` | `peak_*`, the largest delay; `worst_*`, the largest ratio; `lowest_*`, the smallest delay; `dominant_stage` and `stages` |
| `audibility.stages` | Delay, `share_percent` and peak of each stage. The share is negative for a stage that takes delay away |
| `crossover` | Both arrivals with and without alignment delays, the difference in ms and periods, and the recommended delays |
| `recommended_subsonic_hz` | 0.75 of the tuning, or `null` for a sealed box |
| `curve` | Level, phase, group delay, threshold and each stage from 20 to 250 Hz |
| `findings` | `code`, `category`, `severity`, `message` and `recommendations` of each check |
| `recommendations`, `warnings`, `violations` | The same as lists of texts, the failures first in `recommendations` |
| `not_judged` | What was not given, has no effect or is outside of the model. **It never counts as passed** |
| `assumptions`, `safety_note` | What the model takes for granted |

## Model & Physics Limits

**Everything is minimum phase here.** The filters are IIR biquads, calculated exactly as a DSP runs them. The box is an ideal analog high-pass.
For such parts the phase follows from the level. FIR filters, all-passes, the inductance of the voice coil, a filter in the amplifier and
the latency of the DSP are not included. State a plate amplifier's own low-pass or subsonic filter as if it were yours, or the sum is too low.

**A real garage is not minimum phase everywhere.** Concrete floor, walls and a metal door reflect the bass almost fully. Where reflections are as strong as the
direct sound, they cancel, and the phase turns in a way that no equalizer can undo. Corners and boundaries shift the phase, and each seat has its own. A mode at
40 Hz can ring for several hundred ms, much longer than anything calculated here. So a `PASS` does not mean that the bass in your garage is dry, and a cut
helps with a mode only where the room behaves as minimum phase. The [phase advisor](phase-advisor.md#measured-dips) tells such dips apart.

**Small signals only.** At high level the port compresses and makes noise, the voice coil heats up, and the suspension and the motor are no longer linear. Tuning, Q and
delay then move away from the stated values. The model knows neither level nor excursion, and a `PASS` says nothing about either.

**The threshold is extrapolated.** Blauert and Laws tested short clicks from 500 Hz up. There is no such agreed curve for 20 to 250 Hz; the values
here continue the idea of about one cycle. Music in a room hides more than single clicks do, and some listeners hear less or more. Read 1.05 and 0.95 as the
same result. A clearly lower ratio is better, but nobody can promise that you will hear it.

**The ported box has a fixed compliance ratio.** The model is a vented box of fourth order after Small, with `alpha = Vas / Vb = 1.414`, that of a
lossless B4 alignment. A larger or smaller box has another `alpha`, so its response and delay around the tuning differ, even with correct `fs_hz`,
`fb`, `ql` and `qts`. Passive radiators, band-pass boxes and horns are not covered.

**The mains are sealed or flat.** Ported mains lag more around their tuning than is calculated. Without `--main-fc-hz` they are taken as flat, which makes
the subwoofer look later than it is.

**Group delay at one frequency is not the whole sum.** A small difference at the crossover does not prove a flat sum: polarity, level and phase count too.
Check it with a measurement at the listening position, as in the [measurement workflow](measurement-workflow.md).

**Below 20 Hz nothing is judged**, as no threshold is known there. A tuning or corner below 20 Hz is listed under `Not judged`.

**Read-only, always.** The advisor has no option to apply, load or play anything. All it does is print.
