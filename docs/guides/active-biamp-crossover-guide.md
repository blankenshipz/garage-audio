# Active bi-amp crossover commissioning and tweeter protection

You took the passive crossover out, or never built one, and now each driver has its own amplifier channel. This guide helps you check the
CamillaDSP crossover of such a 2-way speaker, with or without a subwoofer, **before a bare tweeter is connected to an amplifier for the first
time**. A small script checks the plan and prints a matching CamillaDSP snippet.

> **The one rule: no bare tweeter without both protections.** A DSP high-pass at 800 Hz or higher, usually much higher, **and** a
> non-polarized film capacitor in series with the tweeter. One without the other leaves a gap. See [Two protections](#two-protections).

> **Status:** the presets are **made-up example values** and every figure on this page is **calculated**. **Nothing here was measured, loaded
> into CamillaDSP or played on speakers.** A `PASS` means that the numbers fit together. It says nothing about your cables.

| You want to | Go to |
|---|---|
| Know what can destroy a tweeter | [Safety first](#safety-first) |
| Get a first answer | [Quick start](#quick-start) |
| See three garage builds with their reports | [Three builds](#three-builds) |
| Decide between passive and active | [Why active, and what it costs](#why-active-and-what-it-costs) |
| Choose the high-pass and calculate the capacitor | [Two protections](#two-protections) |
| Understand one line of the report | [The checks](#the-checks) |
| Use the YAML | [The CamillaDSP snippet](#the-camilladsp-snippet) |
| Switch on for the first time | [Before the first power-on](#before-the-first-power-on) |
| See a WARN, a FAIL and a refusal | [When it does not pass](#when-it-does-not-pass) |
| Look up a preset, an option or an exit code | [Reference](#reference) |
| Know what the script does not see | [Verifier limits](#verifier-limits) |

| File | What it is |
|---|---|
| [`verify_biamp_crossover.py`](../../examples/active-biamp/verify_biamp_crossover.py) | The verifier. Standard library only, no network, opens no audio device, writes nothing |
| [`test_biamp_crossover.py`](../../examples/active-biamp/test_biamp_crossover.py) | Its tests |

### How this differs from the bi-amp design guide

The [active bi-amp guide](active-biamp-guide.md) **designs** a system: it takes the ratings of drivers, amplifier and DAC, and works out
crossover, trims, capacitor and limiters. This page **checks** a plan that you already have, from that script, a forum, an agent or a running
configuration. They fit together: [design first, then verify](#verify-a-finished-design).

| | [`design_biamp_system.py`](../../examples/biamp/design_biamp_system.py) | This verifier |
|---|---|---|
| Crossover between 800 Hz and twice the tweeter resonance | Raised to the higher of both | Judged as stated: `WARN` or `FAIL`, depending on slope and ratio |
| 12 dB per octave slopes | Same floor as steep slopes | Needs more distance: 2.5 times the resonance for a `PASS` |
| Limiter ceilings | **Calculated** from watts, ohms and volts | Only the permitted range and the order of the ways |
| Voltage rating of the capacitor | Calculated | Not checked |
| Delay, slope mismatch, subwoofer | No | Checked |

## Safety first

- **A tweeter has a tiny voice coil.** Bass, a loud thump or direct current can burn it out in a moment, at a level that a woofer does not even
  notice.
- **Active means that software stands between the bass and the tweeter.** These mistakes and faults get past it:

| What goes wrong | DSP high-pass | Series capacitor |
|---|---|---|
| The configuration has no tweeter high-pass, or one that is too low | Is the mistake | Weakens the bass, by only 6 dB per octave |
| Woofer and tweeter cables are swapped, or the channel order is wrong | Does not help: it is on the other output | Weakens the bass |
| Another program plays straight to the DAC, past CamillaDSP | Does not help | Weakens the bass |
| The amplifier fails and puts DC on its output | Does not help: the fault is behind it | **Blocks it** |
| Thump when DAC or amplifier is switched | Does not help | Weakens it |

- **"Weakens" is not "saves".** A capacitor with its corner at 1105 Hz takes about 21 dB off a 100 Hz tone, but only about 8 dB off 500 Hz. That buys
  you time to reach the switch, no more.
- **Amplifiers go on last and off first**, always. Switch them off and unplug them before you touch the wiring.
- **Remove the metal links** between the tweeter and woofer terminals. With the links in place, two amplifier outputs are connected together.
- **A horn is loud.** 107 dB from one watt at one meter is dangerous for your ears, not only for the driver. Start with the volume down.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root, in Bash. Every output on this page is copied from a real run.
**Where a command ends in `sed`, `grep` or `tail`, it prints an excerpt of the report**, marked as such in the text. `${PIPESTATUS[0]}` is then
the exit status of the verifier.

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --list-presets; echo "exit status: $?"
```

```text
bookshelf-2way-lr4           PASS  DIY bookshelf speaker: 1 in dome and 6.5 in woofer on a 4-channel amplifier (default)
pa-horn-12in-three-car-shop  PASS  Three-car shop: compression driver on a horn, cut by 13 dB to match a 12 in woofer
active-2way-sub-usb-dac      PASS  Active 2-way speakers and a sub on a USB DAC with 6 or 8 outputs
lr2-inverted-tweeter         PASS  LR2 crossover with the tweeter inverted, as it has to be
lr2-not-inverted             WARN  LR2 crossover with normal polarity: a deep null at the crossover
no-protection-cap            WARN  A good DSP crossover, but nothing in the wire against DC or a swapped cable
tweeter-hpf-600hz            FAIL  What not to do: a large compression driver crossed over at 600 Hz, below the 800 Hz floor
no-tweeter-hpf               FAIL  What not to do: the tweeter gets the full range
dome-lr2-1000hz              FAIL  What not to do: a dome with an Fs of 650 Hz crossed over at 1000 Hz with only 12 dB per octave
party-without-limits         FAIL  What not to do: tweeter limiter at 0 dBFS and a play cap of 300 minutes
exit status: 0
```

Without options, the verifier checks `bookshelf-2way-lr4`, the [first build](#1-diy-bookshelf-on-a-4-channel-amplifier) below. To check your own
speaker, replace the values. An excerpt, the checks and the status:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --xo-hz 2800 --slope LR4 --tweeter-fs-hz 1100 --tweeter-ohm 4 --protection-cap-uf 33 \
  --tweeter-sens-db 92 --woofer-sens-db 87 --tweeter-delay-ms 0.06 --tweeter-limiter-dbfs -6 --woofer-limiter-dbfs -3 |
  sed -n '/^Checks:/,/^$/p; /^Status:/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Checks:
  [PASS] tweeter_highpass: The tweeter high-pass at 2800 Hz is within 800 to 8000 Hz.
  [PASS] tweeter_resonance: 2800 Hz is 2.55 x the Fs of 1100 Hz; LR4 (24 dB/octave) needs 2 x.
  [PASS] protection_cap: 33 uF into 4 ohm have a corner at 1206 Hz and cost 0.74 dB at the crossover, 1 to 2 octaves below it. It never replaces the high-pass.
  [PASS] sensitivity_trim: Cut-only and matched to the least sensitive driver: tweeter -5 dB, woofer 0 dB.
  [PASS] crossover_match: Both ways cross over at 2800 Hz with LR4.
  [PASS] summing_polarity: The normal tweeter polarity is right for LR4: the ways of LR4 are in phase, so neither is inverted, and the sum is 0 dB.
  [PASS] time_alignment: tweeter 0.06 ms, woofer 0 ms: none is negative or above 20 ms.
  [PASS] limiter: tweeter -6 dBFS, woofer -3 dBFS: within -12.0 to -0.1 dBFS.
  [PASS] limiter_order: The limiter of the more sensitive tweeter is not above that of the woofer.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

Status: PASS
exit status: 0
```

**Give every value of your system.** What you leave out comes from the preset, and the report does not warn you about that. It only lists what you did
change, under `Changed by options`.

## Three builds

All three are illustrations. Their numbers are typical of such drivers, but they belong to no real product.

### 1. DIY bookshelf on a 4-channel amplifier

A 1 inch dome and a 6.5 inch woofer over the workbench, a DAC with four outputs and one 4-channel amplifier: tweeter left, tweeter right, woofer
left, woofer right. The dome is 4 dB more sensitive and gets a 4 dB cut. The cut costs nothing but a number.

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset bookshelf-2way-lr4; echo "exit status: $?"
```

```text
Preset: bookshelf-2way-lr4 - DIY bookshelf speaker: 1 in dome and 6.5 in woofer on a 4-channel amplifier

  Topology                2way
  Tweeter high-pass       2500 Hz, LR4
  Good from               1800 Hz
  Tweeter Fs              900 Hz
  Woofer low-pass         2500 Hz, LR4
  Protection capacitor    24 uF, polypropylene_film, corner 1105 Hz
  Recommended capacitor   24 uF (exactly 23.58 uF)
  Tweeter                 90 dB, trim -4 dB, delay 0.08 ms, limiter -3 dBFS
  Woofer                  86 dB, trim 0 dB, delay 0 ms, limiter -1 dBFS
  Tweeter polarity        normal
  Play cap                120 minutes

Checks:
  [PASS] tweeter_highpass: The tweeter high-pass at 2500 Hz is within 800 to 8000 Hz.
  [PASS] tweeter_resonance: 2500 Hz is 2.78 x the Fs of 900 Hz; LR4 (24 dB/octave) needs 2 x.
  [PASS] protection_cap: 24 uF into 6 ohm have a corner at 1105 Hz and cost 0.78 dB at the crossover, 1 to 2 octaves below it. It never replaces the high-pass.
  [PASS] sensitivity_trim: Cut-only and matched to the least sensitive driver: tweeter -4 dB, woofer 0 dB.
  [PASS] crossover_match: Both ways cross over at 2500 Hz with LR4.
  [PASS] summing_polarity: The normal tweeter polarity is right for LR4: the ways of LR4 are in phase, so neither is inverted, and the sum is 0 dB.
  [PASS] time_alignment: tweeter 0.08 ms, woofer 0 ms: none is negative or above 20 ms.
  [PASS] limiter: tweeter -3 dBFS, woofer -1 dBFS: within -12.0 to -0.1 dBFS.
  [PASS] limiter_order: The limiter of the more sensitive tweeter is not above that of the woofer.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

Note: The values of the presets are made-up, illustrative examples; use those of your own system.
Note: The sums assume ideal drivers that are aligned in time. The protection capacitor also shifts the phase: measure with it in place.
Safety: Read-only: nothing was played, written or applied. Check every output at a low level before a tweeter is connected, and switch the amplifier off before you touch the wiring.
Status: PASS
exit status: 0
```

- **2500 Hz is well above the 1800 Hz** in the line `Good from`, which is twice the resonance of 900 Hz.
- **24 uF for a 6 ohm tweeter.** An 8 ohm tweeter at the same crossover needs 18 uF: the impedance counts as much as the frequency.
- **0.08 ms is 2.7 cm** of sound travel: here the dome is assumed to be that much closer to you than the woofer.
- **One amplifier for everything has one risk of its own:** all four outputs look the same. Label both ends of every cable.

### 2. PA horn and 12 inch woofer in a three-car shop

A compression driver on a horn carries over machines and distance, and is far more sensitive than any woofer. Here it is 107 dB against 94 dB.
That needs a cut of 13 dB, **never a 13 dB boost of the woofer**.

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset pa-horn-12in-three-car-shop; echo "exit status: $?"
```

```text
Preset: pa-horn-12in-three-car-shop - Three-car shop: compression driver on a horn, cut by 13 dB to match a 12 in woofer

  Topology                2way
  Tweeter high-pass       1600 Hz, LR4
  Good from               1000 Hz
  Tweeter Fs              500 Hz
  Woofer low-pass         1600 Hz, LR4
  Protection capacitor    27 uF, polypropylene_film, corner 737 Hz
  Recommended capacitor   27 uF (exactly 27.63 uF)
  Tweeter                 107 dB, trim -13 dB, delay 0.35 ms, limiter -6 dBFS
  Woofer                  94 dB, trim 0 dB, delay 0 ms, limiter -1 dBFS
  Tweeter polarity        normal
  Play cap                120 minutes

Checks:
  [PASS] tweeter_highpass: The tweeter high-pass at 1600 Hz is within 800 to 8000 Hz.
  [PASS] tweeter_resonance: 1600 Hz is 3.20 x the Fs of 500 Hz; LR4 (24 dB/octave) needs 2 x.
  [PASS] protection_cap: 27 uF into 8 ohm have a corner at 737 Hz and cost 0.84 dB at the crossover, 1 to 2 octaves below it. It never replaces the high-pass.
  [PASS] sensitivity_trim: Cut-only and matched to the least sensitive driver: tweeter -13 dB, woofer 0 dB.
  [PASS] crossover_match: Both ways cross over at 1600 Hz with LR4.
  [PASS] summing_polarity: The normal tweeter polarity is right for LR4: the ways of LR4 are in phase, so neither is inverted, and the sum is 0 dB.
  [PASS] time_alignment: tweeter 0.35 ms, woofer 0 ms: none is negative or above 20 ms.
  [PASS] limiter: tweeter -6 dBFS, woofer -1 dBFS: within -12.0 to -0.1 dBFS.
  [PASS] limiter_order: The limiter of the more sensitive tweeter is not above that of the woofer.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

Note: The values of the presets are made-up, illustrative examples; use those of your own system.
Note: The sums assume ideal drivers that are aligned in time. The protection capacitor also shifts the phase: measure with it in place.
Safety: Read-only: nothing was played, written or applied. Check every output at a low level before a tweeter is connected, and switch the amplifier off before you touch the wiring.
Status: PASS
exit status: 0
```

- **The trim is not optional comfort.** Without it the horn is 13 dB too loud, and every hiss of the amplifier with it.
- **The trim does not lower the noise of the amplifier itself.** Hiss that is made after the DSP comes out of a 107 dB driver at full strength.
  An amplifier channel with less gain for the horn helps, and also makes every mistake smaller.
- **The delay may belong on the other way.** This preset delays the tweeter by 0.35 ms, about 12 cm. On many real horns the driver sits
  *behind* the woofer, and then the **woofer** needs the delay: [horns, domes and centimetres](phase-and-crossover-alignment-guide.md#horns-domes-and-centimetres).
- **1600 Hz is 3.2 times the resonance**, but the data sheet of a compression driver has the last word. It often names a lowest crossover
  for a given slope and power.

### 3. Active 2-way and a sub on a USB DAC with 6 or 8 outputs

Two outputs for the tweeters, two for the woofers, one for the sub. The sub takes over below 80 Hz, and is the least sensitive driver here. So
**both** other ways are cut down to it.

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset active-2way-sub-usb-dac; echo "exit status: $?"
```

```text
Preset: active-2way-sub-usb-dac - Active 2-way speakers and a sub on a USB DAC with 6 or 8 outputs

  Topology                2way-sub
  Tweeter high-pass       2200 Hz, LR4
  Good from               1900 Hz
  Tweeter Fs              950 Hz
  Woofer low-pass         2200 Hz, LR4
  Sub crossover           80 Hz, LR4
  Protection capacitor    20 uF, polypropylene_film, corner 995 Hz
  Recommended capacitor   20 uF (exactly 20.10 uF)
  Tweeter                 93 dB, trim -6 dB, delay 0.1 ms, limiter -3 dBFS
  Woofer                  90 dB, trim -3 dB, delay 0 ms, limiter -1 dBFS
  Sub                     87 dB, trim 0 dB, delay 0 ms, limiter -2 dBFS
  Tweeter polarity        normal
  Play cap                120 minutes

Checks:
  [PASS] tweeter_highpass: The tweeter high-pass at 2200 Hz is within 800 to 8000 Hz.
  [PASS] tweeter_resonance: 2200 Hz is 2.32 x the Fs of 950 Hz; LR4 (24 dB/octave) needs 2 x.
  [PASS] protection_cap: 20 uF into 8 ohm have a corner at 995 Hz and cost 0.81 dB at the crossover, 1 to 2 octaves below it. It never replaces the high-pass.
  [PASS] sensitivity_trim: Cut-only and matched to the least sensitive driver: tweeter -6 dB, woofer -3 dB, sub 0 dB.
  [PASS] crossover_match: Both ways cross over at 2200 Hz with LR4.
  [PASS] summing_polarity: The normal tweeter polarity is right for LR4: the ways of LR4 are in phase, so neither is inverted, and the sum is 0 dB.
  [PASS] time_alignment: tweeter 0.1 ms, woofer 0 ms, sub 0 ms: none is negative or above 20 ms.
  [PASS] limiter: tweeter -3 dBFS, woofer -1 dBFS, sub -2 dBFS: within -12.0 to -0.1 dBFS.
  [PASS] limiter_order: The limiter of the more sensitive tweeter is not above that of the woofer.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.
  [PASS] subwoofer: The sub low-pass and the woofer high-pass are at 80 Hz (LR4).

Note: The values of the presets are made-up, illustrative examples; use those of your own system.
Note: The sums assume ideal drivers that are aligned in time. The protection capacitor also shifts the phase: measure with it in place.
Safety: Read-only: nothing was played, written or applied. Check every output at a low level before a tweeter is connected, and switch the amplifier off before you touch the wiring.
Status: PASS
exit status: 0
```

- **This is a 3-way system electrically**, with the sub as the lowest way. A classic 3-way with a **midrange driver** is not covered: the script
  knows tweeter, woofer and one sub. Check its upper crossover as a 2-way, and the lower one by hand.
- **Five outputs are used.** On a DAC with 6 or 8, the rest stays free, and `out` in the snippet has to match your playback channels.
- **The Docker stack has no layout with more than four outputs.** This build needs a CamillaDSP of your own, and **nothing in this project enforces the
  tweeter high-pass or the limiter there**: [six outputs or more](active-biamp-guide.md#six-outputs-or-more-your-own-camilladsp).
- **A ported sub needs a subsonic high-pass as well.** The snippet has none, only a comment:
  [subsonic protection](subwoofer-enclosure-and-subsonic-protection.md).

## Why active, and what it costs

| | Passive network | Active DSP crossover |
|---|---|---|
| **Matching the levels** | An L-pad turns the surplus into heat. For 13 dB, about 95 % of the tweeter power | A cut-only trim, in steps as fine as you like. No parts get warm |
| **Time alignment** | A sloping baffle, or a complicated network | A delay for each way, in hundredths of a millisecond |
| **Steep slopes** | 24 dB per octave needs many parts, and big, expensive inductors in the woofer path | `LR4` or `LR8` is one word |
| **Changing the crossover** | New parts | A new number |
| **Real impedance of the driver** | Changes the filter, so it needs correction networks | Hardly matters: the filter sits before the amplifier |
| **Limiting** | One limiter for the whole speaker | A ceiling for each way |
| **Amplifier channels** | One for each speaker | One for each driver |
| **If something is configured wrong** | The parts are still soldered in | **A bare tweeter gets the full range** |
| **If the amplifier puts out DC** | The usual series capacitor is in the way | **It reaches the tweeter, unless you add the capacitor** |

The last two rows are the honest price. A passive crossover cannot be deselected, overwritten or bypassed by another program. An active one can: one
wrong preset, one swapped cable or one failed output stage is enough. **The rest of this page is about buying that safety back.**

If your speaker has a working passive crossover and sounds right, there is no need to change it:
[when to go active](passive-crossover-and-cabling-guide.md#when-to-go-active-instead).

## Two protections

### The DSP high-pass

**800 Hz is the hard floor of Garage Audio for any tweeter.** Below it, or without a high-pass, the verifier gives a `FAIL`, and no option turns that
off. The live system refuses it too. Above 8000 Hz is a `FAIL` as well, because the live system does not accept that.

**800 Hz is not a recommendation.** A tweeter moves farthest near its resonance *Fs*, so the crossover must also stay well above it. How far depends on
the slope. These are the rules of the verifier, in multiples of Fs:

| Slope | `PASS` from | `WARN` from | `FAIL` |
|---|---|---|---|
| `LR2`, `BW2`: 12 dB per octave | 2.5 x Fs | 2.0 x Fs | Below 2.0 x Fs |
| `LR4`, `BW4`: 24 dB per octave, `LR8`: 48 dB per octave | 2.0 x Fs | 1.5 x Fs | Below 1.5 x Fs |
| Any slope, Fs unknown | Never | From 800 Hz | Below 800 Hz |

Both must hold: the 800 Hz floor **and** the distance to Fs. Why the slope matters shows in what an ideal filter leaves at the resonance:

| Crossover | Slope | Level at Fs |
|---|---|---|
| 2.5 x Fs | `LR2` | -17.2 dB |
| 2.0 x Fs | `LR2` | -14.0 dB |
| 2.0 x Fs | `LR4` | -24.6 dB |
| 1.5 x Fs | `LR4` | -15.7 dB |

**Aim for a `PASS`, and at least twice Fs.** The `WARN` zone of the steep slopes, from 1.5 to 2 times Fs, is stricter elsewhere in the project: the
[crossover advisor](../crossover-advisor.md#tweeter-protection) raises such a corner to twice Fs when it knows the resonance. And if the maker states a
lowest crossover, **the highest of all these values counts**. The script does not know the one of the maker.

### The series capacitor

One **non-polarized film capacitor** for **each** tweeter, in the plus wire between amplifier and tweeter:

```text
C = 1 / (2 x pi x f_cap x R_tweeter)        C in farads, f_cap in Hz, R_tweeter in ohms
```

`f_cap` is the corner of the capacitor, **one to two octaves below the DSP crossover**: from a quarter to half of it. Higher, and it eats into
the treble and shifts the phase. Lower, and it hardly protects.

The first build as an example: crossover 2500 Hz, tweeter 6 ohm. The script aims at 0.45 times the crossover, so `f_cap` = 1125 Hz and C = 23.58 uF.
The next standard value is **24 uF**, with a corner at 1105 Hz. It costs 0.78 dB at the crossover and shifts the phase there by about 24°.

| Crossover | Into 4 ohm | Into 6 ohm | Into 8 ohm |
|---|---|---|---|
| 1600 Hz | 49.7 to 99.5 uF | 33.2 to 66.3 uF | 24.9 to 49.7 uF |
| 2000 Hz | 39.8 to 79.6 uF | 26.5 to 53.1 uF | 19.9 to 39.8 uF |
| 2500 Hz | 31.8 to 63.7 uF | 21.2 to 42.4 uF | 15.9 to 31.8 uF |
| 3000 Hz | 26.5 to 53.1 uF | 17.7 to 35.4 uF | 13.3 to 26.5 uF |

The first value is one octave below the crossover, the second two octaves. **Toward the smaller one, the capacitor protects more and costs more level.** The
[wiring guide](hardware-wiring-and-safety.md#size-the-capacitor) aims at two octaves, the [design script](active-biamp-guide.md#2-fit-the-capacitor) at one.
Both pass here, but at two octaves a slightly larger standard value already falls outside and gives a `WARN`.

- **Never a polarized electrolytic capacitor.** On audio it can fail as a short circuit, and then nothing protects the tweeter. The verifier fails
  it at any value.
- **The voltage rating** has to fit the amplifier. This script does not check it: [voltage rating](../passive-crossover-advisor.md#voltage-rating).
- **Use the impedance at the crossover**, not the number on the box, if you can measure it.
- **It never replaces the high-pass.** 6 dB per octave is far too gentle for a crossover.
- **It stays in.** Measure level, polarity and delay with the capacitor in place.

The verifier calls the capacitor optional and gives a `WARN` without one, because the DSP works without it. **For a bare tweeter, treat that `WARN` as a
stop sign**, above all before the first power-on.

## The checks

The status of a plan is the worst of its checks. Exactly on a limit counts as the better status.

### Tweeter high-pass and resonance

`tweeter_highpass` checks the floor and the upper limit, `tweeter_resonance` the distance to Fs, as in [The DSP high-pass](#the-dsp-high-pass).
Without a data sheet, say so instead of guessing. Then only the floor is checked, and the best result is a `WARN`:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --tweeter-fs-hz unknown | grep -E 'tweeter_|^Status'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [PASS] tweeter_highpass: The tweeter high-pass at 2500 Hz is within 800 to 8000 Hz.
  [WARN] tweeter_resonance: The resonance Fs of the tweeter is unknown: only the 800 Hz floor was checked. Look it up in the data sheet.
Status: WARN
exit status: 0
```

### Protection capacitor

`protection_cap` works out the corner of your capacitor and its loss at the crossover, and recommends a value. It is a `WARN` if there is none or if the
corner is outside the window, and a `FAIL` only for a polarized type.

### Sensitivity trims, cut only

Horn tweeters have about 102 to 108 dB, mid-woofers about 88 to 94 dB. **The least sensitive driver sets the level, and every other one is cut down to
it:**

```text
trim = sensitivity of the least sensitive driver - sensitivity of this driver        never above 0 dB
```

For the horn build: 94 - 107 = -13 dB. A boost would use up headroom, drive limiter and amplifier into clipping, and turn a wrong number into a
louder accident. So any trim above 0 dB is a `FAIL`, even 0.001 dB:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset pa-horn-12in-three-car-shop --tweeter-trim-db 0 --woofer-trim-db 13 |
  grep -E 'sensitivity_trim|^Status'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [FAIL] sensitivity_trim: The woofer trim of +13 dB is a boost; only cuts are allowed. Level mismatch: the tweeter needs -13 dB and has only 0 dB, so it is 13.00 dB too loud.
Status: FAIL
exit status: 1
```

If you state no trims, the script uses the needed ones. If you do, it is a `WARN` when a driver stays too loud, when one is more than 3 dB
quieter than the loudest, or when a trim is below -24 dB, which cannot be stored. In that case lower the gain of the amplifier.

**Sensitivity is not the whole level.** "dB at 1 W" and "dB at 2.83 V" are the same only for 8 ohm. With 2.83 V a 4 ohm driver gets 2 W, so it looks
3 dB more sensitive. Behind amplifier channels with equal gain, the values at **2.83 V** for all drivers are the ones to compare. If the channels
have different gain, that difference counts too, and the script does not know it.

### Matching low-pass and high-pass

`crossover_match` is a `WARN` if the woofer low-pass and the tweeter high-pass differ in frequency or slope: a gap leaves a dip, an overlap a
bump or a phase problem. There can be a reason for it, when a measurement of the real drivers says so. Then the `WARN` is a reminder, not an error.

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --woofer-lpf-hz 2000 | grep -E 'crossover_match|summing_polarity|^Status'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [WARN] crossover_match: The woofer low-pass at 2000 Hz and the tweeter high-pass at 2500 Hz leave a gap.
  [PASS] summing_polarity: The normal tweeter polarity is right for LR4: the ways of LR4 are in phase, so neither is inverted, and the sum is 0 dB.
Status: WARN
exit status: 0
```

**Read `summing_polarity` with care here.** Its "the sum is 0 dB" holds for equal corners. With this gap it does not: the calculated sum is in the
JSON.

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --woofer-lpf-hz 2000 --json | python3 -c '
import json, sys
print(json.dumps(json.load(sys.stdin)["computed"]["summing"]["normal"], indent=2))'
```

```text
{
  "source": "phase_advisor",
  "sum_at_crossover_db": -2.4292,
  "null_depth_db": 0.3881
}
```

### Slope, polarity and the sum

Two filters turn the phase in opposite directions. Whether the ways add up or cancel at the crossover depends on the slope:

| Slope | Tweeter polarity | Ideal sum at the crossover | Best status |
|---|---|---|---|
| `LR2` | **Inverted** | 0 dB | `PASS` |
| `LR4`, `LR8` | Normal | 0 dB | `PASS` |
| `BW2` | **Inverted** | +3 dB | `WARN` |
| `BW4` | Normal | +3 dB | `WARN` |

**`LR2` without the inversion** leaves a hole right where voices need presence. An excerpt:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset lr2-not-inverted | grep -E 'summing_polarity|^Status'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [WARN] summing_polarity: The tweeter polarity is normal, but second-order ways are 180 degrees apart, so one of them has to be inverted: set it to inverted. At the woofer corner normal polarity gives -120.0 dB; inverted polarity gives 0.0 dB.
Status: WARN
exit status: 0
```

-120 dB is the floor of the calculation for "nothing left". A real speaker shows a deep dip instead. **Butterworth** has the right polarity
and still 3 dB too much:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --slope BW4 | grep -E 'summing_polarity|^Status'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [WARN] summing_polarity: The normal tweeter polarity is right for BW4, but Butterworth ways add up to +3 dB at the crossover; Linkwitz-Riley adds up to 0 dB.
Status: WARN
exit status: 0
```

**`LR4` is the sensible first choice**: flat sum, no inversion to forget, and steep enough to protect. Invert in **one** place, in the DSP or at the
terminals, never in both. More: [slopes and polarity](phase-and-crossover-alignment-guide.md#slopes-and-polarity).

### Delays, never negative

**Delay the driver that is closer to you**, so that it waits for the other. That is often the tweeter, and with a deep horn often the woofer. For the
difference in distance:

```text
delay in ms = difference in cm / 34.3
```

Nothing can play before it arrives, so a negative delay is not a plan but [invalid input](#invalid-input-exit-status-2), with exit status 2. "Tweeter -0.1 ms"
means "woofer +0.1 ms". More than 20 ms is a `WARN`: a stored configuration does not accept that, and 20 ms are almost 7 m.

The verifier does **not** compare the delay with your crossover or your distances. 5 ms on a tweeter is a `PASS` here, and sounds wrong. How to find
the right one: [who arrives first](phase-and-crossover-alignment-guide.md#delay-who-arrives-first).

### A limiter for each way

`limiter` requires a ceiling **from -12.0 to -0.1 dBFS** on every way, the range that the audio worker of Garage Audio accepts. Outside it is a
`FAIL`, on both sides. `limiter_order` is a `WARN` if the tweeter is more sensitive than the woofer and has the higher ceiling.

**A permitted ceiling is not yet a protective one.** The script knows neither watts nor volts. Look at the horn build: after the 13 dB cut, a full-scale
signal leaves the trim at about -13 dBFS, and the limiter at -6 dBFS never works. It only matters when something is wrong, such as a trim that got lost. Work
out the ceiling from the ratings of driver, amplifier and DAC with the [limiter advisor](../limiter-advisor.md), and if it falls below -12 dBFS, reduce the
gain of the amplifier.

A limiter also only cuts peaks. It is for accidents, not a volume control: [a clamping limiter and heat](../limiter-advisor.md#a-clamping-limiter-and-heat).

### Play cap

`play_cap` fails above **240 minutes**, the longest playback that Garage Audio allows from one start. It is a rule of the player, not a CamillaDSP
filter, so it is not in the snippet. With a CamillaDSP of your own, nothing stops the music for you.

### Subwoofer

Only for `--topology 2way-sub`. The sub gets an `LR4` low-pass and the woofer an `LR4` high-pass at the same frequency.

| Result | When |
|---|---|
| `FAIL` | The sub has no low-pass |
| `FAIL` | The woofer has less than one octave between the two crossovers |
| `WARN` | The sub crossover is outside 40 to 200 Hz |

Without `--sub-sens-db`, the trims cannot include the sub, and `sensitivity_trim` is a `WARN`. **Two woofers and one sub do not
compare by sensitivity alone:** two speakers playing the same bass are louder than one, and the room changes bass by many dB. Set the level of the sub by
measurement. The polarity and delay between sub and woofer are not judged either.

## The CamillaDSP snippet

`--emit-yaml` prints a snippet instead of the report: mixer, filters and pipeline, **without devices**. The findings come first, as comments. This is
the whole snippet of the bookshelf speaker:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset bookshelf-2way-lr4 --emit-yaml
```

```yaml
# Active bi-amp crossover, 2way, from the preset bookshelf-2way-lr4
# Status of the plan: PASS
# Cut-only: every gain is 0 dB or less. Keep it that way, and keep the limiter as the last filter.
# Outputs: 0 and 1 tweeter, 2 and 3 woofer. A tweeter on another output gets bass: check them
# at a low level without the tweeters. Add your devices, and set "out" to the playback channels.
mixers:
  stereo_to_ways:
    channels:
      in: 2
      out: 4
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
            inverted: false
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
            inverted: false
      - dest: 2
        sources:
          - channel: 0
            gain: 0.0
            inverted: false
      - dest: 3
        sources:
          - channel: 1
            gain: 0.0
            inverted: false
filters:
  tweeter_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 2500.0
      order: 4
  tweeter_trim:
    type: Gain
    parameters:
      gain: -4.0
      inverted: false
  tweeter_delay:
    type: Delay
    parameters:
      delay: 0.08
      unit: ms
      subsample: true
  tweeter_limiter:
    type: Limiter
    parameters:
      clip_limit: -3.0
      soft_clip: false
  woofer_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 2500.0
      order: 4
  woofer_trim:
    type: Gain
    parameters:
      gain: 0.0
      inverted: false
  woofer_delay:
    type: Delay
    parameters:
      delay: 0.0
      unit: ms
      subsample: true
  woofer_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Mixer
    name: stereo_to_ways
  - type: Filter
    channels: [0, 1]
    names: [tweeter_highpass, tweeter_trim, tweeter_delay, tweeter_limiter]
  - type: Filter
    channels: [2, 3]
    names: [woofer_lowpass, woofer_trim, woofer_delay, woofer_limiter]
```

| Part | What it does |
|---|---|
| `mixers` | Copies left to outputs 0 and 2, right to 1 and 3. CamillaDSP counts **from 0**, the sockets of most DACs from 1 |
| `tweeter_highpass`, `woofer_lowpass` | The crossover. `LR4` is `LinkwitzRiley...` with `order: 4` |
| `..._trim` | The cut, 0 dB or less. `inverted` is `true` for an inverted tweeter |
| `..._delay` | The delay, in milliseconds |
| `..._limiter` | The ceiling, always as the **last** filter of its way |
| `pipeline` | The order: mixer, then the tweeters, then the woofers |

With a sub, output 4 gets left and right at -6.03 dB each, so that the sum of both stays below full scale. The end of that snippet:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset active-2way-sub-usb-dac --emit-yaml | sed -n '/^pipeline:/,$p'
```

```yaml
pipeline:
  - type: Mixer
    name: stereo_to_ways
  - type: Filter
    channels: [0, 1]
    names: [tweeter_highpass, tweeter_trim, tweeter_delay, tweeter_limiter]
  - type: Filter
    channels: [2, 3]
    names: [woofer_highpass, woofer_lowpass, woofer_trim, woofer_delay, woofer_limiter]
  - type: Filter
    channels: [4]
    names: [sub_lowpass, sub_trim, sub_delay, sub_limiter]
```

**Before you use it:** add your own `devices`, set `out` of the mixer to the number of your playback channels, and move the `dest` numbers *and* the
`channels` of the pipeline together if your wiring differs. If only one of them moves, a tweeter loses its high-pass.

### Failing values are replaced

The snippet never copies a dangerous filter value. **What makes the plan fail is replaced by a permitted value**, and every replacement has a line that starts with
`# CHANGED:`. Here with four mistakes at once, only the comments:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset no-tweeter-hpf --xo-hz 600 --limiter-dbfs 0 --tweeter-trim-db 3 --emit-yaml |
  grep '^#'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
# Active bi-amp crossover, 2way, from the preset no-tweeter-hpf with changes by options
# Status of the plan: FAIL
# FAIL tweeter_highpass: The tweeter has no high-pass: bass destroys it in a moment. Enable one of at least 800 Hz.
# FAIL tweeter_resonance: Without a high-pass nothing keeps the signal away from the resonance of the tweeter.
# WARN protection_cap: 18 uF into 8 ohm have a corner at 1105 Hz and cost 6.43 dB at the crossover: less than one octave below it, above 300 Hz. Recommended: a non-polarized film capacitor of 73.7 uF by the formula; correct the crossover first and work it out again.
# FAIL sensitivity_trim: The tweeter trim of +3 dB is a boost; only cuts are allowed. Level mismatch: the woofer is 7.00 dB below the loudest way.
# FAIL limiter: The tweeter limiter at 0 dBFS is outside -12.0 to -0.1 dBFS. The woofer limiter at 0 dBFS is outside -12.0 to -0.1 dBFS.
# CHANGED: tweeter high-pass: enabled
# CHANGED: tweeter high-pass in Hz: now 1800, not 600
# CHANGED: woofer low-pass in Hz: now 1800, not 600
# CHANGED: tweeter trim in dB: now -4, not 3
# CHANGED: tweeter limiter in dBFS: now -0.1, not 0
# CHANGED: woofer limiter in dBFS: now -0.1, not 0
# Cut-only: every gain is 0 dB or less. Keep it that way, and keep the limiter as the last filter.
# Outputs: 0 and 1 tweeter, 2 and 3 woofer. A tweeter on another output gets bass: check them
# at a low level without the tweeters. Add your devices, and set "out" to the playback channels.
exit status: 1
```

- **The exit status stays 1.** It belongs to your plan, not to the repaired snippet.
- **Permitted is not the same as right.** The limiters went to -0.1 dBFS, the edge of the range. Do not use such a snippet as it is: **correct the plan, run the verifier again**,
  and take the snippet of a plan that passes.
- **The capacitor belongs to the new crossover.** It was judged against 600 Hz. After the correction it has to be worked out again.
- **What is only a `WARN` is copied as stated**, such as `LR2` without the inversion.
- **What is not in the snippet has no `# CHANGED:` line.** That is the play cap and a polarized capacitor. Those show up only as `# FAIL`.

### Lint it

The [DSP linter](camilladsp-safety-linting-guide.md) is an independent look at the finished YAML. Name the tweeter outputs, and give the floor of
**your** tweeter:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset active-2way-sub-usb-dac --emit-yaml |
  python3 examples/dsp-linter/lint_dsp_config.py --config - --speaker-mode biamp --tweeter-channel 0 --tweeter-channel 1 --tweeter-hpf-floor 1900; echo "exit status: ${PIPESTATUS[*]}"
```

```text
DSP Config Audit: standard input (YAML)

CamillaDSP configuration at 48000 Hz
  Output 0: peak -6.00 dB at 2.4e+04 Hz, limiter -3 dBFS, high-pass 2200 Hz
  Output 1: peak -6.00 dB at 2.4e+04 Hz, limiter -3 dBFS, high-pass 2200 Hz
  Output 2: peak -3.02 dB at 420.9 Hz, limiter -1 dBFS, high-pass 80 Hz
  Output 3: peak -3.02 dB at 420.9 Hz, limiter -1 dBFS, high-pass 80 Hz
  Output 4: peak -0.01 dB at 0 Hz, limiter -2 dBFS
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 1900 Hz or above.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Read-only: nothing was changed and no sound was played.
exit status: 0 0
```

Lint again after you added the devices, on the file that is really loaded. For a ported sub, also give `--ported-sub-channel` and `--port-tuning-hz`. Then the snippet
**fails** until you add the subsonic high-pass.

## Before the first power-on

Work from top to bottom. **If a step fails, stop there and switch the amplifiers off.** This is the short version; the
[bi-amp guide](active-biamp-guide.md#5-first-power-on) and the [wiring guide](hardware-wiring-and-safety.md#pre-power-on-checklist) have every detail.

**On paper, with everything off:**

- [ ] The plan has your own values, and the verifier says `PASS`. You can explain every `WARN` that is left, and none is about the tweeter or its capacitor.
- [ ] The crossover is at or above the lowest one that the maker of the tweeter allows.
- [ ] The configuration that will **really be loaded** has the high-pass on both tweeter outputs and a limiter as the last filter of every output. The linter passes.
- [ ] No other program can play to the DAC past CamillaDSP.

**At the bench, amplifiers unplugged:**

- [ ] The metal links between the terminals are removed, and no passive crossover is left in the way.
- [ ] A film capacitor of the right value and voltage is in series with **each** tweeter.
- [ ] **The tweeters are disconnected.** Every cable is labeled at both ends.

**First signal, still without tweeters:**

- [ ] DAC and host on first, amplifiers **last**, all level controls at minimum.
- [ ] Send a quiet tone, at -20 dBFS or below and at the crossover frequency or above, to **one output at a time**. Woofers first. On the tweeter cables, use a cheap full-range test speaker.
- [ ] The right driver plays on every output. The software cannot hear it, you have to.
- [ ] Play quiet music. The test speaker on the tweeter cables plays **only treble**. Any bass there means: stop.
- [ ] Switch the amplifiers off and on once. A loud thump on the test speaker would also reach the tweeter.
- [ ] With nothing playing, measure each tweeter output of the amplifier for DC with a multimeter, between its plus and minus terminals. A few millivolts are normal. Several hundred are a fault.

**Then the tweeters:**

- [ ] Amplifiers off. Connect the tweeters **with their capacitors**. Amplifiers on, at minimum.
- [ ] Start very quietly and raise the level in small steps. Stop at any buzz, rattle or smell.
- [ ] Measure level, polarity and delay with the capacitors in place, and correct the plan with **cuts**.

Changed a cable, an output or the configuration later? Then this list starts again.

## When it does not pass

### WARN: no capacitor

The crossover is fine, but nothing in the wire helps against DC or a swapped cable:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset no-protection-cap; echo "exit status: $?"
```

```text
Preset: no-protection-cap - A good DSP crossover, but nothing in the wire against DC or a swapped cable

  Topology                2way
  Tweeter high-pass       2500 Hz, LR4
  Good from               1800 Hz
  Tweeter Fs              900 Hz
  Woofer low-pass         2500 Hz, LR4
  Protection capacitor    none
  Recommended capacitor   18 uF (exactly 17.68 uF)
  Tweeter                 90 dB, trim -4 dB, delay 0 ms, limiter -3 dBFS
  Woofer                  86 dB, trim 0 dB, delay 0 ms, limiter -1 dBFS
  Tweeter polarity        normal
  Play cap                120 minutes

Checks:
  [PASS] tweeter_highpass: The tweeter high-pass at 2500 Hz is within 800 to 8000 Hz.
  [PASS] tweeter_resonance: 2500 Hz is 2.78 x the Fs of 900 Hz; LR4 (24 dB/octave) needs 2 x.
  [WARN] protection_cap: There is no series capacitor. It is optional, but the last protection against DC from the amplifier and a swapped cable. Recommended: a non-polarized film capacitor of 18 uF, with a corner at 1105 Hz.
  [PASS] sensitivity_trim: Cut-only and matched to the least sensitive driver: tweeter -4 dB, woofer 0 dB.
  [PASS] crossover_match: Both ways cross over at 2500 Hz with LR4.
  [PASS] summing_polarity: The normal tweeter polarity is right for LR4: the ways of LR4 are in phase, so neither is inverted, and the sum is 0 dB.
  [PASS] time_alignment: tweeter 0 ms, woofer 0 ms: none is negative or above 20 ms.
  [PASS] limiter: tweeter -3 dBFS, woofer -1 dBFS: within -12.0 to -0.1 dBFS.
  [PASS] limiter_order: The limiter of the more sensitive tweeter is not above that of the woofer.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

Note: The values of the presets are made-up, illustrative examples; use those of your own system.
Note: The sums assume ideal drivers that are aligned in time. The protection capacitor also shifts the phase: measure with it in place.
Safety: Read-only: nothing was played, written or applied. Check every output at a low level before a tweeter is connected, and switch the amplifier off before you touch the wiring.
Status: WARN
exit status: 0
```

**The exit status is 0**, as for a `PASS`. Fit the recommended 18 uF film capacitor, and the plan passes:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset no-protection-cap --protection-cap-uf 18 |
  grep -E '^Changed|protection_cap|^Status'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Changed by options: --protection-cap-uf
  [PASS] protection_cap: 18 uF into 8 ohm have a corner at 1105 Hz and cost 0.78 dB at the crossover, 1 to 2 octaves below it. It never replaces the high-pass.
Status: PASS
exit status: 0
```

### FAIL: a crossover below 800 Hz

A large compression driver with an Fs of 250 Hz, crossed over at 600 Hz:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset tweeter-hpf-600hz; echo "exit status: $?"
```

```text
Preset: tweeter-hpf-600hz - What not to do: a large compression driver crossed over at 600 Hz, below the 800 Hz floor

  Topology                2way
  Tweeter high-pass       600 Hz, LR4
  Good from               800 Hz
  Tweeter Fs              250 Hz
  Woofer low-pass         600 Hz, LR4
  Protection capacitor    75 uF, polypropylene_film, corner 265 Hz
  Recommended capacitor   73.7 uF (formula)
  Tweeter                 108 dB, trim -15 dB, delay 0 ms, limiter -6 dBFS
  Woofer                  93 dB, trim 0 dB, delay 0 ms, limiter -1 dBFS
  Tweeter polarity        normal
  Play cap                120 minutes

Checks:
  [FAIL] tweeter_highpass: The tweeter high-pass at 600 Hz is below the hard floor of 800 Hz.
  [PASS] tweeter_resonance: 600 Hz is 2.40 x the Fs of 250 Hz; LR4 (24 dB/octave) needs 2 x.
  [PASS] protection_cap: 75 uF into 8 ohm have a corner at 265 Hz and cost 0.78 dB at the crossover, 1 to 2 octaves below it. It never replaces the high-pass.
  [PASS] sensitivity_trim: Cut-only and matched to the least sensitive driver: tweeter -15 dB, woofer 0 dB.
  [PASS] crossover_match: Both ways cross over at 600 Hz with LR4.
  [PASS] summing_polarity: The normal tweeter polarity is right for LR4: the ways of LR4 are in phase, so neither is inverted, and the sum is 0 dB.
  [PASS] time_alignment: tweeter 0 ms, woofer 0 ms: none is negative or above 20 ms.
  [PASS] limiter: tweeter -6 dBFS, woofer -1 dBFS: within -12.0 to -0.1 dBFS.
  [PASS] limiter_order: The limiter of the more sensitive tweeter is not above that of the woofer.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

Note: The values of the presets are made-up, illustrative examples; use those of your own system.
Note: The sums assume ideal drivers that are aligned in time. The protection capacitor also shifts the phase: measure with it in place.
Safety: Read-only: nothing was played, written or applied. Check every output at a low level before a tweeter is connected, and switch the amplifier off before you touch the wiring.
Status: FAIL
exit status: 1
```

**Everything else passes, even the distance to Fs, and it is still a `FAIL`.** Some large drivers are made for 600 Hz. Garage Audio does not make an exception for them,
because it cannot tell such a driver from a dome on the wrong output. Move the crossover to 800 Hz or higher, and the capacitor with it:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset tweeter-hpf-600hz --xo-hz 1000 --protection-cap-uf 43 |
  grep -E 'tweeter_|protection_cap|^Status'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [PASS] tweeter_highpass: The tweeter high-pass at 1000 Hz is within 800 to 8000 Hz.
  [PASS] tweeter_resonance: 1000 Hz is 4.00 x the Fs of 250 Hz; LR4 (24 dB/octave) needs 2 x.
  [PASS] protection_cap: 43 uF into 8 ohm have a corner at 463 Hz and cost 0.84 dB at the crossover, 1 to 2 octaves below it. It never replaces the high-pass.
Status: PASS
exit status: 0
```

### FAIL: above the floor, but too close to the resonance

1000 Hz is above 800 Hz. For this dome with a gentle slope it is still far too low:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset dome-lr2-1000hz | grep -E 'tweeter_|^Status'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [PASS] tweeter_highpass: The tweeter high-pass at 1000 Hz is within 800 to 8000 Hz.
  [FAIL] tweeter_resonance: 1000 Hz is 1.54 x the Fs of 650 Hz; LR2 (12 dB/octave) needs 2.5 x, which is 1625 Hz, and at least 2 x: the tweeter moves too far at its resonance.
Status: FAIL
exit status: 1
```

A steeper slope alone gives a `WARN`, because 1000 Hz is 1.54 times Fs. Raise the crossover too.

### FAIL: no high-pass, and a party without limits

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset no-tweeter-hpf | grep -E 'FAIL|WARN'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [FAIL] tweeter_highpass: The tweeter has no high-pass: bass destroys it in a moment. Enable one of at least 800 Hz.
  [FAIL] tweeter_resonance: Without a high-pass nothing keeps the signal away from the resonance of the tweeter.
Status: FAIL
exit status: 1
```

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset party-without-limits | grep -E 'FAIL|WARN'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [FAIL] limiter: The tweeter limiter at 0 dBFS is outside -12.0 to -0.1 dBFS.
  [WARN] limiter_order: The tweeter is more sensitive, but its limiter at 0 dBFS is above the -1 dBFS of the woofer; set it at or below.
  [FAIL] play_cap: The play cap of 300 minutes is above the 240 minute limit.
Status: FAIL
exit status: 1
```

### One change moves several checks

Say you want the horn build to cross over at 900 Hz instead of 1600 Hz:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset pa-horn-12in-three-car-shop --xo-hz 900 |
  grep -E '^Changed|WARN|^Status'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Changed by options: --xo-hz
  [WARN] tweeter_resonance: 900 Hz is 1.80 x the Fs of 500 Hz; LR4 (24 dB/octave) needs 2 x, which is 1000 Hz: the margin is small.
  [WARN] protection_cap: 27 uF into 8 ohm have a corner at 737 Hz and cost 2.23 dB at the crossover: less than one octave below it, above 450 Hz. Recommended: a non-polarized film capacitor of 51 uF, with a corner at 390 Hz.
Status: WARN
exit status: 0
```

Above the floor, but the margin to the resonance is small, and the old capacitor now sits inside the working range of the horn.

### Invalid input: exit status 2

A value that cannot be verified gives **one line that starts with `error:`** on stderr, no report, and exit status 2:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --tweeter-delay-ms -0.1; echo "exit status: $?"
```

```text
error: argument --tweeter-delay-ms: must be from 0 to 1000 ms
exit status: 2
```

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --sub-xo-hz 80; echo "exit status: $?"
```

```text
error: --sub-xo-hz: needs --topology 2way-sub
exit status: 2
```

## Verify a finished design

The [design script](active-biamp-guide.md#1-run-the-design-script) with its example values gives a crossover of 2000 Hz, 20 uF, and limiters at -9.98 and -8.00 dBFS. The same numbers
in this verifier, an excerpt:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --xo-hz 2000 --slope LR4 --tweeter-fs-hz 900 --tweeter-ohm 8 --protection-cap-uf 20 \
  --tweeter-sens-db 90 --woofer-sens-db 86 --tweeter-trim-db -4 --woofer-trim-db 0 --tweeter-delay-ms 0 \
  --tweeter-limiter-dbfs -9.98 --woofer-limiter-dbfs -8 |
  sed -n '/^Checks:/,/^$/p; /^Status:/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Checks:
  [PASS] tweeter_highpass: The tweeter high-pass at 2000 Hz is within 800 to 8000 Hz.
  [PASS] tweeter_resonance: 2000 Hz is 2.22 x the Fs of 900 Hz; LR4 (24 dB/octave) needs 2 x.
  [PASS] protection_cap: 20 uF into 8 ohm have a corner at 995 Hz and cost 0.96 dB at the crossover, 1 to 2 octaves below it. It never replaces the high-pass.
  [PASS] sensitivity_trim: Cut-only and matched to the least sensitive driver: tweeter -4 dB, woofer 0 dB.
  [PASS] crossover_match: Both ways cross over at 2000 Hz with LR4.
  [PASS] summing_polarity: The normal tweeter polarity is right for LR4: the ways of LR4 are in phase, so neither is inverted, and the sum is 0 dB.
  [PASS] time_alignment: tweeter 0 ms, woofer 0 ms: none is negative or above 20 ms.
  [PASS] limiter: tweeter -9.98 dBFS, woofer -8 dBFS: within -12.0 to -0.1 dBFS.
  [PASS] limiter_order: The limiter of the more sensitive tweeter is not above that of the woofer.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

Status: PASS
exit status: 0
```

These limiters come from ratings, unlike those of the presets. Without `--tweeter-ohm 8` and `--tweeter-delay-ms 0`, the 6 ohm and the 0.08 ms of the default
preset would have been used.

## Reference

### Presets

| Preset | Expected status | Exit status |
|---|---|---|
| `bookshelf-2way-lr4` (default) | `PASS` | 0 |
| `pa-horn-12in-three-car-shop` | `PASS` | 0 |
| `active-2way-sub-usb-dac` | `PASS` | 0 |
| `lr2-inverted-tweeter` | `PASS` | 0 |
| `lr2-not-inverted` | `WARN`: polarity | 0 |
| `no-protection-cap` | `WARN`: no capacitor | 0 |
| `tweeter-hpf-600hz` | `FAIL`: below the 800 Hz floor | 1 |
| `no-tweeter-hpf` | `FAIL`: full range on the tweeter | 1 |
| `dome-lr2-1000hz` | `FAIL`: too close to the resonance | 1 |
| `party-without-limits` | `FAIL`: limiter and play cap | 1 |

`--all` runs them all. **It ends with `FAIL` on purpose**, because four presets show what not to do. The summary at its end:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --all | sed -n '/^All presets:/,$p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
All presets:
  PASS  bookshelf-2way-lr4
  PASS  pa-horn-12in-three-car-shop
  PASS  active-2way-sub-usb-dac
  PASS  lr2-inverted-tweeter
  WARN  lr2-not-inverted
  WARN  no-protection-cap
  FAIL  tweeter-hpf-600hz
  FAIL  no-tweeter-hpf
  FAIL  dome-lr2-1000hz
  FAIL  party-without-limits
Status: FAIL
exit status: 1
```

### Options

| Option | Meaning |
|---|---|
| `--preset NAME`, `--all`, `--list-presets` | Where to start from; only one of them. `--all` takes no other values |
| `--emit-yaml` | The snippet instead of the report. With JSON, in the field `camilladsp_yaml` |
| `--json`, `--format {text,json}` | Output format |
| `--topology {2way,2way-sub}` | Without or with a sub |
| `--xo-hz HZ` | Crossover, which is the corner of the tweeter high-pass, 20 to 20000 |
| `--slope {LR2,LR4,LR8,BW2,BW4}` | Slope of both ways |
| `--tweeter-hpf-enabled`, `--no-tweeter-hpf` | With or without the high-pass; without is always a `FAIL` |
| `--woofer-lpf-hz HZ`, `--woofer-slope SLOPE` | Only if the woofer differs from the tweeter |
| `--tweeter-fs-hz HZ` | Resonance, 20 to 3200, or `unknown` |
| `--tweeter-ohm OHM` | Impedance of the tweeter, best at the crossover, 0.1 to 200 |
| `--protection-cap-uf UF`, `--no-protection-cap` | The capacitor, 0.01 to 10000, or none |
| `--cap-type TYPE` | `polypropylene_film`, `polyester_film`, `non_polarized_electrolytic`, or `polarized_electrolytic`, which always fails |
| `--tweeter-sens-db`, `--woofer-sens-db`, `--sub-sens-db` | Sensitivity, 50 to 130 dB |
| `--tweeter-trim-db`, `--woofer-trim-db`, `--sub-trim-db` | Only if it is not the needed one; above 0 is a `FAIL` |
| `--tweeter-delay-ms`, `--woofer-delay-ms`, `--sub-delay-ms` | 0 to 1000 ms; above 20 is a `WARN` |
| `--tweeter-polarity {normal,inverted}` | Polarity of the tweeter |
| `--limiter-dbfs DBFS` | Ceiling of every way; outside -12.0 to -0.1 is a `FAIL` |
| `--tweeter-limiter-dbfs`, `--woofer-limiter-dbfs`, `--sub-limiter-dbfs` | Ceiling of one way. It counts more than `--limiter-dbfs` |
| `--sub-xo-hz HZ` | Crossover between sub and woofer, 10 to 1000 |
| `--play-cap-min MINUTES` | From 0.1; above 240 is a `FAIL` |

The options for the sub need `--topology 2way-sub`, or a preset that has it.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`. With `--all`: at least one preset fails |
| 2 | Invalid input: one line on stderr, no report |

**A script that has to notice a `WARN` must read the status**, not the exit status. A missing capacitor is only a `WARN`.

### JSON

`--json` has the same content for programs: `inputs`, `computed`, `checks`, `camilladsp`, `notes` and `safety_note`. `applied` is always `false`. This prints a part of it:

```sh
python3 examples/active-biamp/verify_biamp_crossover.py --preset pa-horn-12in-three-car-shop --json | python3 -c '
import json, sys
report = json.load(sys.stdin)
print(json.dumps({key: report[key] for key in ("preset", "status", "exit_code", "applied", "computed")}, indent=2))'
```

```text
{
  "preset": "pa-horn-12in-three-car-shop",
  "status": "PASS",
  "exit_code": 0,
  "applied": false,
  "computed": {
    "tweeter_slope_db_per_octave": 24,
    "tweeter_hpf_good_from_hz": 1000.0,
    "tweeter_hpf_to_fs_ratio": 3.2,
    "recommended_cap": {
      "source": "passive_crossover_advisor",
      "target_corner_hz": 720.0,
      "exact_uf": 27.631067,
      "standard_uf": 27.0,
      "corner_hz": 736.82844,
      "range_uf": [
        24.86796,
        49.73592
      ]
    },
    "stated_cap_corner_hz": 736.82844,
    "needed_trims_db": {
      "tweeter": -13.0,
      "woofer": 0.0
    },
    "trims_db": {
      "tweeter": -13.0,
      "woofer": 0.0
    },
    "summing": {
      "normal": {
        "source": "phase_advisor",
        "sum_at_crossover_db": 0.0,
        "null_depth_db": 0.0
      },
      "inverted": {
        "source": "phase_advisor",
        "sum_at_crossover_db": -120.0,
        "null_depth_db": 120.0
      }
    }
  }
}
```

`stated_cap_corner_hz` is the corner of your capacitor, `range_uf` the window of one to two octaves for this tweeter. With `--all` the reports are in `presets`.

## Verifier limits

**The verifier judges the values that you type, and nothing else.** It measures nothing, and does not read your running configuration.

What it assumes:

- **Ideal drivers.** Flat, without a roll-off or phase of their own, level-matched and at the same distance. An electrical `LR4` on a real
  speaker is rarely an acoustic one, so the sums are a starting point for a measurement.
- **A tweeter with a constant impedance.** Real ones change with frequency, most of all near the resonance. The true corner of the capacitor differs.
- **The capacitor is not in the sums.** It costs level and shifts the phase at the crossover. The report states the loss, and does not correct for it.
- **Fixed lines.** The multiples of Fs are rules of thumb. Nothing changes suddenly at 2.0, and a `PASS` does not promise survival at any level.

What it leaves out:

- **Your wiring.** It cannot see a swapped cable, a wrong channel, a bridge that is still in place, or whether the capacitor is really there.
- **Whether the high-pass is loaded.** "The tweeter has a high-pass" is what you said, not what is running.
- **The power.** No watts, no volts, no amplifier gain, no voltage rating of the capacitor. A ceiling inside the permitted range can still be far too high for
  your tweeter.
- **The lowest crossover of the maker**, distortion, cone travel of the woofer, directivity and the room.
- **Whether your delay is right.** It checks the range only. The polarity and delay of the sub are not judged.
- **A midrange driver**, two different subs, or different values for left and right.
- **The subsonic filter of a ported sub.**

And what it does not do:

- **The capacitor does not replace the DSP high-pass**, and the high-pass does not replace the capacitor. No status on this page changes that.
- **Nothing is loaded into CamillaDSP or tested on hardware.** The snippet is text. It was read by the parser and linter of this project, not by CamillaDSP itself.
- **It enforces nothing.** What the live system refuses is in the [safety invariants](safety-invariants.md#tweeters-and-ported-subs).

**The presets are made up.** Do not copy one because it says `PASS`.

## Run the tests

```sh
python3 -m unittest discover -s examples/active-biamp -p 'test_*.py'
```

They need only the standard library, no network and no audio device.

## See also

- [Active bi-amp crossover and tweeter protection](active-biamp-guide.md): design the system, map the channels, first power-on step by step
- [Bi-amp recipe](../recipes/bi-amp.md): configuration for the Docker stack
- [Phase and crossover alignment](phase-and-crossover-alignment-guide.md): slopes, polarity and delay in depth
- [Speaker cabling and passive crossovers](passive-crossover-and-cabling-guide.md): the other way to do it, and wire gauge
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters): every layer of protection
- [Gain staging and the limiter](gain-staging-and-limiter-guide.md): what kills a driver, and the level before the amplifier
- [CamillaDSP safety linting](camilladsp-safety-linting-guide.md): check the finished configuration
- [Crossover advisor](../crossover-advisor.md) and [passive crossover advisor](../passive-crossover-advisor.md): the calculations behind this script
- [Safety invariants](safety-invariants.md): every hard limit and where it is enforced
