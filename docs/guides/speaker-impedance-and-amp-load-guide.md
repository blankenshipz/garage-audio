# Speaker impedance, wiring and amplifier load

Four 8 ohm speakers in the garage, one amplifier channel, one spool of wire. Wired one way, they are an easy 8 ohm load. Wired the other way, the same four
speakers are 2 ohm and can destroy the output stage. This guide shows how to wire several speakers to one channel, what bridged-mono does to the minimum load,
why the dip below the label matters, and how much bass control a long thin cable costs. A small script checks your numbers first.

> **The one rule: the lowest impedance of the whole load must not be below the minimum of the amplifier, in the mode in which it runs.** In bridged-mono, that
> minimum is twice the one per channel.

> **Switch the amplifier off and unplug it before you touch a speaker wire.**

> **Status:** the presets of the script are **illustrative values** and not products. The script judges what you type in. It measures, plays and applies nothing.
> If the manual of your amplifier is stricter than this page, the manual is right.

| You want to | Go to |
|---|---|
| Get a first answer from the script | [Quick start](#quick-start) |
| Look up a wiring | [Wiring topologies](#wiring-topologies) |
| Connect two or four speakers to one channel | [The 4 ohm shop pair](#the-4-ohm-shop-pair), [Four speakers](#four-speakers-safe-or-amp-killer) |
| Run a subwoofer on a bridged amplifier | [The bridged-mono trap](#the-bridged-mono-trap) |
| Know what a data sheet dip changes | [The dip and the tight margin](#the-dip-and-the-tight-margin) |
| Choose the wire for a long run | [Long cable runs and damping](#long-cable-runs-and-damping) |
| Put different speakers in series | [Different speakers in series](#different-speakers-in-series) |
| Set the limiter, the EQ and the play cap | [DSP safety](#dsp-safety) |
| See all presets, options and JSON | [The ten presets](#the-ten-presets), [Your own speakers](#your-own-speakers), [JSON for scripts](#json-for-scripts) |
| Know what a `PASS` does not tell you | [Verifier Limits](#verifier-limits) |

| File | What it is |
|---|---|
| [`verify_amp_load.py`](../../examples/impedance-load/verify_amp_load.py) | The verifier. Standard library only, read-only, no network |
| [`test_amp_load.py`](../../examples/impedance-load/test_amp_load.py) | Its tests |
| [Amplifier matching and speaker load](amp-matching-and-speaker-load.md) | The related guide: how many watts, clipping, heat, and which kind of amplifier. Read it before you **buy**; read this page before you **wire** |

## The short version

1. **Parallel lowers the impedance, series raises it.** Two 8 ohm speakers in parallel are 4 ohm, four are 2 ohm.
2. **Count the dip, not the label.** Without a data sheet value, the lowest impedance counts as 0.8 times the nominal one: 6.4 ohm for an "8 ohm" speaker.
3. **Four 8 ohm speakers on one channel: two strings of two.** That is 8 ohm again.
4. **Bridged-mono doubles the minimum.** An amplifier for 4 ohm per channel needs 8 ohm or more when it is bridged.
5. **Put only identical speakers in series.**
6. **Short and thick wire**, above all for a low load.
7. **A limiter does not repair a wrong load.** Neither does the resistance of the cable, or a protection circuit.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. The lines after `$` are commands. Everything below them is what the command
prints, without changes. Where only a part is of interest, `sed`, `grep` or `tail` in the command cuts it out.

Without options, the script checks two 8 ohm speakers in parallel on an amplifier that is stable at 2 ohm:

```console
$ python3 examples/impedance-load/verify_amp_load.py; echo "exit status: $?"
Amplifier load

Preset: pair-8ohm-parallel-shop
  Two 8 ohm shop speakers in parallel, 4 ohm, on a 2-ohm-stable amplifier
  The preset values are ILLUSTRATIVE and not products. Replace them with your own.

1. Load on the amplifier: PASS
  Speakers          2 x 8 ohm, parallel
  Z_nom             4.00 ohm
  Z_min             3.20 ohm (assumed dip to 80% of nominal)
  Amplifier         stereo, 2 ohm per channel in stereo; fails below 2 ohm, warns below 2.3 ohm
  [PASS] LOAD_OK: The load never drops below 3.20 ohm, which is enough for the 2 ohm minimum of the
    amplifier.

2. Speakers in series: PASS
  [PASS] SERIES_MATCH_OK: No speakers are in series.

3. Speaker cable: PASS
  Resistance        wire 0.079 ohm, amplifier 0.080 ohm
  Loss              0.17 dB (warns above 0.5 dB)
  Damping factor    25.1 (warns below 20)
  [PASS] CABLE_OK: 25 ft of 12 AWG (0.079 ohm there and back) lose 0.17 dB and leave a damping
    factor of 25.1.

4. Power per speaker: PASS
  Amplifier         100 W into this load
  Each speaker      50.0 W of 60 W RMS
  [PASS] POWER_OK: A speaker can get 50.0 W, 0.83 times its rating of 60 W RMS.

5. Limiter, EQ and play cap: PASS
  [PASS] LIMITER_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS.
  [PASS] EQ_CUT_ONLY_OK: The EQ gain of 0 dB is no boost.
  [PASS] PLAY_CAP_OK: 240 min of play are within 1 to 240 min.

Recommendations:
  - None. The load can stay as it is.

Read-only: nothing was played or changed. These are planning figures from stated values; if the
manual of the amplifier is stricter, the manual is right. Switch the amplifier off and unplug it
before you change any wiring.

STATUS: PASS
exit status: 0
```

There are five checks. The worst finding decides the status:

| Status | Meaning | Exit status |
|---|---|---|
| `PASS` | Nothing to complain about in what you stated | 0 |
| `WARN` | It works, but with little reserve, or with a loss of quality | **0** |
| `FAIL` | The amplifier or a speaker is at risk, or a safety limit is broken | 1 |
| None, one line `error:` | Invalid input; nothing was judged | 2 |

**A `WARN` exits with 0**, so a script that has to notice it must read `status` in the [JSON](#json-for-scripts).

### The thresholds

| Check | `PASS` | `WARN` | `FAIL` |
|---|---|---|---|
| Load on the amplifier | Z_min at 1.15 times the minimum or more | Z_min from 1 to below 1.15 times the minimum | Z_min or Z_nom below the minimum |
| Speakers in series | Same nominal impedance within every string, or no string | Different ones in one string | Never |
| Speaker cable | Loss up to 0.5 dB **and** damping factor 20 or more | Either one is worse | Never |
| Power per speaker | 0.5 to 1.5 times the RMS rating | Below 0.5 or above 1.5 times | Above 4 times |
| Limiter ceiling | -12.0 to -0.1 dBFS | | Outside |
| Highest EQ gain | -12 to 0 dB | Below -12 dB | Above 0 dB |
| Play cap | 1 to 240 min | | Outside |

- **Z_nom** is the impedance of the whole network from the nominal values, **Z_min** the same from the lowest ones.
- **The minimum** is `--amp-min-ohm` in stereo and twice that in bridged-mono.
- A value exactly on a limit is on the better side.

## Wiring topologies

"One channel" means one pair of amplifier terminals. The script judges one such output at a time, so run it once for each.

```text
parallel    Z = 1 / (1/Z1 + 1/Z2 + ...)            equal speakers: Z / number
series      Z = Z1 + Z2 + ...                      equal speakers: Z x number
series-parallel: add up each string, then put the strings in parallel
                                                   equal speakers: Z x speakers per string / strings
```

Four speakers as two strings of two. Follow the path of the current: it goes through two speakers, never through one and never through four.

```text
AMP (+) ----+---- (+) A (-) ---- (+) B (-) ----+
            |                                  |
            +---- (+) C (-) ---- (+) D (-) ----+
                                               |
AMP (-) ---------------------------------------+
```

The load check for equal speakers in stereo, with the assumed dip to 0.8 times the nominal impedance:

| Speakers on one channel | `--topology` | Z_nom | Z_min | Amplifier for 4 ohm | Amplifier for 2 ohm |
|---|---|---|---|---|---|
| 1 x 8 ohm | `single` | 8.00 ohm | 6.40 ohm | PASS | PASS |
| 1 x 6 ohm | `single` | 6.00 ohm | 4.80 ohm | PASS | PASS |
| 1 x 4 ohm | `single` | 4.00 ohm | 3.20 ohm | **FAIL** | PASS |
| 2 x 8 ohm | `parallel` | 4.00 ohm | 3.20 ohm | **FAIL** | PASS |
| 2 x 8 ohm | `series` | 16.00 ohm | 12.80 ohm | PASS | PASS |
| 2 x 6 ohm | `parallel` | 3.00 ohm | 2.40 ohm | **FAIL** | PASS |
| 2 x 4 ohm | `parallel` | 2.00 ohm | 1.60 ohm | **FAIL** | **FAIL** |
| 2 x 4 ohm | `series` | 8.00 ohm | 6.40 ohm | PASS | PASS |
| 3 x 8 ohm | `parallel` | 2.67 ohm | 2.13 ohm | **FAIL** | WARN |
| 4 x 8 ohm | `parallel` | 2.00 ohm | 1.60 ohm | **FAIL** | **FAIL** |
| 4 x 8 ohm | `series-parallel`, 2 per string | 8.00 ohm | 6.40 ohm | PASS | PASS |
| 4 x 4 ohm | `series-parallel`, 2 per string | 4.00 ohm | 3.20 ohm | **FAIL** | PASS |
| 6 x 8 ohm | `series-parallel`, 2 per string | 5.33 ohm | 4.27 ohm | WARN | PASS |

This is the load alone. The cable and the power have to fit too.

- **A daisy chain is parallel**, not series: plus to plus and minus to minus, from one speaker to the next. In series, the minus of one goes to the plus of the
  next.
- **"A+B" on a receiver** usually puts both pairs in parallel on every channel. More of these in
  [the traps of the related guide](amp-matching-and-speaker-load.md#traps).
- **A channel for each speaker is better than any trick**, if you have the channels. Then every speaker has its own level, delay and EQ in the DSP.

## Garage examples

### The 4 ohm shop pair

Two 8 ohm speakers, left and right above the bench, both on one channel for mono sound. In parallel they are 4 ohm nominal and dip to 3.2 ohm. On the amplifier
from the [quick start](#quick-start), stable at 2 ohm, that is a `PASS`.

**The same pair on an amplifier "for 4 ohm" fails**, although the label says 4 and the load says 4:

```console
$ python3 examples/impedance-load/verify_amp_load.py --amp-min-ohm 4 | sed -n '/^1\./,/^$/p;/^Recommendations/,/^$/p;/^STATUS/p'
1. Load on the amplifier: FAIL
  Speakers          2 x 8 ohm, parallel
  Z_nom             4.00 ohm
  Z_min             3.20 ohm (assumed dip to 80% of nominal)
  Amplifier         stereo, 4 ohm per channel in stereo; fails below 4 ohm, warns below 4.6 ohm
  [FAIL] LOAD_BELOW_AMP_MINIMUM: The load drops to 3.20 ohm, below the 4 ohm minimum of the
    amplifier. The nominal 4.00 ohm are not, but the dip is below it. The output stage can overheat,
    shut down or fail from overcurrent.

Recommendations:
  - Wire the same speakers with --topology series: that never drops below 12.80 ohm. The amplifier
    then delivers fewer watts.

STATUS: FAIL
```

This is deliberately strict. Many makers mean "speakers of 4 ohm *nominal*" when they print "4 ohm minimum". Then ask the maker, or enter the real dip of your
speakers with `--speaker-min-ohm`. **Do not enter a lower `--amp-min-ohm` just to get a `PASS`.**

The safe alternatives are series, which plays quieter, or a channel of its own for each speaker. A stereo amplifier already has two: feed both with the same mono signal.

### Four speakers: safe or amp killer

One speaker in every corner, and one channel for all. The quick way is to connect everything plus to plus, and it gives 2 ohm:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset quad-8ohm-parallel-amp-killer; echo "exit status: $?"
Amplifier load

Preset: quad-8ohm-parallel-amp-killer
  What not to do: the same four 8 ohm speakers all in parallel, 2 ohm, on the same amplifier
  The preset values are ILLUSTRATIVE and not products. Replace them with your own.

1. Load on the amplifier: FAIL
  Speakers          4 x 8 ohm, parallel
  Z_nom             2.00 ohm
  Z_min             1.60 ohm (assumed dip to 80% of nominal)
  Amplifier         stereo, 4 ohm per channel in stereo; fails below 4 ohm, warns below 4.6 ohm
  [FAIL] LOAD_BELOW_AMP_MINIMUM: The load drops to 1.60 ohm, below the 4 ohm minimum of the
    amplifier. Even the nominal 2.00 ohm are below it. The output stage can overheat, shut down or
    fail from overcurrent.

2. Speakers in series: PASS
  [PASS] SERIES_MATCH_OK: No speakers are in series.

3. Speaker cable: WARN
  Resistance        wire 0.095 ohm, amplifier 0.080 ohm
  Loss              0.40 dB (warns above 0.5 dB)
  Damping factor    11.4 (warns below 20)
  [WARN] DAMPING_LOW: The damping factor at the speakers is 11.4, below 20: the bass is less
    controlled.

4. Power per speaker: PASS
  Amplifier         120 W into this load
  Each speaker      30.0 W of 50 W RMS
  [PASS] POWER_OK: A speaker can get 30.0 W, 0.60 times its rating of 50 W RMS.

5. Limiter, EQ and play cap: PASS
  [PASS] LIMITER_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS.
  [PASS] EQ_CUT_ONLY_OK: The EQ gain of 0 dB is no boost.
  [PASS] PLAY_CAP_OK: 240 min of play are within 1 to 240 min.

Recommendations:
  - Wire the same speakers with --topology series-parallel --speakers-per-string 2: that never drops
    below 6.40 ohm. The amplifier then delivers fewer watts.
  - Even 10 AWG is too thin: move the amplifier closer to the speakers.

Read-only: nothing was played or changed. These are planning figures from stated values; if the
manual of the amplifier is stricter, the manual is right. Switch the amplifier off and unplug it
before you change any wiring.

STATUS: FAIL
exit status: 1
```

At the same voltage, 1.6 ohm draws four times the current of 6.4 ohm. The amplifier may survive this quietly for weeks and fail on the first loud, hot evening.

The repair costs nothing but a different connection. Both wirings side by side:

```console
$ python3 examples/impedance-load/verify_amp_load.py --compare quad-8ohm-parallel-amp-killer quad-8ohm-series-parallel; echo "exit status: $?"
Comparison of two amplifier loads

A: quad-8ohm-parallel-amp-killer: 4 x 8 ohm, parallel
B: quad-8ohm-series-parallel: 4 x 8 ohm, series-parallel, 2 strings of 2
The preset values are ILLUSTRATIVE and not products. Replace them with your own.
Note: Both sides count with 120 W, but a real amplifier delivers different watts into different
  loads.

                                        A            B        B - A
  Z_nom                          2.00 ohm     8.00 ohm    +6.00 ohm
  Z_min                          1.60 ohm     6.40 ohm    +4.80 ohm
  Amplifier minimum              4.00 ohm     4.00 ohm    +0.00 ohm
  Z_min / minimum                  0.40 x       1.60 x      +1.20 x
  Cable loss                      0.40 dB      0.10 dB     -0.30 dB
  Damping factor                     11.4         45.6        +34.2
  Power / RMS rating               0.60 x       0.60 x      +0.00 x

  Load on the amplifier              FAIL         PASS
  Speakers in series                 PASS         PASS
  Speaker cable                      WARN         PASS
  Power per speaker                  PASS         PASS
  Limiter, EQ and play cap           PASS         PASS
  STATUS                             FAIL         PASS

A: [FAIL] LOAD_BELOW_AMP_MINIMUM: The load drops to 1.60 ohm, below the 4 ohm minimum of the
   amplifier. Even the nominal 2.00 ohm are below it. The output stage can overheat, shut down or
   fail from overcurrent.

A: [WARN] DAMPING_LOW: The damping factor at the speakers is 11.4, below 20: the bass is less
   controlled.

Read-only: nothing was played or changed. These are planning figures from stated values; if the
manual of the amplifier is stricter, the manual is right. Switch the amplifier off and unplug it
before you change any wiring.

WORST STATUS: FAIL
exit status: 1
```

The worst side decides the status of a comparison, so it exits with 1 although B is fine.

**Read the row of the power with care.** Both sides count with the same 120 W. A real amplifier delivers fewer watts into 8 ohm than into 4, so enter the rating of
yours at that load with `--amp-watts`.

Before you connect the finished strings, measure them with a multimeter, **disconnected from the amplifier**. It shows the DC resistance, usually a little below the
nominal impedance: around 6 ohm for this quad. Around 1.5 ohm means that all four are in parallel. If one speaker of a string fails open, both speakers of
that string go silent.

### The bridged-mono trap

Bridged-mono joins two channels into one stronger one. Both push against each other with opposite polarity, and each of them **sees only half of the load**. So
the minimum doubles:

```text
minimum when bridged = 2 x minimum per channel in stereo
```

An amplifier for 4 ohm per channel and a 4 ohm subwoofer look like a match. In bridged mode, they are not:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset bridged-4ohm-sub-overload | sed -n '/^1\./,/^$/p;/^Recommendations/,/^$/p;/^STATUS/p'
1. Load on the amplifier: FAIL
  Speakers          1 x 4 ohm, single
  Z_nom             4.00 ohm
  Z_min             3.20 ohm (assumed dip to 80% of nominal)
  Amplifier         bridged-mono, 4 ohm per channel in stereo; fails below 8 ohm, warns below 9.2
                    ohm
  [FAIL] LOAD_BELOW_AMP_MINIMUM: The load drops to 3.20 ohm, below the 8 ohm minimum of the bridged
    amplifier (2 x 4 ohm per channel). Even the nominal 4.00 ohm are below it. The output stage can
    overheat, shut down or fail from overcurrent.

Recommendations:
  - Use speakers with a higher impedance, or an amplifier that is rated for this load in bridged
    mode, or leave the bridged mode.

STATUS: FAIL
```

An 8 ohm subwoofer is no way out on this amplifier, because its assumed dip is 6.4 ohm. An amplifier that is stable at 2 ohm per channel can take it. The load
check for one subwoofer on a bridged amplifier:

| Minimum per channel in stereo | Minimum when bridged | One 4 ohm sub, 3.2 ohm at the dip | One 8 ohm sub, 6.4 ohm at the dip |
|---|---|---|---|
| 4 ohm | 8 ohm | **FAIL** | **FAIL** |
| 2 ohm | 4 ohm | **FAIL** | PASS |
| 1 ohm | 2 ohm | PASS | PASS |

The good case, `bridged-8ohm-sub`:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset bridged-8ohm-sub | sed -n '/^1\./,/^$/p;/^STATUS/p'
1. Load on the amplifier: PASS
  Speakers          1 x 8 ohm, single
  Z_nom             8.00 ohm
  Z_min             6.40 ohm (assumed dip to 80% of nominal)
  Amplifier         bridged-mono, 2 ohm per channel in stereo; fails below 4 ohm, warns below 4.6
                    ohm
  [PASS] LOAD_OK: The load never drops below 6.40 ohm, which is enough for the 4 ohm minimum of the
    bridged amplifier (2 x 2 ohm per channel).

STATUS: PASS
```

- **`--amp-min-ohm` is always the value per channel in stereo**; the script doubles it. If the manual gives only a bridged minimum, enter half of it. If it gives
  both and the bridged one is higher than twice the other, also enter half of the bridged one.
- **`--amp-watts` is the bridged power** at this load, not that of one channel.
- **Neither terminal is ground.** Never connect a bridged output to a chassis, to another output or to a grounded instrument.
- **Not every amplifier can be bridged.** Use the terminals and the switch that the manual names, and never improvise a bridge.
- **A subwoofer with two voice coils** counts as two speakers: two coils of 4 ohm are 2 ohm in `parallel` and 8 ohm in `series`. Enter half of the power rating of
  the driver for each coil.

### The dip and the tight margin

The impedance of a speaker changes with frequency, and the label is only a rounded class. The preset `tight-margin-6ohm` has a data sheet that states a dip to
4.3 ohm, lower than the assumed 4.8 ohm:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset tight-margin-6ohm | sed -n '/^1\./,/^$/p;/^Recommendations/,/^$/p;/^STATUS/p'
1. Load on the amplifier: WARN
  Speakers          1 x 6 ohm, single
  Z_nom             6.00 ohm
  Z_min             4.30 ohm (stated dip)
  Amplifier         stereo, 4 ohm per channel in stereo; fails below 4 ohm, warns below 4.6 ohm
  [WARN] LOAD_MARGIN_TIGHT: The load drops to 4.30 ohm, less than 1.15 times the 4 ohm minimum of
    the amplifier. There is little reserve of current.

Recommendations:
  - Watch the temperature of the amplifier, give it air and keep the limiter ceiling low.

STATUS: WARN
```

It is allowed, but there is less than 15 % of reserve. How the status changes with the dip, for the same "6 ohm" speaker on the same amplifier:

```console
$ for ohm in 4.8 4.6 4.5 4.0 3.9; do printf '%s ohm  ' "$ohm"; python3 examples/impedance-load/verify_amp_load.py --preset tight-margin-6ohm --speaker-min-ohm "$ohm" | tail -n 1; done
4.8 ohm  STATUS: PASS
4.6 ohm  STATUS: PASS
4.5 ohm  STATUS: WARN
4.0 ohm  STATUS: WARN
3.9 ohm  STATUS: FAIL
```

- **The assumption is a guess, not the worst case.** Some speakers dip below 80 % of their label. A value from the data sheet or from an impedance measurement
  always beats it.
- **A multimeter does not find the dip.** It measures DC resistance.
- With a `WARN`, give the amplifier air, watch its temperature and keep the limiter ceiling low.

### Long cable runs and damping

The wire is a resistor in series with the speaker, there **and** back. It costs a little level, and it weakens the grip of the amplifier on the cone. That grip is the
damping factor:

```text
loss in dB      = 20 * log10(1 + R_wire / Z_nom)
damping factor  = Z_nom / (R_amp + R_wire)
R_amp           = 8 ohm / damping factor of the data sheet, or --amp-output-ohm
```

One 8 ohm speaker at the far end of the garage, on 100 ft of 16 AWG:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset long-16awg-run; echo "exit status: $?"
Amplifier load

Preset: long-16awg-run
  One 8 ohm speaker at the far end of 100 ft of 16 AWG cable
  The preset values are ILLUSTRATIVE and not products. Replace them with your own.

1. Load on the amplifier: PASS
  Speakers          1 x 8 ohm, single
  Z_nom             8.00 ohm
  Z_min             6.40 ohm (assumed dip to 80% of nominal)
  Amplifier         stereo, 4 ohm per channel in stereo; fails below 4 ohm, warns below 4.6 ohm
  [PASS] LOAD_OK: The load never drops below 6.40 ohm, which is enough for the 4 ohm minimum of the
    amplifier.

2. Speakers in series: PASS
  [PASS] SERIES_MATCH_OK: No speakers are in series.

3. Speaker cable: WARN
  Resistance        wire 0.803 ohm, amplifier 0.080 ohm
  Loss              0.83 dB (warns above 0.5 dB)
  Damping factor    9.1 (warns below 20)
  [WARN] CABLE_LOSS_HIGH: 100 ft of 16 AWG (0.803 ohm there and back) lose 0.83 dB, more than 0.5
    dB.
  [WARN] DAMPING_LOW: The damping factor at the speakers is 9.1, below 20: the bass is less
    controlled.

4. Power per speaker: PASS
  Amplifier         50 W into this load
  Each speaker      50.0 W of 60 W RMS
  [PASS] POWER_OK: A speaker can get 50.0 W, 0.83 times its rating of 60 W RMS.

5. Limiter, EQ and play cap: PASS
  [PASS] LIMITER_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS.
  [PASS] EQ_CUT_ONLY_OK: The EQ gain of 0 dB is no boost.
  [PASS] PLAY_CAP_OK: 240 min of play are within 1 to 240 min.

Recommendations:
  - Use 12 AWG or thicker for this run.

Read-only: nothing was played or changed. These are planning figures from stated values; if the
manual of the amplifier is stricter, the manual is right. Switch the amplifier off and unplug it
before you change any wiring.

STATUS: WARN
exit status: 0
```

The amplifier has a damping factor of 100, and 9.1 of it arrive. The loss of 0.83 dB is hard to hear by itself; the looser bass and the small change of the frequency
response are the larger part of the damage. Nothing breaks, so it is a `WARN`.

With the recommended 12 AWG:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset long-16awg-run --awg 12 | sed -n '/^3\./,/^$/p;/^STATUS/p'
3. Speaker cable: PASS
  Resistance        wire 0.318 ohm, amplifier 0.080 ohm
  Loss              0.34 dB (warns above 0.5 dB)
  Damping factor    20.1 (warns below 20)
  [PASS] CABLE_OK: 100 ft of 12 AWG (0.318 ohm there and back) lose 0.34 dB and leave a damping
    factor of 20.1.

STATUS: PASS
```

The longest run, one way, that keeps both limits, for an amplifier with a damping factor of 100:

```console
$ python3 -B - <<'PY'
import sys
sys.path.insert(0, 'examples/impedance-load')
from verify_amp_load import verify

def passes(ohm, awg, feet):
    values = {'speaker_nom_ohm': ohm, 'awg': awg, 'length_ft': feet}
    return verify('single-8ohm-bookshelf', values)['checks']['cable']['status'] == 'PASS'

for awg in (18, 16, 14, 12, 10):
    longest = [max(feet for feet in range(1, 301) if passes(ohm, awg, feet)) for ohm in (8, 6, 4, 2)]
    print(f'{awg} AWG', *(f'{ohm} ohm: {feet:3} ft' for ohm, feet in zip((8, 6, 4, 2), longest)), sep='   ')
PY
18 AWG   8 ohm:  25 ft   6 ohm:  17 ft   4 ohm:   9 ft   2 ohm:   1 ft
16 AWG   8 ohm:  39 ft   6 ohm:  27 ft   4 ohm:  14 ft   2 ohm:   2 ft
14 AWG   8 ohm:  63 ft   6 ohm:  43 ft   4 ohm:  23 ft   2 ohm:   3 ft
12 AWG   8 ohm: 100 ft   6 ohm:  69 ft   4 ohm:  37 ft   2 ohm:   6 ft
10 AWG   8 ohm: 160 ft   6 ohm: 110 ft   4 ohm:  60 ft   2 ohm:  10 ft
```

- **The damping factor is the stricter limit here.** Half the load allows less than half the length, because the output impedance of the amplifier stays the same.
- **Below 20 is a rule of thumb**, not a defect. The advisor behind the [related guide](amp-matching-and-speaker-load.md#speaker-wire) warns only below 10.
- **The script assumes one cable that carries the whole load.** If every speaker of a parallel pair has its own cable from the amplifier, check each cable as
  `--topology single` with one speaker, and the load of the amplifier separately with all of them.
- **Moving the amplifier is often cheaper than copper.** A long line cable does less harm than a long speaker cable.
- **It calculates with copper.** Copper-clad aluminum (CCA) is worse: see [copper or CCA](passive-crossover-and-cabling-guide.md#copper-or-cca).
- **A cable is no protection.** Its resistance is not added to the load, and a thin wire does not make 2 ohm safe.

### Different speakers in series

A leftover 8 ohm and a leftover 4 ohm speaker in series are 12 ohm. The amplifier does not mind. The sound does:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset series-mismatch-8-and-4 | sed -n '/^2\./,/^$/p;/^4\./,/^$/p;/^Recommendations/,/^$/p;/^STATUS/p'
2. Speakers in series: WARN
  [WARN] SERIES_MISMATCH: String 1 has different speakers in series. They split the voltage unevenly
    (8 ohm 67 %, 4 ohm 33 %), and as the impedances change with frequency, so does the split: the
    crossovers and the tonal balance shift.

4. Power per speaker: PASS
  Amplifier         50 W into this load
  Speaker 1         8 ohm, 33.3 W of 60 W RMS
  Speaker 2         4 ohm, 16.7 W of 60 W RMS
  [PASS] POWER_OK: A speaker can get 33.3 W, 0.56 times its rating of 60 W RMS.

Recommendations:
  - Put only identical speakers in series.

STATUS: WARN
```

In series, the speaker with the **higher** impedance gets more voltage and more power, here twice as much. In parallel it is the other way round: both get the full
voltage, and the one with the **lower** impedance takes more.

The 67 % and 33 % hold only for the labels. Real impedances rise and fall with frequency, so each speaker filters the other. **The script compares only the nominal
impedances:** two different models of 8 ohm pass, and do not belong in series either. Give them a channel each.

## DSP safety

The fifth check looks at three settings of the host. They do not replace a correct load.

| Setting | Allowed | Outside of it |
|---|---|---|
| Limiter ceiling | **-12.0 to -0.1 dBFS** | `FAIL` |
| Highest EQ gain | **0 dB or less**, cut-only | Above 0 dB `FAIL`; below -12 dB `WARN`, because Garage Audio refuses such a cut |
| Play cap | **1 to 240 min**, which is 4 hours | `FAIL` |

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset unsafe-limiter-and-play-cap | sed -n '/^5\./,/^$/p;/^Recommendations/,/^$/p;/^STATUS/p'
5. Limiter, EQ and play cap: FAIL
  [FAIL] LIMITER_OUT_OF_RANGE: The limiter ceiling of 0 dBFS is not within -12 to -0.1 dBFS.
  [PASS] EQ_CUT_ONLY_OK: The EQ gain of 0 dB is no boost.
  [FAIL] PLAY_CAP_OUT_OF_RANGE: A play cap of 300 min is not within 1 to 240 min.

Recommendations:
  - Set the limiter ceiling of every channel to -12 to -0.1 dBFS.
  - Stop after 240 min at most and let the amplifier cool.

STATUS: FAIL
```

A boost of 3 dB asks for twice the power at that frequency:

```console
$ python3 examples/impedance-load/verify_amp_load.py --eq-gain-db 3 | grep -E 'EQ_BOOST|^STATUS'
  [FAIL] EQ_BOOST: The EQ boosts by 3 dB, but it may only cut. A boost takes headroom and power.
STATUS: FAIL
```

- **The limiter caps the digital level**, and knows nothing of ohms. A lower ceiling reduces voltage and current, but no ceiling turns a `FAIL` of the load into a `PASS`.
- **The play cap** gives a warm amplifier a pause. It is not an overheating protection.
- In the supported Garage Audio stack, the limiter, the cut-only EQ and the 4-hour cap [are enforced](safety-invariants.md#the-table). This script only checks the
  numbers that you type, and does not read your configuration. The impedance is never enforced: no software sees your wiring.

How to choose the ceiling is in [gain staging and the limiter](gain-staging-and-limiter-guide.md).

## The ten presets

```console
$ python3 examples/impedance-load/verify_amp_load.py --list-presets; echo "exit status: $?"
The preset values are ILLUSTRATIVE and not products. Replace them with your own.
  pair-8ohm-parallel-shop [PASS] (default): Two 8 ohm shop speakers in parallel, 4 ohm, on a
      2-ohm-stable amplifier
  single-8ohm-bookshelf [PASS]: One 8 ohm bookshelf speaker on a channel of a 4-ohm-stable amplifier
  quad-8ohm-series-parallel [PASS]: Four 8 ohm speakers as two strings of two, 8 ohm again, on a
      4-ohm-stable amplifier
  quad-8ohm-parallel-amp-killer [FAIL]: What not to do: the same four 8 ohm speakers all in
      parallel, 2 ohm, on the same amplifier
  bridged-8ohm-sub [PASS]: One 8 ohm subwoofer on a bridged 2-ohm-stable amplifier, which then takes
      4 ohm or more
  bridged-4ohm-sub-overload [FAIL]: What not to do: a 4 ohm subwoofer on a bridged 4-ohm-stable
      amplifier, which then takes only 8 ohm or more
  long-16awg-run [WARN]: One 8 ohm speaker at the far end of 100 ft of 16 AWG cable
  tight-margin-6ohm [WARN]: One 6 ohm speaker with a stated dip to 4.3 ohm, just above the minimum
      of a 4-ohm-stable amplifier
  series-mismatch-8-and-4 [WARN]: An 8 ohm and a 4 ohm speaker in series: an uneven split of the
      voltage
  unsafe-limiter-and-play-cap [FAIL]: What not to do: a safe load, but a limiter at 0 dBFS and 5
      hours of play
exit status: 0
```

All of them judged at once:

```console
$ python3 examples/impedance-load/verify_amp_load.py --all; echo "exit status: $?"
Amplifier loads of all presets

The preset values are ILLUSTRATIVE and not products. Replace them with your own.

Status  Preset                         Load  Series  Cable  Power  DSP     Z_nom  Z_min  Limit
PASS    pair-8ohm-parallel-shop        PASS  PASS    PASS   PASS   PASS     4.00   3.20   2.00
PASS    single-8ohm-bookshelf          PASS  PASS    PASS   PASS   PASS     8.00   6.40   4.00
PASS    quad-8ohm-series-parallel      PASS  PASS    PASS   PASS   PASS     8.00   6.40   4.00
FAIL    quad-8ohm-parallel-amp-killer  FAIL  PASS    WARN   PASS   PASS     2.00   1.60   4.00
PASS    bridged-8ohm-sub               PASS  PASS    PASS   PASS   PASS     8.00   6.40   4.00
FAIL    bridged-4ohm-sub-overload      FAIL  PASS    PASS   PASS   PASS     4.00   3.20   8.00
WARN    long-16awg-run                 PASS  PASS    WARN   PASS   PASS     8.00   6.40   4.00
WARN    tight-margin-6ohm              WARN  PASS    PASS   PASS   PASS     6.00   4.30   4.00
WARN    series-mismatch-8-and-4        PASS  WARN    PASS   PASS   PASS    12.00   9.60   4.00
FAIL    unsafe-limiter-and-play-cap    PASS  PASS    PASS   PASS   FAIL     8.00   6.40   4.00

Z_nom, Z_min and the limit of the amplifier are in ohm.
Read-only: nothing was played or changed. These are planning figures from stated values; if the
manual of the amplifier is stricter, the manual is right. Switch the amplifier off and unplug it
before you change any wiring.

WORST STATUS: FAIL
exit status: 1
```

It exits with 1 because three presets show what **not** to do.

## Your own speakers

Start from the preset that is most like your system, and replace every value that you know. Six 8 ohm ceiling speakers as three strings of two:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset quad-8ohm-series-parallel --speakers 6 --speaker-rms-watts 40 --amp-watts 160 --length-ft 40 --limiter-dbfs -3 --play-cap-min 180; echo "exit status: $?"
Amplifier load

Preset: quad-8ohm-series-parallel
  Four 8 ohm speakers as two strings of two, 8 ohm again, on a 4-ohm-stable amplifier
  The preset values are ILLUSTRATIVE and not products. Replace them with your own.
Overrides:
  --speakers 6
  --speaker-rms-watts 40
  --amp-watts 160
  --length-ft 40
  --limiter-dbfs -3
  --play-cap-min 180

1. Load on the amplifier: WARN
  Speakers          6 x 8 ohm, series-parallel, 3 strings of 2
  Z_nom             5.33 ohm
  Z_min             4.27 ohm (assumed dip to 80% of nominal)
  Amplifier         stereo, 4 ohm per channel in stereo; fails below 4 ohm, warns below 4.6 ohm
  [WARN] LOAD_MARGIN_TIGHT: The load drops to 4.27 ohm, less than 1.15 times the 4 ohm minimum of
    the amplifier. There is little reserve of current.

2. Speakers in series: PASS
  [PASS] SERIES_MATCH_OK: All speakers in series have the same impedance.

3. Speaker cable: PASS
  Resistance        wire 0.127 ohm, amplifier 0.080 ohm
  Loss              0.20 dB (warns above 0.5 dB)
  Damping factor    25.8 (warns below 20)
  [PASS] CABLE_OK: 40 ft of 12 AWG (0.127 ohm there and back) lose 0.20 dB and leave a damping
    factor of 25.8.

4. Power per speaker: PASS
  Amplifier         160 W into this load
  Each speaker      26.7 W of 40 W RMS
  [PASS] POWER_OK: A speaker can get 26.7 W, 0.67 times its rating of 40 W RMS.

5. Limiter, EQ and play cap: PASS
  [PASS] LIMITER_OK: The limiter ceiling of -3 dBFS is within -12 to -0.1 dBFS.
  [PASS] EQ_CUT_ONLY_OK: The EQ gain of 0 dB is no boost.
  [PASS] PLAY_CAP_OK: 180 min of play are within 1 to 240 min.

Recommendations:
  - Watch the temperature of the amplifier, give it air and keep the limiter ceiling low.

Read-only: nothing was played or changed. These are planning figures from stated values; if the
manual of the amplifier is stricter, the manual is right. Switch the amplifier off and unplug it
before you change any wiring.

STATUS: WARN
exit status: 0
```

What you leave out keeps the illustrative value of the preset. Speakers with different impedances go in as a list, in the order of the wiring:

```console
$ python3 examples/impedance-load/verify_amp_load.py --speaker-ohms 8,4 --topology parallel | sed -n '/^1\./,/^$/p;/^4\./,/^$/p;/^STATUS/p'
1. Load on the amplifier: WARN
  Speakers          8,4 ohm, parallel
  Z_nom             2.67 ohm
  Z_min             2.13 ohm (assumed dip to 80% of nominal)
  Amplifier         stereo, 2 ohm per channel in stereo; fails below 2 ohm, warns below 2.3 ohm
  [WARN] LOAD_MARGIN_TIGHT: The load drops to 2.13 ohm, less than 1.15 times the 2 ohm minimum of
    the amplifier. There is little reserve of current.

4. Power per speaker: PASS
  Amplifier         100 W into this load
  Speaker 1         8 ohm, 33.3 W of 60 W RMS
  Speaker 2         4 ohm, 66.7 W of 60 W RMS
  [PASS] POWER_OK: A speaker can get 66.7 W, 1.11 times its rating of 60 W RMS.

STATUS: WARN
```

`--compare` also takes topologies. Then both sides use the values of `--preset`:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset quad-8ohm-series-parallel --compare parallel series | sed -n '/^A: parallel/,/^B: /p;/^   *A  /,/^  STATUS/p'
A: parallel (with the values of quad-8ohm-series-parallel): 4 x 8 ohm, parallel
B: series (with the values of quad-8ohm-series-parallel): 4 x 8 ohm, series
                                        A            B        B - A
  Z_nom                          2.00 ohm    32.00 ohm   +30.00 ohm
  Z_min                          1.60 ohm    25.60 ohm   +24.00 ohm
  Amplifier minimum              4.00 ohm     4.00 ohm    +0.00 ohm
  Z_min / minimum                  0.40 x       6.40 x      +6.00 x
  Cable loss                      0.40 dB      0.03 dB     -0.38 dB
  Damping factor                     11.4        182.6       +171.1
  Power / RMS rating               0.60 x       0.60 x      +0.00 x

  Load on the amplifier              FAIL         PASS
  Speakers in series                 PASS         PASS
  Speaker cable                      WARN         PASS
  Power per speaker                  PASS         PASS
  Limiter, EQ and play cap           PASS         PASS
  STATUS                             FAIL         PASS
```

### Options

| Group | Options | Allowed |
|---|---|---|
| Start | `--preset NAME`, `--all`, `--list-presets` | One of them. The last two take no other values |
| | `--compare A B` | Two presets or topologies |
| Output | `--json`, or `--format text` or `json` | |
| Speakers | `--topology` | `single`, `parallel`, `series`, `series-parallel` |
| | `--speakers` | 1 to 64; 1 for `single`, 2 or more for `parallel` and `series`, 4 or more in full strings for `series-parallel` |
| | `--speakers-per-string` | 2 to 32, only for `series-parallel`; default 2 |
| | `--speaker-nom-ohm`, `--speaker-min-ohm` | 0.1 to 1000 ohm. The minimum may not be above the nominal value |
| | `--speaker-ohms N,N` | Instead of `--speakers`, `--speaker-nom-ohm` and `--speaker-min-ohm` |
| | `--speaker-rms-watts` | 0.01 to 20000 W, for each speaker |
| Amplifier | `--amp-mode` | `stereo` or `bridged-mono` |
| | `--amp-min-ohm` | 0.5 to 8 ohm, **per channel in stereo** |
| | `--amp-watts` | 0.01 to 20000 W, of this output, in this mode, into this load |
| | `--amp-damping-factor` | 0.1 to 100000, at 8 ohm; 100 in all presets |
| | `--amp-output-ohm` | 0.00001 to 100 ohm, instead of the damping factor |
| Cable | `--awg` | 10, 12, 14, 16 or 18 |
| | `--length-ft` | 0.04 to 3280 ft, **one way** |
| Safety | `--limiter-dbfs`, `--eq-gain-db`, `--play-cap-min` | See [DSP safety](#dsp-safety) |

`--help` shows everything.

### Invalid input: exit status 2

Three speakers do not make full strings of two:

```console
$ python3 examples/impedance-load/verify_amp_load.py --topology series-parallel --speakers 3; echo "exit status: $?"
error: --speakers: must be 4 or more for series-parallel and make two or more full strings of 2, not 3
exit status: 2
```

A dip above the nominal impedance would hide an overload, so it is refused, also with `--json`:

```console
$ python3 examples/impedance-load/verify_amp_load.py --speaker-min-ohm 9 --json; echo "exit status: $?"
error: --speaker-min-ohm: must not be above the nominal impedance of 8 ohm
exit status: 2
```

A gauge that the script does not know:

```console
$ python3 examples/impedance-load/verify_amp_load.py --awg 13; echo "exit status: $?"
error: --awg: must be one of 10, 12, 14, 16, 18
exit status: 2
```

The line goes to standard error, and nothing to standard output. Without standard error, only the exit status is left:

```console
$ python3 examples/impedance-load/verify_amp_load.py --awg 13 2>/dev/null; echo "exit status: $?"
exit status: 2
```

**Not allowed is not the same as invalid.** A limiter at 0 dBFS makes sense as a number, so it is judged and gets a `FAIL` with exit status 1. One at 100 dBFS makes
no sense, and gets exit status 2:

```console
$ python3 examples/impedance-load/verify_amp_load.py --limiter-dbfs 100; echo "exit status: $?"
error: --limiter-dbfs: must be a finite number from -120 to 24 dBFS
exit status: 2
```

### JSON for scripts

`--json` prints the same result with all inputs and figures. This is the complete output for the tight margin. The `status` is `WARN` and the `exit_code` 0:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset tight-margin-6ohm --json
{
  "schema_version": 1,
  "kind": "amp_load_verification",
  "read_only": true,
  "applied": false,
  "status": "WARN",
  "exit_code": 0,
  "preset": "tight-margin-6ohm",
  "description": "One 6 ohm speaker with a stated dip to 4.3 ohm, just above the minimum of a 4-ohm-stable amplifier",
  "overrides": {},
  "inputs": {
    "topology": "single",
    "speakers": 1,
    "speaker_nom_ohm": 6.0,
    "speaker_min_ohm": 4.3,
    "speaker_ohms": null,
    "speakers_per_string": null,
    "speaker_rms_watts": 60.0,
    "amp_mode": "stereo",
    "amp_min_ohm": 4.0,
    "amp_watts": 50.0,
    "amp_damping_factor": 100.0,
    "amp_output_ohm": null,
    "awg": 14,
    "length_ft": 20.0,
    "limiter_dbfs": -1.0,
    "eq_gain_db": 0.0,
    "play_cap_min": 240
  },
  "checks": {
    "amplifier_load": {
      "title": "Load on the amplifier",
      "status": "WARN",
      "findings": [
        {
          "severity": "WARN",
          "code": "LOAD_MARGIN_TIGHT",
          "message": "The load drops to 4.30 ohm, less than 1.15 times the 4 ohm minimum of the amplifier. There is little reserve of current.",
          "remedy": "Watch the temperature of the amplifier, give it air and keep the limiter ceiling low."
        }
      ]
    },
    "speaker_match": {
      "title": "Speakers in series",
      "status": "PASS",
      "findings": [
        {
          "severity": "PASS",
          "code": "SERIES_MATCH_OK",
          "message": "No speakers are in series.",
          "remedy": null
        }
      ]
    },
    "cable": {
      "title": "Speaker cable",
      "status": "PASS",
      "findings": [
        {
          "severity": "PASS",
          "code": "CABLE_OK",
          "message": "20 ft of 14 AWG (0.101 ohm there and back) lose 0.15 dB and leave a damping factor of 33.1.",
          "remedy": null
        }
      ]
    },
    "power": {
      "title": "Power per speaker",
      "status": "PASS",
      "findings": [
        {
          "severity": "PASS",
          "code": "POWER_OK",
          "message": "A speaker can get 50.0 W, 0.83 times its rating of 60 W RMS.",
          "remedy": null
        }
      ]
    },
    "dsp_safety": {
      "title": "Limiter, EQ and play cap",
      "status": "PASS",
      "findings": [
        {
          "severity": "PASS",
          "code": "LIMITER_OK",
          "message": "The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS.",
          "remedy": null
        },
        {
          "severity": "PASS",
          "code": "EQ_CUT_ONLY_OK",
          "message": "The EQ gain of 0 dB is no boost.",
          "remedy": null
        },
        {
          "severity": "PASS",
          "code": "PLAY_CAP_OK",
          "message": "240 min of play are within 1 to 240 min.",
          "remedy": null
        }
      ]
    }
  },
  "computed": {
    "load": {
      "z_nom_ohm": 6.0,
      "z_min_ohm": 4.3,
      "z_min_assumed": false,
      "speakers_in_series": 1,
      "parallel_strings": 1,
      "amp_effective_min_ohm": 4.0,
      "warn_below_ohm": 4.6,
      "margin_ratio": 1.075
    },
    "cable": {
      "awg": 14,
      "length_ft": 20.0,
      "r_wire_ohm": 0.101009,
      "r_amp_ohm": 0.08,
      "loss_db": 0.145008,
      "damping_factor": 33.147552
    },
    "power": {
      "amp_watts": 50.0,
      "speaker_rms_watts": 60.0,
      "highest_ratio": 0.833333,
      "lowest_ratio": 0.833333,
      "speakers": [
        {
          "speaker": 1,
          "string": 1,
          "nominal_ohm": 6.0,
          "voltage_share": 1.0,
          "power_share": 1.0,
          "watts": 50.0,
          "rating_ratio": 0.833333
        }
      ]
    }
  },
  "recommendations": [
    "Watch the temperature of the amplifier, give it air and keep the limiter ceiling low."
  ],
  "notes": {
    "illustrative": "The preset values are ILLUSTRATIVE and not products. Replace them with your own.",
    "changes": [],
    "safety": "Read-only: nothing was played or changed. These are planning figures from stated values; if the manual of the amplifier is stricter, the manual is right. Switch the amplifier off and unplug it before you change any wiring."
  }
}
```

In a pipe, `$?` belongs to the last command, so read `exit_code`. This picks a few fields:

```console
$ python3 examples/impedance-load/verify_amp_load.py --preset long-16awg-run --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
problems = [item["code"] for check in result["checks"].values() for item in check["findings"] if item["severity"] != "PASS"]
print(result["status"], result["exit_code"], *problems)'
WARN 0 CABLE_LOSS_HIGH DAMPING_LOW
```

`--all`, `--compare` and `--list-presets` also take `--json`. In every result of a check, `applied` is `false`.

## Verifier Limits

A `PASS` means that the values you typed fit together in a simple model. It does not mean that your wiring is right, or that the amplifier is safe.

- **It judges stated values and measures nothing.** It cannot see a short circuit, a loose strand, a reversed speaker, or a "series" pair that is really parallel.
- **The manual of the amplifier wins.** Some makers forbid a load, or bridging, that passes here.
- **The dip is assumed**, at 0.8 times the nominal impedance, unless you give `--speaker-min-ohm`. With `--speaker-ohms` it is always assumed. Real speakers can
  dip lower.
- **All dips are taken to be at the same frequency.** That is the worst case for the given dips, so a mix of different speakers may be a little easier than shown.
- **Impedance is treated as a plain resistance.** Reactance and phase are ignored. A speaker with a large phase angle is harder on the output stage than its ohms
  suggest.
- **Bridging is only the factor of 2.** The output impedance is not doubled. A real bridge has about twice that of one channel, so its damping factor is lower than
  shown, unless you state the bridged value with `--amp-output-ohm`.
- **The damping factor is one number for the whole network**, at its nominal impedance. In series, each speaker also has the other one in its way, and is less
  controlled than the number says.
- **The cable is copper at 20 °C.** There is no option for CCA, which has about 60 % more resistance, nor for connectors, corrosion or a warm wire. The loss is
  calculated at the nominal impedance and is higher at the dip. The [cabling advisor](../cabling-advisor.md) is stricter there.
- **The cable is not judged for its current, its jacket or your local code.**
- **It does not know the power of your amplifier at other loads.** `--amp-watts` stays what it is when you change the wiring; the report prints a note. The loss of
  the cable is not subtracted, and the power is shared by the nominal impedances.
- **The power check compares ratings**, not music. It knows no crest factor, tweeter, excursion or loudness.
- **Only nominal impedances are compared in series.** Different models with the same label pass. So do strings that differ from each other but not within.
- **One output at a time.** Heat and power supply that several channels share are not in the model.
- **No temperatures**: not of the amplifier in a hot garage, and not of the voice coils.
- **The thresholds are rules of thumb**, not a standard: 1.15 times, 0.5 dB, a damping factor of 20, and 0.5, 1.5 and 4 times the rating.
- **The presets are illustrative.** They are typical values, not products and not recommendations.
- **70 V and 100 V lines and tube amplifiers** follow other rules. For the lines, see
  [70 V or low impedance](constant-voltage-70v-vs-low-impedance-guide.md). A high impedance never fails here, but a tube amplifier can be damaged by it.

It is no substitute for the manual, a multimeter and a careful first start at low volume.

## A checklist before you connect

1. Read the minimum load in the manual, for stereo **and** for bridged-mono.
2. Find the minimum impedance of your speakers, or accept the assumed 80 %.
3. Draw the wiring of every channel, and run the verifier once for each. Repair every `FAIL`, and understand every `WARN`.
4. Amplifier **off and unplugged**. Wait a few minutes.
5. Connect it as drawn. Check the polarity at both ends, and that no strand sticks out.
6. Measure the finished load with a multimeter, still disconnected from the amplifier. Close to 0 ohm is a short circuit; no reading is an open wire or a series
   capacitor.
7. Limiter within -12.0 to -0.1 dBFS, no EQ boost, play cap at most 240 min.
8. Volume down, and switch on with the [amplifiers last](amp-sequencing-and-thump-prevention-guide.md#the-order-and-the-delays).
9. Start quietly, and feel the amplifier after half an hour. Warm is fine, too hot to touch is not.
10. If it shuts down, do not keep resetting it. Switch it off, and look for a short circuit or too low a load.

## Run the tests

```sh
python3 -m unittest discover -s examples/impedance-load -p 'test_*.py'
```

They test the script, and prove nothing about your garage. The links and anchors of this page are checked with all others:

```sh
python3 -m unittest tests/docs_links.py
```

## Where next

- [Amplifier matching and speaker load](amp-matching-and-speaker-load.md): watts, clipping, heat and the choice of the amplifier
- [Amplifier matching advisor](../amp-matching.md): the formulas and limits behind the load, the cable and the power
- [Speaker cabling and passive crossover guide](passive-crossover-and-cabling-guide.md): wire tables, CCA and connections
- [70 V constant-voltage or low impedance](constant-voltage-70v-vs-low-impedance-guide.md): when there are too many speakers for one channel
- [Subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): what ohms and watts do not tell about a subwoofer
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md): the checklist before the first power-on
- [Amplifier sequencing and thump prevention](amp-sequencing-and-thump-prevention-guide.md): the order in which to switch everything on
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): how to choose the ceiling
- [Safety invariants](safety-invariants.md): every hard limit, and whether it is live or only advice
