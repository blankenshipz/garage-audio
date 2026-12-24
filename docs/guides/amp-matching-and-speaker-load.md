# Amplifier Matching, Speaker Impedance & Thermal Safety Guide

How to choose an amplifier for passive speakers, wire the speakers so that the amplifier survives, and keep the voice coils from burning. A small
script checks your numbers first.

> **The one rule: the lowest impedance of the load must not be below the minimum of the amplifier.** Check it before you connect a second
> speaker to a channel.

> **Planning only.** Everything here is calculated from data sheet values. The script plays, writes and applies nothing, and cannot see
> your wiring. The presets are examples, not products. If the manual of your amplifier disagrees with this page, the manual is right.

| You want to | Go to |
|---|---|
| Know the rules in one minute | [The short version](#the-short-version) |
| Know if a 4, 6 or 8 ohm speaker fits | [Impedance: the load on the amplifier](#impedance-the-load-on-the-amplifier) |
| Connect two or four speakers to one channel | [Series, parallel and the traps](#series-parallel-and-the-traps) |
| Know how many watts you need | [Power, clipping and heat](#power-clipping-and-heat) |
| Choose the speaker wire | [Speaker wire](#speaker-wire) |
| Choose the kind of amplifier | [Practical garage pairings](#practical-garage-pairings) |
| Check your own system | [Use the script](#use-the-script) |
| See a PASS, a WARN, a FAIL and a refusal | [Examples](#examples) |
| Calculate in Python | [From Python](#from-python) |

| File | What it is |
|---|---|
| [`verify_amp_match.py`](../../examples/amp-matching/verify_amp_match.py) | The script. Standard library only, no network |
| [`test_amp_match.py`](../../examples/amp-matching/test_amp_match.py) | Its tests |
| [Amplifier matching](../amp-matching.md) | Reference of the advisor that gives the verdict |
| [Cabling advisor](../cabling-advisor.md) | Reference for speaker wire, jackets and signal cables |
| [Loudness planner](../loudness-planner.md) | Reference for level and headroom |

## The short version

- **Switch the amplifier off and unplug it before you touch a speaker wire.**
- **Count the dip, not the label.** Without a data sheet value, an "8 ohm" speaker counts as 6.4 ohm and a "4 ohm" one as 3.2 ohm.
- **Parallel lowers the impedance, series raises it.** Two 4 ohm speakers in parallel are 2 ohm. Most home amplifiers cannot drive that.
- **Compare continuous (RMS) watts at the real impedance.** Ignore "peak", "max" and "PMPO".
- **Too small an amplifier can burn a tweeter too**, when it is driven into clipping. Turn down as soon as it sounds harsh.
- **Above 1.5 times the RMS rating of the speaker, somebody has to limit the level.** Above 4 times, choose something else.
- **Short and thick wire.** Keep its resistance, there and back, within 5 % of the load.
- **Calculate for one channel**, with the ratings per channel and all channels driven.

## Impedance: the load on the amplifier

An amplifier sets a voltage, and the impedance of the speaker decides how much current flows: `current = voltage / impedance`. Half the
impedance asks for twice the current. The output stage has to supply it, and gets hotter.

### Nominal is not the minimum

The "8 ohm" on the label is the **nominal** impedance, a rounded class. The real one changes with frequency: it peaks at a resonance and dips
elsewhere. **The dip decides whether the amplifier is safe.** IEC 60268-5 allows it to go down to 80 % of the nominal value, so the advisor
assumes `0.8 x nominal` unless you give the real one with `--speaker-min-impedance`.

One speaker on a channel, with the assumed dip:

| Speaker | Assumed minimum | Amplifier for 8 ohm or more | For 6 ohm or more | For 4 ohm or more | For 2 ohm or more |
|---|---|---|---|---|---|
| 8 ohm | 6.4 ohm | FAIL | PASS | PASS | PASS |
| 6 ohm | 4.8 ohm | FAIL | FAIL | PASS | PASS |
| 4 ohm | 3.2 ohm | FAIL | FAIL | **FAIL** | PASS |

This table is about the load only. The power has to fit too.

**A single 4 ohm speaker fails on an amplifier with a minimum of 4 ohm.** That surprises people, and it is deliberately strict. Many makers
mean "speakers with a *nominal* impedance of 4 ohm" when they print "4 ohm minimum". So:

1. Look for the minimum impedance in the data sheet or in a measurement of the speaker, and enter it. If it is 4 ohm or more, the check passes.
2. Otherwise ask the maker of the amplifier, or read the manual, whether 4 ohm nominal speakers are allowed.
3. **Do not enter a lower amplifier minimum just to get a PASS.** The reverse also happens: some speakers dip below the 80 %. A
   measured value always beats the assumption.

A minimum above the nominal impedance is refused, because it would hide an overload.

### Overload or short circuit

The advisor compares the minimum of the whole load with the minimum of the amplifier:

| `overload_severity` | When | What to expect |
|---|---|---|
| `none` | At or above the minimum | The load is allowed |
| `overload` | Below the minimum | The amplifier can overheat or shut down |
| `short_circuit` | Below **half** of the minimum | Close to a short circuit for the amplifier |

Both troubles are a `FAIL`. No option turns it off, and the resistance of the cable does not count as protection. Do not rely on the
protection circuit either: it may trip, it may trip only when it is loud, or it may not be there. "It has worked so far" often means "it was
never loud on a hot day".

## Series, parallel and the traps

```text
parallel: plus to plus, minus to minus     1 / Z = 1 / Z1 + 1 / Z2 + ...     impedance goes DOWN
series:   one after the other              Z = Z1 + Z2 + ...                 impedance goes UP
series_parallel: strings in series, and the strings in parallel

parallel                 series                    series_parallel, 2 per string

(+)--+------+            (+)---[ + A - ]--+        (+)--+--[ + A - ]--[ + B - ]--+
     |+     |+                            |             |                        |
     A      B            (-)---[ - B + ]--+             +--[ + C - ]--[ + D - ]--+
     |-     |-                                                                   |
(-)--+------+                                      (-)---------------------------+
```

Identical speakers on **one channel** of an amplifier for **4 ohm or more**, with the assumed dip of 80 %:

| Speakers | Wiring | Nominal | Minimum | Severity | Load |
|---|---|---|---|---|---|
| Two of 4 ohm | `parallel` | 2 ohm | 1.6 ohm | `short_circuit` | **FAIL** |
| Two of 4 ohm | `series` | 8 ohm | 6.4 ohm | `none` | PASS |
| Two of 8 ohm | `parallel` | 4 ohm | 3.2 ohm | `overload` | **FAIL** |
| Two of 8 ohm | `series` | 16 ohm | 12.8 ohm | `none` | PASS |
| Three of 8 ohm | `parallel` | 2.67 ohm | 2.13 ohm | `overload` | **FAIL** |
| Four of 8 ohm | `parallel` | 2 ohm | 1.6 ohm | `short_circuit` | **FAIL** |
| Four of 8 ohm | `series` | 32 ohm | 25.6 ohm | `none` | PASS, but little power |
| Four of 8 ohm | `series_parallel` | 8 ohm | 6.4 ohm | `none` | PASS |
| Four of 4 ohm | `series_parallel` | 4 ohm | 3.2 ohm | `overload` | **FAIL** |

On an amplifier for **8 ohm or more**, even the two 4 ohm speakers in series fail: they are 8 ohm nominal, but dip to 6.4 ohm.

[From Python](#from-python) has the few lines that calculate these rows.

### What the advisor recommends

If another wiring of the same speakers fits, the advisor names the one with the lowest impedance that the amplifier can still drive. If none
does, it says so. Two 8 ohm speakers in parallel:

```sh
python3 examples/amp-matching/verify_amp_match.py --speaker-count 2 | sed -n '/^The same speakers/,/^Cross-checks/p'
```

```text
The same speakers, wired differently (> is the selected one):
    Wiring                                 Nominal     Minimum  Overload       Load
  > parallel                              4.00 ohm    3.20 ohm  overload       FAIL
    series                               16.00 ohm   12.80 ohm  none           PASS

Checks:
  [FAIL] load_impedance: The load drops to 3.20 ohm, below the 4 ohm minimum of the amplifier. The amplifier can overheat or shut down.
  [PASS] amplifier_power: The power suits the rating of every speaker.
  [PASS] headroom: There is enough power for 80 dB SPL with peaks 12 dB higher.
  [PASS] cable: The cable loses 0.17 dB.

Violations:
  - The load drops to 3.20 ohm, below the 4 ohm minimum of the amplifier. The amplifier can overheat or shut down.

Warnings:
  none

Recommendations:
  - Wire the speakers series: that has a minimum of 12.80 ohm.

Cross-checks:
```

Four of them. The `grep` keeps only the interesting lines:

```sh
python3 examples/amp-matching/verify_amp_match.py --speaker-count 4 | grep -E '^    (parallel|series)|^  > |^  - Wire|^Result'
```

```text
  > parallel                              2.00 ohm    1.60 ohm  short_circuit  FAIL
    series                               32.00 ohm   25.60 ohm  none           PASS
    series_parallel (2 per string)        8.00 ohm    6.40 ohm  none           PASS
  - Wire the speakers series_parallel with 2 speakers in each string: that has a minimum of 6.40 ohm.
Result: FAIL
```

A single 4 ohm speaker cannot be rewired, so only other hardware helps:

```sh
python3 examples/amp-matching/verify_amp_match.py --speaker-impedance 4 | sed -n '/^Violations/,/^Cross-checks/p'
```

```text
Violations:
  - The load drops to 3.20 ohm, below the 4 ohm minimum of the amplifier. The amplifier can overheat or shut down.

Warnings:
  none

Recommendations:
  - Use speakers with a higher impedance or an amplifier rated for a lower one.

Cross-checks:
```

### Traps

- **Speakers A + B.** On many receivers, "A+B" connects both pairs in parallel. Two 8 ohm pairs are then a 4 ohm load on every channel. Some
  put them in series instead. The manual says which, and often asks for a higher impedance in this mode.
- **Daisy chains are parallel.** Going on from the terminals of one speaker to the next, plus to plus, is not "in series".
- **Different speakers in series** get a warning. The impedance of each one changes the frequency response of the other. Put only
  identical speakers in series.
- **Series raises the output impedance that each speaker sees**, because the other speaker is in the way. The bass is less controlled. If
  you can, give each speaker a channel of its own instead.
- **Reversed polarity.** With one of two speakers reversed the bass cancels. The impedance looks right, so no check finds it.
- **Dual voice coils.** A subwoofer with two 4 ohm coils is 2 ohm in parallel and 8 ohm in series. Enter each coil as one speaker, with half the
  power rating of the driver.
- **Never connect two amplifier outputs together**, and do not join the minus terminals of two channels. Many Class-D and all bridged outputs
  drive the minus terminal too: it is not ground.
- **Volume controls and speaker selectors** have impedance rules of their own. This page does not cover them.

## Power, clipping and heat

### Which watts count

- **Continuous (RMS) power** is what the voice coil can turn into heat for a long time. Compare this one.
- **Peak power** is for moments. If the speaker has no such rating, the advisor assumes twice the RMS rating.
- **The power depends on the load.** The advisor interpolates between the 8 ohm and the 4 ohm rating. Above 8 ohm, the power halves when the
  impedance doubles: that is why four speakers in series play quietly.
- **Watts are not loudness.** Twice the power is 3 dB. Sensitivity and distance often matter more: 3 dB more sensitivity does the same as
  an amplifier twice as strong.

### Crest factor

Music has short peaks far above its average. The difference is the crest factor, and `--crest-factor` is 12 dB by default. The amplifier must
have the power for the **peaks**, and the coil gets the heat of the **average**:

| Crest factor | Peak power over average power | Typical for |
|---|---|---|
| 6 dB | 4 times | Heavily compressed music, sustained bass |
| 12 dB | 15.8 times | Much popular music; the default |
| 20 dB | 100 times | Recordings with wide dynamics |

So the default preset needs only 1.2 W on average for 80 dB SPL at 2.5 m, but 19.8 W for the peaks. With 20 dB, the same level needs 124.7 W, and
the 50 W amplifier clips.

### Why a small amplifier burns tweeters

An amplifier that is asked for more voltage than it has cuts off the tops of the waves. Two things happen:

1. **The clipped wave has new harmonics at high frequencies.** The passive crossover sends them to the tweeter, which takes only a small part of
   the rated power of the whole speaker.
2. **The average rises.** Turned up further, the peaks stay where they are and everything else gets louder. At the extreme, a sine becomes a
   square wave with **twice the power**. So an "18 W" amplifier can deliver more than 18 W, with the treble up as well.

The small amplifier is not the danger, the volume knob is. 18 W are fine as long as they do not clip. A stronger amplifier with unused headroom is
often safer than a weak one at its limit, **if nobody uses the headroom to play louder**.

Digital clipping before the amplifier does the same harm. See [gain staging](gain-staging-and-limiter-guide.md#what-kills-a-driver).

### Heat and thermal compression

Most of the power of the amplifier heats the voice coil and only a small part becomes sound. The resistance of copper rises by about 0.4 % per
degree Celsius. A coil that is 100 degrees hotter has therefore about 40 % more resistance, takes less power from the same voltage and plays
quieter. This is **thermal compression**. It is a trap: the sound gets duller and quieter, somebody turns up, and the coil gets hotter still.

- If a speaker gets quieter during a loud evening, **turn down**, not up.
- A smell of hot varnish means stop at once.
- The advisor does not calculate the temperature. It compares watts with ratings, and real levels are a little lower than its numbers when
  the coil is hot.

### The limits of the advisor

| Power that one speaker can get | `amplifier_power` |
|---|---|
| Up to 1.5 times its RMS rating | `PASS`, if it is not above its peak rating |
| More than 1.5 times, or more than its peak rating | `WARN`: the voice coil can overheat |
| More than 4 times | `FAIL` |
| Less than 0.5 times, **and no target level** | `WARN`: it may clip before it is loud |

- **With a target level, the `headroom` check replaces the 0.5 rule.** It knows how much power you really need. The script always has a target, so
  you see the 0.5 rule only [from Python](#too-weak-without-a-target).
- `headroom` warns if the **peaks** do not fit into the amplifier or the peak rating of the speakers. It fails if not even the **average** fits.
- A value exactly on a limit is still on the better side.
- Below the lowest power rating of the amplifier, the level is calculated with its current, but the heat with its full voltage. So
  the check can be stricter than the printed power ratio. If the amplifier allows such a load, there is a warning that the rating is missing. [Details](../amp-matching.md#power).

The PA preset with weaker speakers. First 250 W RMS, then 100 W:

```sh
python3 examples/amp-matching/verify_amp_match.py --preset pro-pa-garage-mains --speaker-rms-watts 250 | grep -E 'Power ratio|\[WARN|\[FAIL|^Result'
```

```text
  Power ratio:             1.95 times the rating
  [WARN] amplifier_power: speakers[0]: can get 487.2 W, 1.9 times its continuous rating of 250 W: the voice coil can overheat.
Result: WARN
```

```sh
python3 examples/amp-matching/verify_amp_match.py --preset pro-pa-garage-mains --speaker-rms-watts 100 | grep -E 'Power ratio|\[WARN|\[FAIL|^Result'
```

```text
  Power ratio:             4.87 times the rating
  [FAIL] amplifier_power: speakers[0]: can get 487.2 W, 4.9 times its continuous rating of 100 W and above its peak rating: the voice coil can overheat.
  [WARN] headroom: 95 dB SPL with peaks 12 dB higher needs 250.0 W, above the peak rating of the speakers (200.0 W together).
Result: FAIL
```

## Speaker wire

The wire is a resistor between the amplifier and the speaker. The current goes there **and back**, so a run of 10 m has 20 m of conductor.

```text
loss in dB      = 20 * log10(1 + wire resistance / load impedance)
damping factor  = load impedance / (output impedance of the amplifier + wire resistance)
```

- **A smaller AWG number is a thicker wire.** Three numbers less are about half the resistance.
- **A low load needs thicker wire.** The same wire takes twice as large a share of 4 ohm as of 8 ohm.
- **The wire usually limits the damping factor**, not the amplifier. A "damping factor of 500" does not survive 10 m of thin wire. The advisor
  warns below 10, where the bass is less controlled.
- **The response changes too.** The wire takes more where the impedance dips. The advisor warns above 0.5 dB.
- **CCA** (copper-clad aluminum) has about 60 % more resistance. Buy copper.

The longest run, one way, that stays within 0.5 dB and 5 % of the load:

```sh
python3 - <<'PY'
from garage_audio.amp_matching import calculate_cable_loss

for awg in (18, 16, 14, 12):
    longest = [calculate_cable_loss(awg, 5, load_impedance_ohm=ohm)['cable']['max_length_m'] for ohm in (8, 6, 4)]
    print(f'{awg} AWG   8 ohm: {longest[0]:4.1f} m   6 ohm: {longest[1]:4.1f} m   4 ohm: {longest[2]:4.1f} m')
PY
```

```text
18 AWG   8 ohm:  9.5 m   6 ohm:  7.2 m   4 ohm:  4.8 m
16 AWG   8 ohm: 15.2 m   6 ohm: 11.4 m   4 ohm:  7.6 m
14 AWG   8 ohm: 24.1 m   6 ohm: 18.1 m   4 ohm: 12.1 m
12 AWG   8 ohm: 38.4 m   6 ohm: 28.8 m   4 ohm: 19.2 m
```

With an amplifier of low damping factor, the warning about damping can come earlier. A 4 ohm speaker at the end of 15 m of 18 AWG:

```sh
python3 examples/amp-matching/verify_amp_match.py --speaker-impedance 4 --amp-min-impedance 2 --awg 18 --cable-length 15 | sed -n '/^Warnings/,/^Cross-checks/p'
```

```text
Warnings:
  - The cable has 0.628 ohm, 15.7 % of the load, and loses 1.27 dB; the limits are 5 % and 0.5 dB.
  - The cable resistance changes the frequency response by 1.22 dB.
  - The effective damping factor is only 5.6, so the bass is less controlled.

Recommendations:
  - Use 13 AWG copper or thicker for this run.

Cross-checks:
```

If shops do not sell the recommended gauge, take the next thicker one: 12 AWG instead of 13.

**Two advisors look at the wire.** The verdict of the script is that of `amp_matching`, which judges the loss at the nominal impedance. As a
cross-check it also asks `garage_audio.cabling_advisor`, which judges at the minimum impedance and is therefore usually stricter about the loss. The resistance must agree;
the verdicts may differ, and then the stricter one is the better advice. The cabling advisor also knows about
[jackets for cables in walls](../cabling-advisor.md#safety-rules). **Neither of them clears a wire for its current or for your local code.**

At the terminals: no loose strands, the plus side marked at both ends, and a gentle pull on every connection. One strand across a binding post is a
short circuit.

## Practical garage pairings

Classes of equipment, not product tips. The numbers in the data sheet decide.

| Amplifier | Good for | Usual trap |
|---|---|---|
| [Compact Class-D](#compact-class-d-desktop-amplifier) | Workbench, one pair of bookshelf speakers | The power supply limits the watts |
| [2.1 amplifier or AVR](#21-integrated-amplifier-or-avr) | One room, one pair and a subwoofer | A minimum of 6 or 8 ohm; A+B |
| [PA power amplifier](#pa-power-amplifier) | Large garage, PA speakers | More power than the speaker takes; bridge mode |
| [Subwoofer amplifier](#dedicated-subwoofer-amplifier) | A passive subwoofer | Low impedance, sustained power |

### Compact Class-D desktop amplifier

Start with `class-d-bookshelf`.

- **Look at the power supply.** The large number on the box is often for 4 ohm, a higher supply voltage and 10 % distortion. The supply
  that comes with it may allow much less. Its volts times amperes are more than all channels together can deliver for long.
- Use the rating at 1 % distortion or less, with the supply that you have.
- One pair of 8 ohm speakers is the natural load. A second pair in parallel is not.
- Keep air around it. A small case on a hot shelf or full of sawdust shuts down early.

### 2.1 integrated amplifier or AVR

- **The minimum is often 6 or 8 ohm**, and can differ between the channels and between A, B and A+B. It is printed at the terminals or in the manual.
- An impedance switch or menu usually lowers the voltage, so that the amplifier stays cool. It does not add current. Then use the power ratings
  for that setting.
- AVR ratings are often for one or two channels driven. With all of them, there is less.
- The subwoofer output of an AVR is usually a line output for an active subwoofer. A 2.1 amplifier can have a real power output for a passive one: that is a
  separate channel with its own rating and minimum. Check it with a second run.

6 ohm speakers on an amplifier for 6 ohm or more look like a perfect match, but the dip is 4.8 ohm:

```sh
python3 examples/amp-matching/verify_amp_match.py --amp-min-impedance 6 --speaker-impedance 6 | sed -n '/^Violations/,/^Cross-checks/p'
```

```text
Violations:
  - The load drops to 4.80 ohm, below the 6 ohm minimum of the amplifier. The amplifier can overheat or shut down.

Warnings:
  - There is no power rating below 8 ohm, so only the current of that rating is counted for the level, but its full voltage for the heat in the speakers.

Recommendations:
  - Use speakers with a higher impedance or an amplifier rated for a lower one.
  - Add the power rating of the amplifier for the lower impedance if it has one.

Notes:
  - The 4 ohm rating of the preset was left out, because the amplifier takes no load that low.

Cross-checks:
```

The script leaves out the 4 ohm rating of the preset here, because such an amplifier has none. That is what the note says.

### PA power amplifier

Start with `pro-pa-garage-mains`.

- **It can destroy a home speaker in seconds.** Compare the RMS ratings and set a limiter for the speaker. See
  [gain staging and the limiter](gain-staging-and-limiter-guide.md).
- "Program" or "peak" on a PA speaker is commonly 2 or 4 times its continuous power. Enter the continuous one.
- **Bridge mode doubles the lowest load.** In bridge mode, each half of the amplifier sees half of the speaker's impedance. Many amplifiers for
  4 ohm per channel take no less than 8 ohm bridged. Enter the bridged power and the bridged minimum, never those per channel.
- Many are stable at 2 ohm, but then they run hot, draw a lot of current from the wall and need thick wire.
- Fans suck in sawdust. Clean the filters with the amplifier unplugged.

### Dedicated subwoofer amplifier

- Passive subwoofers are often 4 ohm or have two coils. **Look for an amplifier rated below 4 ohm**, or for the real minimum of the driver in its
  cabinet.
- **Bass is sustained.** Use a smaller crest factor, such as 6 dB, and stay near the RMS rating.
- Watts do not tell you about excursion. A ported subwoofer needs a high-pass filter, whatever this script says. See
  [subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md).
- An **active** subwoofer has its amplifier inside. Its load is not your problem, and this page does not apply.

A 4 ohm subwoofer for 400 W RMS on an amplifier for 2 ohm or more:

```sh
python3 examples/amp-matching/verify_amp_match.py --preset pro-pa-garage-mains \
  --amp-watts-8ohm 300 --amp-watts-4ohm 500 --amp-min-impedance 2 \
  --speaker-impedance 4 --speaker-rms-watts 400 --sensitivity 90 \
  --crest-factor 6 --target-spl 95 --distance 4 --awg 12 --cable-length 5 | grep -E 'impedance:  |Power ratio|Needed|Headroom|\[|^Result'
```

```text
  amp-min-impedance:       2   (given)
  speaker-impedance:       4   (given)
  Nominal impedance:       4.00 ohm
  Minimum impedance:       3.20 ohm (assumed)
  Power ratio:             1.22 times the rating
  Needed for the target:   50.6 W average, 201.4 W on peaks
  Headroom:                +3.9 dB
  [PASS] load_impedance: The load stays at or above 3.20 ohm.
  [PASS] amplifier_power: The power suits the rating of every speaker.
  [PASS] headroom: There is enough power for 95 dB SPL with peaks 6 dB higher.
  [PASS] cable: The cable loses 0.11 dB.
  [AGREES] audit: the verdict of the audit is pass
  [AGREES] cable: 0.052 ohm by cabling_advisor, whose verdict is suitable
  [AGREES] headroom: +3.9 dB by loudness_planner
Result: PASS
```

With `--amp-min-impedance 4` the same system fails, because of the dip to 3.2 ohm.

## Use the script

You need Python 3.13 or newer and a checkout. Run every command from its root.

```sh
python3 examples/amp-matching/verify_amp_match.py                          # the default preset
python3 examples/amp-matching/verify_amp_match.py --list-presets
python3 examples/amp-matching/verify_amp_match.py --preset pro-pa-garage-mains
python3 examples/amp-matching/verify_amp_match.py --preset pro-pa-garage-mains --target-spl 100 --json
python3 examples/amp-matching/verify_amp_match.py --help
```

### Presets

| Preset | What it is | Verdict |
|---|---|---|
| `class-d-bookshelf` | The default. 50 W at 8 ohm, one 8 ohm bookshelf speaker on each channel | `PASS` |
| `pro-pa-garage-mains` | 500 W at 8 ohm, one 8 ohm PA speaker for 350 W RMS on each channel | `PASS` |
| `parallel-2ohm-overload` | **What not to do:** two 4 ohm speakers in parallel on an amplifier for 4 ohm or more | `FAIL` |
| `underpowered-clip-risk` | 18 W and insensitive speakers, asked for 82 dB SPL at 4 m | `WARN` |

### Your own values

Start from the preset that is closest, and replace **every** value that differs. What you do not give stays that of the preset; the output lists all
of them and marks yours with `(given)`.

| Option | Value |
|---|---|
| `--amp-watts-8ohm W` | Continuous power of one channel at 8 ohm |
| `--amp-watts-4ohm W` | The same at 4 ohm. At most 2.1 times the 8 ohm rating |
| `--amp-min-impedance OHM` | Lowest load that the amplifier takes, 0.5 to 8 ohm |
| `--speaker-rms-watts W` | Continuous rating of **one** speaker |
| `--speaker-impedance OHM` | Nominal impedance of one speaker |
| `--speaker-min-impedance OHM` | Its lowest impedance. Without it, 0.8 times the nominal one |
| `--sensitivity DB` | Of one speaker, at **1 W** and 1 m. For a 4 ohm speaker specified at 2.83 V, subtract 3 dB |
| `--speaker-count N` | Speakers on this one channel |
| `--wiring` | `parallel`, `series` or `series_parallel` |
| `--speakers-per-string N` | Only for `series_parallel`; default 2 |
| `--target-spl DB` | Wanted **average** level at the listener |
| `--distance M` | From the speakers to the listener, in metres |
| `--crest-factor DB` | How far the peaks are above the average |
| `--awg N` | Wire gauge, 10 to 22 |
| `--cable-length M` | Length of the wire **one way**, in metres |

Also `--preset NAME`, `--list-presets`, `--json` and `--help`.

**The 4 ohm rating matters for every load below 8 ohm.** If the data sheet has none, do not leave that of the preset in place and do not guess: a guess
that is too low hides an overheating voice coil. Use [Python](#from-python), where you can leave `rated_power_4ohm_w` out, and the advisor takes the
careful value for the level and for the heat. With a minimum above 4 ohm, the script drops the preset's 4 ohm rating by itself.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. Read every warning |
| 1 | `FAIL`. Do not connect it like this |
| 2 | An option is invalid or does not fit. One line on standard error that starts with `error:` |

The script also repeats the calculation in other modules: the audit of `amp_matching`, the cabling advisor and the loudness planner. `[AGREES]` means
the same number. A `[DIFFERS]` makes the result a `FAIL`. `[SKIPPED]` means that the module does not take these values, for example more than two
speakers in the loudness planner, and does not count.

## Examples

All output on this page is from real runs. Where a command ends in `grep` or `sed`, that is what shortens the output, and
`${PIPESTATUS[0]}` is the exit status of the script and not of the filter.

### List the presets

```sh
python3 examples/amp-matching/verify_amp_match.py --list-presets; echo "exit status $?"
```

```text
class-d-bookshelf       PASS  Small Class-D amplifier with one 8 ohm bookshelf speaker on each channel (default)
pro-pa-garage-mains     PASS  PA amplifier with one 8 ohm PA speaker on each channel
parallel-2ohm-overload  FAIL  UNSAFE example: two 4 ohm speakers in parallel on one channel of a 4 ohm receiver
underpowered-clip-risk  WARN  18 W amplifier with insensitive speakers and a demanding target level
exit status 0
```

### Class-D and bookshelf speakers: PASS

The whole output, once:

```sh
python3 examples/amp-matching/verify_amp_match.py; echo "exit status $?"
```

```text
Amp Match Check: class-d-bookshelf
Small Class-D amplifier with one 8 ohm bookshelf speaker on each channel

Inputs, for one channel:
  amp-watts-8ohm:          50
  amp-watts-4ohm:          80
  amp-min-impedance:       4
  speaker-rms-watts:       60
  speaker-impedance:       8
  sensitivity:             87
  speaker-count:           1
  wiring:                  parallel
  target-spl:              80
  distance:                2.5
  crest-factor:            12
  awg:                     16
  cable-length:            3

Load:
  Wiring:                  parallel, speakers: 1
  Nominal impedance:       8.00 ohm
  Minimum impedance:       6.40 ohm (assumed)
  Amplifier minimum:       4.00 ohm
  Overload severity:       none

Power:
  Amplifier delivers:      49.5 W (limited by: voltage)
  Speakers receive:        49.0 W together, 49.0 W each
  Speaker rating:          60.0 W continuous each
  Power ratio:             0.82 times the rating
  Needed for the target:   1.2 W average, 19.8 W on peaks

Level at 2.5 m:
  Target:                  80 dB SPL average, 92 dB on peaks
  Loudest average:         83.9 dB SPL
  Loudest peaks:           95.9 dB SPL
  Headroom:                +3.9 dB

Cable:
  Run:                     16 AWG copper, 3 m one way
  Resistance:              0.079 ohm, 1.0 % of the load
  Loss:                    0.09 dB
  Damping factor:          50.3 at the speakers

Checks:
  [PASS] load_impedance: The load stays at or above 6.40 ohm.
  [PASS] amplifier_power: The power suits the rating of every speaker.
  [PASS] headroom: There is enough power for 80 dB SPL with peaks 12 dB higher.
  [PASS] cable: The cable loses 0.09 dB.

Violations:
  none

Warnings:
  none

Recommendations:
  none

Cross-checks:
  [AGREES] audit: the verdict of the audit is pass
  [AGREES] cable: 0.079 ohm by cabling_advisor, whose verdict is suitable
  [AGREES] headroom: +3.9 dB by loudness_planner

Safety note: Read-only: nothing was played or applied. Switch the amplifier off before changing any wiring.
Result: PASS
exit status 0
```

How to read it:

- **Load.** 6.4 ohm are above the 4 ohm of the amplifier. The word `(assumed)` tells you to look for the real value.
- **Power.** The speaker can get 0.82 times its rating, so even the full power of the amplifier does not overheat it, as long as it does not clip.
- **Level.** 3.9 dB remain above the target. That is not a lot: 84 dB average is the end.

### PA amplifier and speakers: PASS

```sh
python3 examples/amp-matching/verify_amp_match.py --preset pro-pa-garage-mains | sed -n '/^Load/,$p'; echo "exit status ${PIPESTATUS[0]}"
```

```text
Load:
  Wiring:                  parallel, speakers: 1
  Nominal impedance:       8.00 ohm
  Minimum impedance:       6.40 ohm (assumed)
  Amplifier minimum:       4.00 ohm
  Overload severity:       none

Power:
  Amplifier delivers:      493.6 W (limited by: voltage)
  Speakers receive:        487.2 W together, 487.2 W each
  Speaker rating:          350.0 W continuous each
  Power ratio:             1.39 times the rating
  Needed for the target:   15.8 W average, 250.0 W on peaks

Level at 5 m:
  Target:                  95 dB SPL average, 107 dB on peaks
  Loudest average:         97.9 dB SPL
  Loudest peaks:           109.9 dB SPL
  Headroom:                +2.9 dB

Cable:
  Run:                     12 AWG copper, 10 m one way
  Resistance:              0.104 ohm, 1.3 % of the load
  Loss:                    0.11 dB
  Damping factor:          43.4 at the speakers

Checks:
  [PASS] load_impedance: The load stays at or above 6.40 ohm.
  [PASS] amplifier_power: The power suits the rating of every speaker.
  [PASS] headroom: There is enough power for 95 dB SPL with peaks 12 dB higher.
  [PASS] cable: The cable loses 0.11 dB.

Violations:
  none

Warnings:
  none

Recommendations:
  none

Cross-checks:
  [AGREES] audit: the verdict of the audit is pass
  [AGREES] cable: 0.104 ohm by cabling_advisor, whose verdict is suitable
  [AGREES] headroom: +2.9 dB by loudness_planner

Safety note: Read-only: nothing was played or applied. Switch the amplifier off before changing any wiring.
Result: PASS
exit status 0
```

It passes at 1.39 times the rating, below the limit of 1.5. **It is still more than the speaker takes continuously**: a sine, feedback or clipping at
full volume can burn it. Use a limiter. And 95 dB average is loud enough to damage hearing, so protect your ears.

### Two 4 ohm speakers in parallel: FAIL

```sh
python3 examples/amp-matching/verify_amp_match.py --preset parallel-2ohm-overload | sed -n '/^Load/,$p'; echo "exit status ${PIPESTATUS[0]}"
```

```text
Load:
  Wiring:                  parallel, speakers: 2
  Nominal impedance:       2.00 ohm
  Minimum impedance:       1.60 ohm (assumed)
  Amplifier minimum:       4.00 ohm
  Overload severity:       short_circuit

Power:
  Amplifier delivers:      83.3 W (limited by: current)
  Speakers receive:        80.0 W together, 40.0 W each
  Speaker rating:          100.0 W continuous each
  Power ratio:             0.40 times the rating
  Needed for the target:   3.6 W average, 56.8 W on peaks

Level at 3 m:
  Target:                  85 dB SPL average, 97 dB on peaks
  Loudest average:         86.5 dB SPL
  Loudest peaks:           98.5 dB SPL
  Headroom:                +1.5 dB

Cable:
  Run:                     14 AWG copper, 5 m one way
  Resistance:              0.083 ohm, 4.1 % of the load
  Loss:                    0.35 dB
  Damping factor:          12.3 at the speakers

The same speakers, wired differently (> is the selected one):
    Wiring                                 Nominal     Minimum  Overload       Load
  > parallel                              2.00 ohm    1.60 ohm  short_circuit  FAIL
    series                                8.00 ohm    6.40 ohm  none           PASS

Checks:
  [FAIL] load_impedance: The load drops to 1.60 ohm, below the 4 ohm minimum of the amplifier. This is close to a short circuit for the amplifier.
  [PASS] amplifier_power: The power suits the rating of every speaker.
  [PASS] headroom: There is enough power for 85 dB SPL with peaks 12 dB higher.
  [PASS] cable: The cable loses 0.35 dB.

Violations:
  - The load drops to 1.60 ohm, below the 4 ohm minimum of the amplifier. This is close to a short circuit for the amplifier.

Warnings:
  none

Recommendations:
  - Wire the speakers series: that has a minimum of 6.40 ohm.

Cross-checks:
  [AGREES] audit: the verdict of the audit is fail
  [AGREES] cable: 0.083 ohm by cabling_advisor, whose verdict is improve
  [AGREES] headroom: +1.5 dB by loudness_planner

Safety note: Read-only: nothing was played or applied. Switch the amplifier off before changing any wiring.
Result: FAIL
exit status 1
```

Power, headroom and wire all pass, which is why this mistake is so common: at low volume it seems to work. One failed check is enough.

### The same speakers in series: PASS

```sh
python3 examples/amp-matching/verify_amp_match.py --preset parallel-2ohm-overload --wiring series | sed -n '/^Load/,$p'; echo "exit status ${PIPESTATUS[0]}"
```

```text
Load:
  Wiring:                  series, speakers: 2
  Nominal impedance:       8.00 ohm
  Minimum impedance:       6.40 ohm (assumed)
  Amplifier minimum:       4.00 ohm
  Overload severity:       none

Power:
  Amplifier delivers:      99.0 W (limited by: voltage)
  Speakers receive:        98.0 W together, 49.0 W each
  Speaker rating:          100.0 W continuous each
  Power ratio:             0.49 times the rating
  Needed for the target:   3.6 W average, 56.8 W on peaks

Level at 3 m:
  Target:                  85 dB SPL average, 97 dB on peaks
  Loudest average:         87.4 dB SPL
  Loudest peaks:           99.4 dB SPL
  Headroom:                +2.4 dB

Cable:
  Run:                     14 AWG copper, 5 m one way
  Resistance:              0.083 ohm, 1.0 % of the load
  Loss:                    0.09 dB
  Damping factor:          49.1 at the speakers

The same speakers, wired differently (> is the selected one):
    Wiring                                 Nominal     Minimum  Overload       Load
    parallel                              2.00 ohm    1.60 ohm  short_circuit  FAIL
  > series                                8.00 ohm    6.40 ohm  none           PASS

Checks:
  [PASS] load_impedance: The load stays at or above 6.40 ohm.
  [PASS] amplifier_power: The power suits the rating of every speaker.
  [PASS] headroom: There is enough power for 85 dB SPL with peaks 12 dB higher.
  [PASS] cable: The cable loses 0.09 dB.

Violations:
  none

Warnings:
  none

Recommendations:
  none

Cross-checks:
  [AGREES] audit: the verdict of the audit is pass
  [AGREES] cable: 0.083 ohm by cabling_advisor, whose verdict is suitable
  [AGREES] headroom: +2.4 dB by loudness_planner

Safety note: Read-only: nothing was played or applied. Switch the amplifier off before changing any wiring.
Result: PASS
exit status 0
```

Nothing was bought. The load is four times as high, and by this calculation the pair is even a little louder than in parallel, because the
advisor never credits the amplifier with more current than at its lowest rating.

### Too weak for the target: WARN

```sh
python3 examples/amp-matching/verify_amp_match.py --preset underpowered-clip-risk | sed -n '/^Load/,$p'; echo "exit status ${PIPESTATUS[0]}"
```

```text
Load:
  Wiring:                  parallel, speakers: 1
  Nominal impedance:       8.00 ohm
  Minimum impedance:       6.40 ohm (assumed)
  Amplifier minimum:       4.00 ohm
  Overload severity:       none

Power:
  Amplifier delivers:      17.7 W (limited by: voltage)
  Speakers receive:        17.4 W together, 17.4 W each
  Speaker rating:          60.0 W continuous each
  Power ratio:             0.29 times the rating
  Needed for the target:   10.1 W average, 160.0 W on peaks

Level at 4 m:
  Target:                  82 dB SPL average, 94 dB on peaks
  Loudest average:         72.4 dB SPL
  Loudest peaks:           84.4 dB SPL
  Headroom:                -9.6 dB

Cable:
  Run:                     16 AWG copper, 5 m one way
  Resistance:              0.132 ohm, 1.6 % of the load
  Loss:                    0.14 dB
  Damping factor:          37.8 at the speakers

Checks:
  [PASS] load_impedance: The load stays at or above 6.40 ohm.
  [PASS] amplifier_power: The power suits the rating of every speaker.
  [WARN] headroom: 82 dB SPL with peaks 12 dB higher needs 160.0 W, above the peak rating of the speakers (120.0 W together). 82 dB SPL with peaks 12 dB higher needs 160.0 W, but only 17.4 W reach the speakers: the amplifier clips on peaks.
  [PASS] cable: The cable loses 0.14 dB.

Violations:
  none

Warnings:
  - 82 dB SPL with peaks 12 dB higher needs 160.0 W, above the peak rating of the speakers (120.0 W together).
  - 82 dB SPL with peaks 12 dB higher needs 160.0 W, but only 17.4 W reach the speakers: the amplifier clips on peaks.

Recommendations:
  - Lower the target level, sit closer, or use more or more sensitive speakers.
  - Lower the target level, sit closer, or use a stronger amplifier or more sensitive speakers.

Cross-checks:
  [AGREES] audit: the verdict of the audit is warn
  [AGREES] cable: 0.132 ohm by cabling_advisor, whose verdict is suitable
  [AGREES] headroom: -9.6 dB by loudness_planner

Safety note: Read-only: nothing was played or applied. Switch the amplifier off before changing any wiring.
Result: WARN
exit status 0
```

The average of 10.1 W fits, the peaks do not. **The exit status is 0, but this is the case that burns tweeters.** Here a larger amplifier alone does not
help, because the peaks are also above the peak rating of the speakers. Sit closer, play quieter, or use more sensitive speakers.

### 6 dB more: FAIL

```sh
python3 examples/amp-matching/verify_amp_match.py --preset underpowered-clip-risk --target-spl 88 | grep -E 'Needed|receive|Loudest|Headroom|\[|^Result'; echo "exit status ${PIPESTATUS[0]}"
```

```text
  Speakers receive:        17.4 W together, 17.4 W each
  Needed for the target:   40.2 W average, 637.0 W on peaks
  Loudest average:         72.4 dB SPL
  Loudest peaks:           84.4 dB SPL
  Headroom:                -15.6 dB
  [PASS] load_impedance: The load stays at or above 6.40 ohm.
  [PASS] amplifier_power: The power suits the rating of every speaker.
  [FAIL] headroom: 88 dB SPL with peaks 12 dB higher needs 637.0 W, above the peak rating of the speakers (120.0 W together). 88 dB SPL with peaks 12 dB higher needs 637.0 W, but only 17.4 W reach the speakers: the amplifier clips all the time.
  [PASS] cable: The cable loses 0.14 dB.
  [AGREES] audit: the verdict of the audit is fail
  [AGREES] cable: 0.132 ohm by cabling_advisor, whose verdict is suitable
  [AGREES] headroom: -15.6 dB by loudness_planner
Result: FAIL
exit status 1
```

6 dB more are four times the power. Now even the average of 40.2 W is above the 17.4 W that arrive.

### JSON

`--json` prints one object with everything: the inputs, the whole report of the advisor under `advisor`, `wiring_comparison`, `audit`, `cross_checks`
and `notes`. Here a filter picks a few fields:

```sh
python3 examples/amp-matching/verify_amp_match.py --preset parallel-2ohm-overload --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
short = {name: result[name] for name in ("preset", "applied", "status", "exit_code")}
short["load"] = result["advisor"]["load"]
short["recommendations"] = result["advisor"]["recommendations"]
short["audit"] = result["audit"]
print(json.dumps(short, indent=2))'; echo "exit status ${PIPESTATUS[0]}"
```

```text
{
  "preset": "parallel-2ohm-overload",
  "applied": false,
  "status": "FAIL",
  "exit_code": 1,
  "load": {
    "wiring": "parallel",
    "speaker_count": 2,
    "speakers_per_string": 1,
    "parallel_strings": 2,
    "nominal_impedance_ohm": 2.0,
    "min_impedance_ohm": 1.6,
    "max_impedance_ohm": 8.0,
    "min_impedance_assumed": true,
    "amp_min_impedance_ohm": 4.0,
    "amp_overload": true,
    "overload_severity": "short_circuit"
  },
  "recommendations": [
    "Wire the speakers series: that has a minimum of 6.40 ohm."
  ],
  "audit": {
    "verdict": "fail",
    "agrees": true,
    "violations": [
      "The load drops to 1.60 ohm, below the 4 ohm minimum of the amplifier. This is close to a short circuit for the amplifier."
    ],
    "warnings": []
  }
}
exit status 1
```

### Invalid input: exit status 2

One line, and no result:

```sh
python3 examples/amp-matching/verify_amp_match.py --speaker-impedance 0; echo "exit status $?"
```

```text
error: --speaker-impedance: must be a number from 0.1 to 1000 ohm
exit status 2
```

```sh
python3 examples/amp-matching/verify_amp_match.py --speaker-min-impedance 9; echo "exit status $?"
```

```text
error: --speaker-min-impedance: must not be above the nominal impedance
exit status 2
```

## From Python

The functions are in `garage_audio/amp_matching.py`. Run these from the root of the checkout too.

### Load of a wiring

```sh
python3 - <<'PY'
from garage_audio import amp_matching

for count, ohm, wiring in ((2, 4, 'parallel'), (2, 4, 'series'), (2, 8, 'parallel'), (2, 8, 'series'),
                           (3, 8, 'parallel'), (4, 8, 'parallel'), (4, 8, 'series'), (4, 8, 'series_parallel'),
                           (4, 4, 'series_parallel')):
    report = amp_matching.calculate_speaker_load([{'nominal_impedance_ohm': ohm, 'count': count}], wiring,
                                                 amp_min_impedance_ohm=4)
    load = report['load']
    print(f"{count} x {ohm} ohm {wiring:<16}{load['nominal_impedance_ohm']:6.2f} ohm, minimum "
          f"{load['min_impedance_ohm']:5.2f} ohm  {load['overload_severity']:<14}{report['verdict']}")
PY
```

```text
2 x 4 ohm parallel          2.00 ohm, minimum  1.60 ohm  short_circuit fail
2 x 4 ohm series            8.00 ohm, minimum  6.40 ohm  none          pass
2 x 8 ohm parallel          4.00 ohm, minimum  3.20 ohm  overload      fail
2 x 8 ohm series           16.00 ohm, minimum 12.80 ohm  none          pass
3 x 8 ohm parallel          2.67 ohm, minimum  2.13 ohm  overload      fail
4 x 8 ohm parallel          2.00 ohm, minimum  1.60 ohm  short_circuit fail
4 x 8 ohm series           32.00 ohm, minimum 25.60 ohm  none          pass
4 x 8 ohm series_parallel   8.00 ohm, minimum  6.40 ohm  none          pass
4 x 4 ohm series_parallel   4.00 ohm, minimum  3.20 ohm  overload      fail
```

### Too weak without a target

Without `target_spl_db`, `match_amplifier_power` compares the power with half of the rating. With one, it knows better:

```sh
python3 - <<'PY'
from garage_audio import amp_matching

amplifier = {'min_rated_impedance_ohm': 4, 'rated_power_8ohm_w': 18, 'rated_power_4ohm_w': 25}
speaker = {'nominal_impedance_ohm': 8, 'rms_power_w': 60, 'sensitivity_db_1w1m': 84}
for target in (None, 72, 82):
    report = amp_matching.match_amplifier_power(amplifier, [speaker], distance_m=4, target_spl_db=target)
    print(target, report['verdict'], report['power']['speakers'][0]['power_ratio'], report['spl']['headroom_db'])
    for text in report['warnings']:
        print('  -', text)
PY
```

```text
None warn 0.3 None
  - The amplifier delivers less than 0.5 times the continuous rating of every speaker, so it may clip before they are loud.
72 pass 0.3 0.511525
82 warn 0.3 -9.488475
  - 82 dB SPL with peaks 12 dB higher needs 160.0 W, above the peak rating of the speakers (120.0 W together).
  - 82 dB SPL with peaks 12 dB higher needs 160.0 W, but only 18.0 W reach the speakers: the amplifier clips on peaks.
```

### Wire

```sh
python3 - <<'PY'
from garage_audio import amp_matching

report = amp_matching.calculate_cable_loss(16, 10, load_impedance_ohm=4, amp_damping_factor=200)
cable = report['cable']
print(report['verdict'], f"{cable['resistance_ohm']:.3f} ohm, {cable['power_loss_db']:.2f} dB,",
      f"damping factor {cable['effective_damping_factor']:.1f}, use {cable['recommended_awg']} AWG")
PY
```

```text
warn 0.263 ohm, 0.55 dB, damping factor 13.2, use 14 AWG
```

### The whole system and its audit

`evaluate_amp_matching` does everything at once. `audit_amp_matching_plan` takes the same arguments as a dict, or a finished result. It calculates again and
does not trust a verdict in the plan. It never raises: what it cannot read is a violation.

```sh
python3 - <<'PY'
from garage_audio import amp_matching

amplifier = {'min_rated_impedance_ohm': 4, 'rated_power_8ohm_w': 100, 'rated_power_4ohm_w': 160}
speaker = {'nominal_impedance_ohm': 4, 'rms_power_w': 100, 'sensitivity_db_1w1m': 89, 'count': 2}
plan = {'amplifier': amplifier, 'speakers': [speaker], 'cable': {'awg': 14, 'length': 5}, 'distance_m': 3,
        'target_spl_db': 85}

for wiring in ('parallel', 'series'):
    system = amp_matching.evaluate_amp_matching(**plan, wiring=wiring)
    audit = amp_matching.audit_amp_matching_plan(system)
    print(wiring, system['verdict'], audit['verdict'], audit['recommendations'])

print('no wiring stated:', amp_matching.audit_amp_matching_plan(plan)['warnings'])
system['load']['min_impedance_ohm'] = 8.0       # a result that was changed by hand
print('changed result:', amp_matching.audit_amp_matching_plan(system)['violations'])
try:
    amp_matching.calculate_speaker_load([{'nominal_impedance_ohm': 0}])
except amp_matching.AmpMatchingError as error:
    print('refused:', error.code, '-', error)
PY
```

```text
parallel fail fail ['Wire the speakers series: that has a minimum of 6.40 ohm.']
series pass pass []
no wiring stated: ['The wiring is not stated; parallel, the lowest impedance, was assumed.']
changed result: ['load: does not match what the inputs of the plan give']
refused: invalid_argument - speakers[0].nominal_impedance_ohm: must be a number from 0.1 to 1000 ohm
```

An unsafe system is a result with the verdict `fail`, not an exception. Only values that cannot be used raise `AmpMatchingError`.

## Safety and limitations

### Before you connect

- [ ] Amplifier **off and unplugged**. Wait a few minutes. Then change the wires.
- [ ] Right terminals, right polarity, no loose strands, and nothing connected between two channels.
- [ ] Measure the load with a multimeter at the end of the wire, **disconnected from the amplifier**. It shows the DC resistance, usually a little below the nominal
      impedance: around 6 ohm for "8 ohm", around 3 for "4 ohm". Close to 0 is a short circuit; no reading is an open wire. A series capacitor also
      reads as open.
- [ ] Volume at minimum, then switch on, [amplifiers last](hardware-wiring-and-safety.md#3-power-up-amplifiers-last).
- [ ] Start quietly. Feel the amplifier after half an hour of normal listening: warm is fine, too hot to touch is not.

If it shuts down, do not keep resetting it. Switch it off, and look for a short circuit or too low a load.

### What this does not cover

- **A `PASS` means that the numbers fit**, not that the wiring is right.
- **Impedance is treated as a plain resistance.** Real speakers also shift the phase, and some are harder to drive than their impedance
  suggests. All dips are taken to be at the same frequency, which is the worst case.
- **Bridged amplifiers have their own ratings.** Use those for power and minimum load.
- **Data sheet ratings can be bursts**, or for one channel driven, 1 kHz only or 10 % distortion. Look for continuous power, all channels
  driven, over the whole range and at low distortion.
- **The tweeter is not judged on its own.** The rating is that of the whole speaker. Bi-amping needs [tweeter protection](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters).
- **No temperatures**: not of the coil, of the amplifier in a hot garage or of the wire.
- **70 V and 100 V lines, speaker selectors and tube amplifiers** follow other rules. A tube amplifier can be damaged when it runs without a load.
- **Hearing is not protected.** Long listening at 85 dB and above can damage it.

More: [limitations of the amplifier advisor](../amp-matching.md#limitations), [of the cabling advisor](../cabling-advisor.md#limitations) and
[of the loudness planner](../loudness-planner.md#limitations).

## Run the tests

```sh
python3 -m unittest examples/amp-matching/test_amp_match.py -v
```

## Where next

- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): the level before the amplifier
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md): cables, channels and the first switch-on
- [Subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): what watts do not tell about a subwoofer
- [Hardware buying guide](hardware-buying-guide.md#amplifiers): what to look for before you order
