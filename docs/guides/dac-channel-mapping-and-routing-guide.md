# DAC channel mapping and routing guide

You have a USB interface with a row of identical jacks, a few amplifiers and a CamillaDSP configuration full of channel numbers. If one number is off
by one, a tweeter can get the signal of a woofer. This guide shows how to write the channel map down, check it with a small script, and prove it on
the real jacks **before** a driver that can break is connected.

> **The one rule: no tweeter is connected until its jack has been proven.** A `PASS` is about the plan. Only a test on the hardware shows what
> comes out of a jack.

> **Status:** the presets are **illustrative examples**, and every figure is **calculated**. **Nothing on this page was played on speakers or loaded
> into CamillaDSP**, and bi-amp is [not tested on real hardware](../recipes/bi-amp.md) by the maintainers.

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Find the wiring map for your system | [Wiring maps](#wiring-maps) |
| Know why channel 4 is not jack 4 | [Channels from 0, jacks from 1](#channels-from-0-jacks-from-1) |
| Know why each leg of a sub is at -6.02 dB | [The mono sum of a subwoofer](#the-mono-sum-of-a-subwoofer) |
| Connect active tweeters | [Tweeters come last](#tweeters-come-last) |
| Look up a limit, a `FAIL` or a `WARN` | [What is checked](#what-is-checked) |
| Check your own system | [Check your own routing](#check-your-own-routing) |
| Get a mixer and pipeline for CamillaDSP | [The CamillaDSP snippet](#the-camilladsp-snippet) |
| Look up an option or an exit status | [CLI reference](#cli-reference) |
| Know what a `PASS` leaves out | [Verifier Limits](#verifier-limits) |

| File | What it is |
|---|---|
| [`verify_dac_routing.py`](../../examples/dac-routing/verify_dac_routing.py) | The verifier. Standard library only, read-only, no network. It plays nothing, writes nothing and applies nothing |
| [`test_dac_routing.py`](../../examples/dac-routing/test_dac_routing.py) | Its tests |

## Who this is for

For people who run **a CamillaDSP of their own** on a class-compliant USB interface with 2, 4, 6, 8 or 10 outputs: a subwoofer, active speakers, or
several zones from one DAC.

**On the Docker stack of this project** the audio worker builds the configuration, and the root-owned device policy says which output drives what.
It has [layouts for up to four outputs](dac-and-mic-compatibility.md#outputs-and-layouts) and does not load the YAML of this script. You can still use
the verifier there to think a plan through, but read [the order trap](#the-order-trap) first.

The verifier takes a plan: which capture channel goes to which DAC channel, at what gain, through which filters. It draws the routing matrix, judges the
plan by fixed rules, and has [`garage_audio.dsp_linter`](../dsp-linter.md) judge the same plan as a CamillaDSP configuration.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root, in Bash. The outputs on this page are as printed. Where a command ends in
`sed`, its output is an excerpt, and `${PIPESTATUS[0]}` is then the exit status of the verifier and not that of `sed`.

Without options, the verifier judges the preset `garage-2-1-on-4-out`:

```sh
python3 examples/dac-routing/verify_dac_routing.py; echo "exit status: $?"
```

```text
DAC channel map and routing check

Preset: garage-2-1-on-4-out
  Two speakers and a sealed subwoofer on a 4-out USB interface; the fourth output stays open.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.
Capture channels: 2
DAC outputs: 4
Play cap: 180 min
Open on purpose: 3 (jack 4)

Routing matrix (channels count from 0, jacks from 1):

Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
main_left       0       -> 0           -> HP 80 LR4                  -> 2.5      -> -1      -> 0 (jack 1)
main_right      1       -> 0           -> HP 80 LR4                  -> 2.5      -> -1      -> 1 (jack 2)
subwoofer       0 + 1   -> -6.02/-6.02 -> LP 80 LR4                  -> 0        -> -1      -> 2 (jack 3)

Failures:
  none

Warnings:
  none

Linter cross-check: PASS (garage_audio.dsp_linter)

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: PASS
exit status: 0
```

How to read it:

- **Capture** is the input channel: 0 is left and 1 is right. `0 + 1` is a mono sum of both.
- **Mixer dB** is the gain of each source, in the same order.
- **Filter chain**: `HP 80 LR4` is a high-pass at 80 Hz, Linkwitz-Riley, 4th order (24 dB per octave). `LP` is a low-pass, `BW` is Butterworth.
  `PK`, `LS` and `HS` are a peaking filter, a low shelf and a high shelf. A `trim` is a level cut for the whole output.
- **Limiter** is in dBFS and always the last step.
- **DAC Out #** is the number for CamillaDSP, with the jack in brackets.
- **Open on purpose** lists the channels that the plan declares as unused.

These are all presets:

```sh
python3 examples/dac-routing/verify_dac_routing.py --list-presets; echo "exit status: $?"
```

```text
The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.
  stereo-2-0-on-2-out [PASS]: Two full-range speakers on a class-compliant 2-out USB DAC.
  garage-2-1-on-4-out [PASS] (default): Two speakers and a sealed subwoofer on a 4-out USB interface; the
      fourth output stays open.
  garage-2-1-on-8-out [PASS]: Two speakers and a ported subwoofer on an 8-out USB interface; five outputs
      stay open.
  active-biamp-2-1-on-6-out [PASS]: Active two-way speakers and a sealed subwoofer on a 6-out USB interface.
  active-biamp-2-1-on-8-out [PASS]: Active two-way speakers and a ported subwoofer on an 8-out USB
      interface.
  dual-sub-2-2-on-4-out [PASS]: Two speakers and two sealed subwoofers with their own delays; every output
      is used.
  four-zone-workshop-on-8-out [PASS]: Four stereo zones with their own trims and delays on an 8-out USB
      interface.
  long-session-limiter-near-cap [WARN]: A 300-minute session over a play cap of 240 minutes, with limiters
      at only -0.5 dBFS.
  undeclared-spare-outputs [WARN]: A 2.1 system on an 8-out USB interface that does not say that five
      outputs stay open.
  hot-sub-mono-sum-0db [FAIL]: A subwoofer that gets L and R at 0 dB each, so that bass is up to 6 dB too
      loud.
  bare-biamp-tweeter-no-hpf [FAIL]: Tweeters directly on the amplifier without any high-pass.
  biamp-tweeter-hpf-600hz [FAIL]: Tweeters with a high-pass at 600 Hz, below the floor of 800 Hz.
  ported-sub-missing-subsonic [FAIL]: A ported subwoofer without a subsonic high-pass.
  dac-channel-out-of-range [FAIL]: A subwoofer on channel 4 of a 4-out interface: the number of the jack,
      not the channel.
  duplicate-output-collision [FAIL]: A subwoofer on the DAC channel of the right speaker.
exit status: 0
```

The status in brackets is the expected one. `--all` really judges them. Its exit status is 1, because six of them fail on purpose:

```sh
python3 examples/dac-routing/verify_dac_routing.py --all; echo "exit status: $?"
```

```text
DAC channel map and routing check of all presets
The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.

Status  Exit  Preset                            Routed  Fails  Warns  Linter
PASS    0     stereo-2-0-on-2-out                  2/2      0      0  PASS
PASS    0     garage-2-1-on-4-out                  3/4      0      0  PASS
PASS    0     garage-2-1-on-8-out                  3/8      0      0  PASS
PASS    0     active-biamp-2-1-on-6-out            5/6      0      0  PASS
PASS    0     active-biamp-2-1-on-8-out            5/8      0      0  PASS
PASS    0     dual-sub-2-2-on-4-out                4/4      0      0  PASS
PASS    0     four-zone-workshop-on-8-out          8/8      0      0  PASS
WARN    0     long-session-limiter-near-cap        3/4      0      4  PASS
WARN    0     undeclared-spare-outputs             3/8      0      1  PASS
FAIL    1     hot-sub-mono-sum-0db                 3/4      1      0  FAIL
FAIL    1     bare-biamp-tweeter-no-hpf            5/6      2      0  FAIL
FAIL    1     biamp-tweeter-hpf-600hz              5/6      2      0  FAIL
FAIL    1     ported-sub-missing-subsonic          3/4      1      0  FAIL
FAIL    1     dac-channel-out-of-range             3/4      1      0  FAIL
FAIL    1     duplicate-output-collision           3/4      1      0  FAIL

15 presets: 7 PASS, 2 WARN, 6 FAIL

Status: FAIL (the worst one)
exit status: 1
```

## Wiring maps

Every map below is a preset of the verifier. How the tables work:

- **DAC channel** counts from 0, as in CamillaDSP and ALSA. **Jack** counts from 1, as on most interfaces.
- **Capture** is 0 for left and 1 for right. **Gain per leg** is the mixer gain of each source.
- **The chain runs from left to right:** crossover, trim, delay, limiter. All crossovers are 4th order: `LR4` or, for the subsonic filter, `BW4`.
- **The amplifier numbers are only an example.** Write your own on both ends of every cable: [label and verify](hardware-wiring-and-safety.md#label-and-verify).

**Crossovers, trims and delays are illustrative.** Take yours from data sheets and measurements.

This is the way of the signal, here for 2.1 on a 4-out interface:

```text
capture 0 (L) --+------------------ 0 dB --> HP 80, delay, limiter --> DAC 0 = jack 1 --> amp 1 --> left speaker
                |
                +-- -6.02 dB --+
                               +-----------> LP 80, limiter ---------> DAC 2 = jack 3 --> amp 3 --> subwoofer
                +-- -6.02 dB --+
                |
capture 1 (R) --+------------------ 0 dB --> HP 80, delay, limiter --> DAC 1 = jack 2 --> amp 2 --> right speaker

                                             (nothing) -------------- DAC 3 = jack 4, open
```

### 2.0 stereo on a 2-out DAC

Preset `stereo-2-0-on-2-out`. Two full-range or passive speakers. Nothing is filtered, but each output still has its limiter.

| DAC channel | Jack | Role | Capture | Gain per leg | Chain | Feeds |
|---|---|---|---|---|---|---|
| 0 | 1 | `main_left` | 0 | 0 dB | Limiter -1 dBFS | Amp 1, left speaker |
| 1 | 2 | `main_right` | 1 | 0 dB | Limiter -1 dBFS | Amp 2, right speaker |

### 2.1 on a 4-out interface

Preset `garage-2-1-on-4-out`, with a **sealed** subwoofer. The output is in the [quick start](#quick-start).

| DAC channel | Jack | Role | Capture | Gain per leg | Chain | Feeds |
|---|---|---|---|---|---|---|
| 0 | 1 | `main_left` | 0 | 0 dB | HP 80 LR4, delay 2.5 ms, limiter -1 dBFS | Amp 1, left speaker |
| 1 | 2 | `main_right` | 1 | 0 dB | HP 80 LR4, delay 2.5 ms, limiter -1 dBFS | Amp 2, right speaker |
| 2 | 3 | `subwoofer` | 0 + 1 | -6.02 dB each | LP 80 LR4, limiter -1 dBFS | Amp 3 or powered sub |
| 3 | 4 | Unused, declared | | | | Nothing connected |

The delay is on the speakers because here the subwoofer is the late one. If yours is early, delay the subwoofer:
[who arrives first](phase-and-crossover-alignment-guide.md#delay-who-arrives-first).

### 2.1 on an 8-out interface

Preset `garage-2-1-on-8-out`, with a **ported** subwoofer tuned to 30 Hz. The first three jacks are the same as on the small interface.

| DAC channel | Jack | Role | Capture | Gain per leg | Chain | Feeds |
|---|---|---|---|---|---|---|
| 0 | 1 | `main_left` | 0 | 0 dB | HP 80 LR4, delay 1.5 ms, limiter -1 dBFS | Amp 1, left speaker |
| 1 | 2 | `main_right` | 1 | 0 dB | HP 80 LR4, delay 1.5 ms, limiter -1 dBFS | Amp 2, right speaker |
| 2 | 3 | `subwoofer` | 0 + 1 | -6.02 dB each | **HP 28 BW4**, LP 80 LR4, limiter -1 dBFS | Amp 3, ported sub |
| 3 to 7 | 4 to 8 | Unused, declared | | | | Nothing connected |

### Active bi-amp 2.1 on a 6-out interface

Preset `active-biamp-2-1-on-6-out`, with a **sealed** subwoofer. **Do not connect channels 2 and 3 to tweeters yet:** first read
[Tweeters come last](#tweeters-come-last).

| DAC channel | Jack | Role | Capture | Gain per leg | Chain | Feeds |
|---|---|---|---|---|---|---|
| 0 | 1 | `woofer_left` | 0 | 0 dB | HP 80 LR4, LP 2000 LR4, delay 0.1 ms, limiter -1 dBFS | Amp 1, left woofer |
| 1 | 2 | `woofer_right` | 1 | 0 dB | HP 80 LR4, LP 2000 LR4, delay 0.1 ms, limiter -1 dBFS | Amp 2, right woofer |
| 2 | 3 | `tweeter_left` | 0 | 0 dB | **HP 2000 LR4**, trim -4 dB, limiter -1 dBFS | Amp 3, series capacitor, left tweeter |
| 3 | 4 | `tweeter_right` | 1 | 0 dB | **HP 2000 LR4**, trim -4 dB, limiter -1 dBFS | Amp 4, series capacitor, right tweeter |
| 4 | 5 | `subwoofer` | 0 + 1 | -6.02 dB each | LP 80 LR4, limiter -1 dBFS | Amp 5 or powered sub |
| 5 | 6 | Unused, declared | | | | Nothing connected |

### Active bi-amp 2.1 on an 8-out interface

Preset `active-biamp-2-1-on-8-out`, with a **ported** subwoofer tuned to 30 Hz.

| DAC channel | Jack | Role | Capture | Gain per leg | Chain | Feeds |
|---|---|---|---|---|---|---|
| 0 | 1 | `woofer_left` | 0 | 0 dB | HP 80 LR4, LP 2000 LR4, delay 0.1 ms, limiter -1 dBFS | Amp 1, left woofer |
| 1 | 2 | `woofer_right` | 1 | 0 dB | HP 80 LR4, LP 2000 LR4, delay 0.1 ms, limiter -1 dBFS | Amp 2, right woofer |
| 2 | 3 | `tweeter_left` | 0 | 0 dB | **HP 2000 LR4**, trim -4 dB, limiter -1 dBFS | Amp 3, series capacitor, left tweeter |
| 3 | 4 | `tweeter_right` | 1 | 0 dB | **HP 2000 LR4**, trim -4 dB, limiter -1 dBFS | Amp 4, series capacitor, right tweeter |
| 4 | 5 | `subwoofer` | 0 + 1 | -6.02 dB each | **HP 28 BW4**, LP 80 LR4, limiter -1 dBFS | Amp 5, ported sub |
| 5 to 7 | 6 to 8 | Unused, declared | | | | Nothing connected |

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset active-biamp-2-1-on-8-out; echo "exit status: $?"
```

```text
DAC channel map and routing check

Preset: active-biamp-2-1-on-8-out
  Active two-way speakers and a ported subwoofer on an 8-out USB interface.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.
Capture channels: 2
DAC outputs: 8
Play cap: 180 min
Open on purpose: 5 (jack 6), 6 (jack 7), 7 (jack 8)

Routing matrix (channels count from 0, jacks from 1):

Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
woofer_left     0       -> 0           -> HP 80 LR4, LP 2000 LR4     -> 0.1      -> -1      -> 0 (jack 1)
woofer_right    1       -> 0           -> HP 80 LR4, LP 2000 LR4     -> 0.1      -> -1      -> 1 (jack 2)
tweeter_left    0       -> 0           -> HP 2000 LR4, trim -4dB     -> 0        -> -1      -> 2 (jack 3)
tweeter_right   1       -> 0           -> HP 2000 LR4, trim -4dB     -> 0        -> -1      -> 3 (jack 4)
subwoofer       0 + 1   -> -6.02/-6.02 -> HP 28 BW4, LP 80 LR4       -> 0        -> -1      -> 4 (jack 5)

Failures:
  none

Warnings:
  none

Linter cross-check: PASS (garage_audio.dsp_linter)

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: PASS
exit status: 0
```

#### The order trap

**These presets put the woofers first. The `bi-amp` layout of the Docker stack puts the tweeters first**, and so does the starter profile
[`active-biamp-dual-sub.yml`](../../examples/dsp-profiles/active-biamp-dual-sub.yml). Both orders are fine. Wiring for one and loading the other sends
bass and midrange to the tweeters. Compare by role, never by position: [map the channels](active-biamp-guide.md#3-map-the-channels).

### Dual-sub 2.2 on a 4-out interface

Preset `dual-sub-2-2-on-4-out`. Two **sealed** subwoofers with their own delay and trim. Every output is used, so there is no spare.

| DAC channel | Jack | Role | Capture | Gain per leg | Chain | Feeds |
|---|---|---|---|---|---|---|
| 0 | 1 | `main_left` | 0 | 0 dB | HP 80 LR4, delay 4 ms, limiter -1 dBFS | Amp 1, left speaker |
| 1 | 2 | `main_right` | 1 | 0 dB | HP 80 LR4, delay 4 ms, limiter -1 dBFS | Amp 2, right speaker |
| 2 | 3 | `subwoofer`, "sub front" | 0 + 1 | -6.02 dB each | LP 80 LR4, limiter -1 dBFS | Amp 3, front sub |
| 3 | 4 | `subwoofer`, "sub rear" | 0 + 1 | -6.02 dB each | LP 80 LR4, trim -1.5 dB, delay 3.2 ms, limiter -1 dBFS | Amp 4, rear sub |

Both get the same mono sum. The -6.02 dB keeps each **output** at or below 0 dB. In the room the two add up again, so set their trims by
measuring: [add a second subwoofer](multi-sub-walkthrough.md).

### Four stereo zones on an 8-out interface

Preset `four-zone-workshop-on-8-out`. The same stereo music goes to four places, each with its own trim and delay.

| DAC channel | Jack | Role and label | Capture | Gain per leg | Chain | Feeds |
|---|---|---|---|---|---|---|
| 0 | 1 | `zone`, Bench L | 0 | 0 dB | Limiter -1 dBFS | Amp 1, bench left |
| 1 | 2 | `zone`, Bench R | 1 | 0 dB | Limiter -1 dBFS | Amp 1, bench right |
| 2 | 3 | `zone`, Lift L | 0 | 0 dB | Trim -2 dB, delay 6 ms, limiter -1 dBFS | Amp 2, lift left |
| 3 | 4 | `zone`, Lift R | 1 | 0 dB | Trim -2 dB, delay 6 ms, limiter -1 dBFS | Amp 2, lift right |
| 4 | 5 | `zone`, Lathe L | 0 | 0 dB | Trim -3 dB, delay 9 ms, limiter -1 dBFS | Amp 3, lathe left |
| 5 | 6 | `zone`, Lathe R | 1 | 0 dB | Trim -3 dB, delay 9 ms, limiter -1 dBFS | Amp 3, lathe right |
| 6 | 7 | `zone`, Door L | 0 | 0 dB | Trim -6 dB, delay 12 ms, limiter -1 dBFS | Amp 4, door left |
| 7 | 8 | `zone`, Door R | 1 | 0 dB | Trim -6 dB, delay 12 ms, limiter -1 dBFS | Amp 4, door right |

Here each amplifier is a stereo one.

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset four-zone-workshop-on-8-out; echo "exit status: $?"
```

```text
DAC channel map and routing check

Preset: four-zone-workshop-on-8-out
  Four stereo zones with their own trims and delays on an 8-out USB interface.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.
Capture channels: 2
DAC outputs: 8
Play cap: 180 min

Routing matrix (channels count from 0, jacks from 1):

Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
Bench L         0       -> 0           -> none                       -> 0        -> -1      -> 0 (jack 1)
Bench R         1       -> 0           -> none                       -> 0        -> -1      -> 1 (jack 2)
Lift L          0       -> 0           -> trim -2dB                  -> 6        -> -1      -> 2 (jack 3)
Lift R          1       -> 0           -> trim -2dB                  -> 6        -> -1      -> 3 (jack 4)
Lathe L         0       -> 0           -> trim -3dB                  -> 9        -> -1      -> 4 (jack 5)
Lathe R         1       -> 0           -> trim -3dB                  -> 9        -> -1      -> 5 (jack 6)
Door L          0       -> 0           -> trim -6dB                  -> 12       -> -1      -> 6 (jack 7)
Door R          1       -> 0           -> trim -6dB                  -> 12       -> -1      -> 7 (jack 8)

Failures:
  none

Warnings:
  none

Linter cross-check: PASS (garage_audio.dsp_linter)

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: PASS
exit status: 0
```

- **These are speakers with a full-range input.** A zone has no crossover, and the verifier demands none.
- **A mono zone** takes `0 + 1` at -6.02 dB each, like a subwoofer.
- **Delays between zones** depend on distance and on where you stand:
  [zones that arrive together](zone-sync-and-garage-climate-guide.md#zones-that-arrive-together).

**With a 10-out interface** two channels are left, 8 and 9. They can be a fifth stereo zone, a subwoofer and a spare, or two spares for the day a
jack breaks. The verifier reminds you to decide:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset four-zone-workshop-on-8-out --dac-outputs 10 \
  | sed -n '/^Warnings:/,$p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Warnings:
  [WARN] UNUSED_OUTPUTS: DAC outputs without a route: 8 (jack 9), 9 (jack 10).
      -> If they stay open on purpose, list them in unused_outputs and leave their jacks unconnected.

Linter cross-check: PASS (garage_audio.dsp_linter)

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: WARN
exit status: 0
```

Add the zone, or list 8 and 9 in `unused_outputs`, in [your own plan](#check-your-own-routing). First find out what the last two channels are: on some
interfaces they are a digital output or the headphones, and not two more line jacks.

## Channels from 0, jacks from 1

The interface has jacks 1, 2, 3 and 4. CamillaDSP has channels 0, 1, 2 and 3. **The channel is the number of the jack less 1:**

| Jack on the interface | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Channel in CamillaDSP and ALSA | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 |

It trips people up because both numbers look right. The cable is in the jack marked 4, so `dest: 4` goes into the file. On a 4-out interface, channel 4
does not exist, and the verifier says so:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset dac-channel-out-of-range; echo "exit status: $?"
```

```text
DAC channel map and routing check

Preset: dac-channel-out-of-range
  A subwoofer on channel 4 of a 4-out interface: the number of the jack, not the channel.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.
Capture channels: 2
DAC outputs: 4
Play cap: 180 min
Open on purpose: 2 (jack 3), 3 (jack 4)

Routing matrix (channels count from 0, jacks from 1):

Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
main_left       0       -> 0           -> HP 80 LR4                  -> 0        -> -1      -> 0 (jack 1)
main_right      1       -> 0           -> HP 80 LR4                  -> 0        -> -1      -> 1 (jack 2)
subwoofer       0 + 1   -> -6.02/-6.02 -> LP 80 LR4                  -> 0        -> -1      -> 4 (jack 5)

Failures:
  [FAIL] DAC_RANGE: subwoofer on DAC Out 4 (jack 5): DAC channel 4 does not exist; 4 outputs are channels 0
      to 3.
      -> Count from 0: the channel is the number of the jack less 1.

Warnings:
  none

Linter cross-check: FAIL (garage_audio.dsp_linter)
  - Mixer dac_routing: mapping[2]: dest must be a whole number from 0 to 3.

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: FAIL
exit status: 1
```

For jack 4, the channel is 3.

**On a larger interface the same mistake is valid.** Channel 4 exists there; it is just jack 5. This is the same plan with eight outputs:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset dac-channel-out-of-range --dac-outputs 8 \
  | sed -n '/^Output /,$p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
main_left       0       -> 0           -> HP 80 LR4                  -> 0        -> -1      -> 0 (jack 1)
main_right      1       -> 0           -> HP 80 LR4                  -> 0        -> -1      -> 1 (jack 2)
subwoofer       0 + 1   -> -6.02/-6.02 -> LP 80 LR4                  -> 0        -> -1      -> 4 (jack 5)

Failures:
  none

Warnings:
  [WARN] UNUSED_OUTPUTS: DAC outputs without a route: 5 (jack 6), 6 (jack 7), 7 (jack 8).
      -> If they stay open on purpose, list them in unused_outputs and leave their jacks unconnected.

Linter cross-check: PASS (garage_audio.dsp_linter)

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: WARN
exit status: 0
```

The failure is gone, and the subwoofer in jack 4 would stay silent. The warning is a hint, but only `4 (jack 5)` in the matrix shows the mistake.
**So compare the jack in every row with the cable in your hand.**

With active speakers, the same slip is dangerous. Suppose the cables are right, but every channel of the bi-amp map was typed as the number of its jack:

| Jack and cable | Should get | Gets, with every channel one too high |
|---|---|---|
| 1, left woofer | Left woofer | Nothing |
| 2, right woofer | Right woofer | Left woofer |
| **3, left tweeter** | Left tweeter, from 2000 Hz | **Right woofer, 80 to 2000 Hz** |
| 4, right tweeter | Right tweeter | Left tweeter |
| 5, subwoofer | Subwoofer | Right tweeter |

All five channels exist on a 6-out interface, so no range check can catch it. [Proving each jack](#tweeters-come-last) does.

Two outputs on one channel are always caught:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset duplicate-output-collision; echo "exit status: $?"
```

```text
DAC channel map and routing check

Preset: duplicate-output-collision
  A subwoofer on the DAC channel of the right speaker.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.
Capture channels: 2
DAC outputs: 4
Play cap: 180 min
Open on purpose: 2 (jack 3), 3 (jack 4)

Routing matrix (channels count from 0, jacks from 1):

Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
main_left       0       -> 0           -> HP 80 LR4                  -> 0        -> -1      -> 0 (jack 1)
main_right      1       -> 0           -> HP 80 LR4                  -> 0        -> -1      -> 1 (jack 2)
subwoofer       0 + 1   -> -6.02/-6.02 -> LP 80 LR4                  -> 0        -> -1      -> 1 (jack 2)

Failures:
  [FAIL] DAC_COLLISION: subwoofer on DAC Out 1 (jack 2): DAC channel 1 (jack 2) is already used by
      main_right.
      -> Give every output a DAC channel of its own.

Warnings:
  none

Linter cross-check: FAIL (garage_audio.dsp_linter)
  - Mixer dac_routing: has more than one mapping for output 1.

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: FAIL
exit status: 1
```

### When jack and channel do not match at all

"Less 1" is the usual case and not a law:

- **Some interfaces put other outputs in between**, such as headphones or S/PDIF, or repeat channels 0 and 1 on the headphones.
- **Some have a mixer or a routing matrix of their own**, set in a control program. It can send any channel to any jack, and it may change after a
  firmware update or a reset.
- **ALSA has more than one name for a device.** `hw:USB` opens the hardware as it is and refuses a channel count that it does not have.
  `plughw:CARD=USB` converts what does not fit, so a wrong channel count can go unnoticed. Prefer `hw:` with the exact count.

So look into the manual, write what is printed at the jack into `jack_label`, and test every jack. To see which modes your DAC offers:
[generate the device policy](dac-and-mic-compatibility.md#generate-the-device-policy), step 1. That step changes nothing.

## The mono sum of a subwoofer

One subwoofer plays the bass of both channels, so the mixer adds left and right. Bass is usually the same in both: it is **correlated**. Two equal
signals add up to twice the amplitude, and that is 6.02 dB more:

```text
20 * log10(1 + 1) = +6.02 dB
```

A bass note at -1 dBFS in both channels would become +5 dBFS. CamillaDSP can calculate with that, but the DAC cannot play it. The limiter at the end
catches it, by clipping: the bass is distorted, and an amplifier gets it at full level again and again.

**So take the same 6.02 dB off each leg.** Half plus half is one:

| Each leg | Sum of equal bass | Verifier |
|---|---|---|
| 0 dB | +6.02 dB | `FAIL` |
| -3 dB | +3.02 dB | `FAIL` |
| -6 dB | +0.02 dB | Accepted, the highest value that is |
| **-6.02 dB** | **0.00 dB** | **Accepted, use this one** |

The exact value is `20 * log10(0.5)`, which is -6.0206 dB. Two decimals are plenty.

This is what the check looks like at 0 dB:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset hot-sub-mono-sum-0db; echo "exit status: $?"
```

```text
DAC channel map and routing check

Preset: hot-sub-mono-sum-0db
  A subwoofer that gets L and R at 0 dB each, so that bass is up to 6 dB too loud.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.
Capture channels: 2
DAC outputs: 4
Play cap: 180 min
Open on purpose: 3 (jack 4)

Routing matrix (channels count from 0, jacks from 1):

Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
main_left       0       -> 0           -> HP 80 LR4                  -> 0        -> -1      -> 0 (jack 1)
main_right      1       -> 0           -> HP 80 LR4                  -> 0        -> -1      -> 1 (jack 2)
subwoofer       0 + 1   -> 0/0         -> LP 80 LR4                  -> 0        -> -1      -> 2 (jack 3)

Failures:
  [FAIL] SUB_SUM: subwoofer on DAC Out 2 (jack 3): This mono sum has a source at 0 dB; at most -6 dB each is
      safe.
      -> Set every source to -6.02 dB: the same bass in L and R adds up to 6 dB more than one of them.

Warnings:
  none

Linter cross-check: FAIL (garage_audio.dsp_linter)
  - Output 2: the chain reaches +6.02 dB at 0 Hz; the limit is 0 dB.

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: FAIL
exit status: 1
```

`SUB_SUM` judges the gain of the legs. The linter works out the level of the whole chain on its own and arrives at the same +6.02 dB. Setting the legs
right repairs it:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset hot-sub-mono-sum-0db --sub-sum-gain-db -6.02 \
  | sed -n '/^Failures:/,$p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Failures:
  none

Warnings:
  none

Linter cross-check: PASS (garage_audio.dsp_linter)

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: PASS
exit status: 0
```

- **What it costs:** bass that is in only one channel comes out 6 dB quieter. That is the price of never clipping.
- **Too little bass now?** Lower the main speakers with a trim, or turn up the subwoofer amplifier with care. Do not raise the legs.
- **Any other mono sum** has the same problem. `SUB_SUM` is only for subwoofers, but the linter catches a hot sum on every output and reports it as
  `DSP_LINTER`.
- **-6.02 dB is for two sources.** Four need -12.04 dB each. Four at -6.02 dB pass `SUB_SUM`, and `DSP_LINTER` fails them.

## Tweeters come last

In a passive speaker, a crossover keeps bass away from the tweeter. In an active bi-amp system that part is gone, and the tweeter hangs directly on
an amplifier. Its only filter is a line in a configuration file. If that line is missing, or the channel is wrong, a kick drum can destroy the tweeter
in a moment, at a level that sounds harmless.

This is a plan without that line:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset bare-biamp-tweeter-no-hpf; echo "exit status: $?"
```

```text
DAC channel map and routing check

Preset: bare-biamp-tweeter-no-hpf
  Tweeters directly on the amplifier without any high-pass.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.
Capture channels: 2
DAC outputs: 6
Play cap: 180 min
Open on purpose: 5 (jack 6)

Routing matrix (channels count from 0, jacks from 1):

Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
woofer_left     0       -> 0           -> HP 80 LR4, LP 2000 LR4     -> 0.1      -> -1      -> 0 (jack 1)
woofer_right    1       -> 0           -> HP 80 LR4, LP 2000 LR4     -> 0.1      -> -1      -> 1 (jack 2)
tweeter_left    0       -> 0           -> trim -4dB                  -> 0        -> -1      -> 2 (jack 3)
tweeter_right   1       -> 0           -> trim -4dB                  -> 0        -> -1      -> 3 (jack 4)
subwoofer       0 + 1   -> -6.02/-6.02 -> LP 80 LR4                  -> 0        -> -1      -> 4 (jack 5)

Failures:
  [FAIL] TWEETER_HPF: tweeter_left on DAC Out 2 (jack 3): This tweeter has no high-pass; at least 800 Hz is
      needed.
      -> Do not connect it. Add the high-pass that its data sheet asks for, and a series capacitor.
  [FAIL] TWEETER_HPF: tweeter_right on DAC Out 3 (jack 4): This tweeter has no high-pass; at least 800 Hz is
      needed.
      -> Do not connect it. Add the high-pass that its data sheet asks for, and a series capacitor.

Warnings:
  none

Linter cross-check: FAIL (garage_audio.dsp_linter)
  - Output 2 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
  - Output 3 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: FAIL
exit status: 1
```

**A high-pass that is too low is no better.** 800 Hz is the floor of this project for any tweeter:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset active-biamp-2-1-on-6-out --tweeter-hpf-hz 700; echo "exit status: $?"
```

```text
DAC channel map and routing check

Preset: active-biamp-2-1-on-6-out
  Active two-way speakers and a sealed subwoofer on a 6-out USB interface.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.
Overrides: --tweeter-hpf-hz 700
Capture channels: 2
DAC outputs: 6
Play cap: 180 min
Open on purpose: 5 (jack 6)

Routing matrix (channels count from 0, jacks from 1):

Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
woofer_left     0       -> 0           -> HP 80 LR4, LP 2000 LR4     -> 0.1      -> -1      -> 0 (jack 1)
woofer_right    1       -> 0           -> HP 80 LR4, LP 2000 LR4     -> 0.1      -> -1      -> 1 (jack 2)
tweeter_left    0       -> 0           -> HP 700 LR4, trim -4dB      -> 0        -> -1      -> 2 (jack 3)
tweeter_right   1       -> 0           -> HP 700 LR4, trim -4dB      -> 0        -> -1      -> 3 (jack 4)
subwoofer       0 + 1   -> -6.02/-6.02 -> LP 80 LR4                  -> 0        -> -1      -> 4 (jack 5)

Failures:
  [FAIL] TWEETER_HPF: tweeter_left on DAC Out 2 (jack 3): This tweeter has a high-pass at only 700 Hz; at
      least 800 Hz is needed.
      -> Do not connect it. Add the high-pass that its data sheet asks for, and a series capacitor.
  [FAIL] TWEETER_HPF: tweeter_right on DAC Out 3 (jack 4): This tweeter has a high-pass at only 700 Hz; at
      least 800 Hz is needed.
      -> Do not connect it. Add the high-pass that its data sheet asks for, and a series capacitor.

Warnings:
  none

Linter cross-check: FAIL (garage_audio.dsp_linter)
  - Output 2 feeds a tweeter and has a high-pass at only 700 Hz; at least 800 Hz is needed.
  - Output 3 feeds a tweeter and has a high-pass at only 700 Hz; at least 800 Hz is needed.

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: FAIL
exit status: 1
```

**800 Hz is a floor and not a recommendation.** Many dome tweeters need 2000 Hz or more. Use the highest of 800 Hz, twice the resonance of the tweeter, and
the lowest crossover that its maker allows: [how low may the high-pass go](active-biamp-guide.md#why-bi-amp-and-what-can-go-wrong). The verifier
knows only the 800 Hz. To hold the plan to your own floor, see [the second linter run](#with-your-own-tweeter-floor).

### Prove the jacks first

Do this for a new system and after **every** change of the wiring, the configuration, the interface or its firmware. It goes with the
[pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) and the [first power-on](active-biamp-guide.md#5-first-power-on) of
the bi-amp guide. **If a step fails, stop and switch the amplifiers off.**

**1. Tweeters off.**

- [ ] All amplifiers off and unplugged.
- [ ] **The tweeters are disconnected** at the speaker. "Tweeter amplifier off" alone protects them only until somebody switches it on.
- [ ] The metal links between the terminals of woofer and tweeter are removed.

**2. The plan and the file.**

- [ ] The verifier says `PASS` for your own plan, and you have read every row of the matrix.
- [ ] The file that CamillaDSP **really runs** is the checked one: [lint it as well](camilladsp-safety-linting-guide.md#lint-your-own-configuration),
      with the tweeter outputs named.

**3. The routing, with single quiet tones.**

- [ ] Connect a cheap full-range speaker in place of each tweeter.
- [ ] DAC and host on first, amplifiers **last** and at minimum.
- [ ] Send a short sine to one output at a time, **through CamillaDSP and at -20 dBFS or below**. For the tweeter outputs, use the crossover frequency or
      above.
- [ ] The right speaker plays, and only that one. Tick it off in the table.

**4. The high-pass, on the hardware.** The bi-amp guide stops at single tones. This step also proves the filter, and is only allowed because **no tweeter is
connected**. Choose one:

- [ ] **Listen:** play a slow sweep at -20 dBFS or below through the full-range test speaker on each tweeter jack. The bass and lower midrange must be
      missing, and the sound must come in towards the crossover. If you hear bass, stop.
- [ ] **Measure the jack**, which is better: disconnect the amplifier, and take the jack to an oscilloscope or to a line input with +48 V switched off.
      Compare tones of the same level.

For a high-pass at 2000 Hz, LR4, expect about this, relative to the level well above the crossover (calculated):

| Tone | 2000 Hz | 1000 Hz | 500 Hz | 250 Hz |
|---|---|---|---|---|
| Level | -6 dB | -25 dB | -48 dB | -72 dB |

The lowest values may drown in noise. What matters is that the level falls steeply. **If 500 Hz is as loud as 5000 Hz, there is no high-pass on that jack.**

**5. Only now the tweeters.**

- [ ] Amplifiers off. Connect the tweeters, each with its [series capacitor](active-biamp-guide.md#2-fit-the-capacitor).
- [ ] Amplifiers on last and at minimum. Repeat the quiet tones of step 3.
- [ ] Music at a very low volume, then up in small steps. Stop at any buzz, rattle or smell.

When you finish: **amplifiers off first**.

> **Never point a test program such as `speaker-test` straight at `hw:USB` while a tweeter is connected.** It goes past CamillaDSP, so no high-pass, trim or
> limiter is in the way. The same is true for any player that opens the DAC directly.

**The capacitor is belt and braces.** In series with the tweeter it blocks DC and weakens thumps and misrouted bass, which no DSP can do once the signal
has left it. With 6 dB per octave it is far too gentle to be the crossover, so it **never replaces the high-pass**. The verifier recommends it, but cannot
see whether it is there.

## Ported subwoofers

Below the tuning of its port, a ported subwoofer loses its grip: the air slides in and out, and nothing but the suspension holds the cone. You hear less while
the cone moves more. A subsonic high-pass takes these notes away before the amplifier sees them.

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset ported-sub-missing-subsonic; echo "exit status: $?"
```

```text
DAC channel map and routing check

Preset: ported-sub-missing-subsonic
  A ported subwoofer without a subsonic high-pass.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.
Capture channels: 2
DAC outputs: 4
Play cap: 180 min
Open on purpose: 3 (jack 4)

Routing matrix (channels count from 0, jacks from 1):

Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
main_left       0       -> 0           -> HP 80 LR4                  -> 0        -> -1      -> 0 (jack 1)
main_right      1       -> 0           -> HP 80 LR4                  -> 0        -> -1      -> 1 (jack 2)
subwoofer       0 + 1   -> -6.02/-6.02 -> LP 80 LR4                  -> 0        -> -1      -> 2 (jack 3)

Failures:
  [FAIL] SUBSONIC_HPF: subwoofer on DAC Out 2 (jack 3): This ported subwoofer has no subsonic high-pass.
      -> Add a high-pass slightly below the port tuning: below it, the air in the port no longer holds the
         cone.

Warnings:
  none

Linter cross-check: FAIL (garage_audio.dsp_linter)
  - Output 2 feeds a ported subwoofer and has no subsonic high-pass on every way to it; at least 19.5 Hz is
    needed for a port tuned to 30 Hz.

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: FAIL
exit status: 1
```

Say `"ported": true` in your plan, **or this check never runs**. And give the tuning:

| Subsonic high-pass | Verifier |
|---|---|
| None | `FAIL`, `SUBSONIC_HPF` |
| Below 0.65 times the tuning, so below 19.5 Hz for a port at 30 Hz | `FAIL`, `SUBSONIC_HPF` |
| 0.65 times the tuning or above | Accepted |
| There, but the plan has no `port_tuning_hz` | `WARN`, `PORT_TUNING`: the corner was not judged |

**Read 0.65 as an alarm limit.** The enclosure guide [recommends 0.8 times the tuning](subwoofer-enclosure-and-subsonic-protection.md#why-a-ported-sub-unloads),
which is 24 Hz for a port at 30 Hz. The presets use 28 Hz: safer for the cone, but it gives away some of the lowest bass. A **sealed** subwoofer has no port
and needs no `ported`.

## What is checked

### Limits

| Value | Allowed | Why |
|---|---|---|
| Any gain: source, trim, equalizer | **0 dB or less** | A boost uses up headroom and asks the amplifier for more power. Lower the others instead |
| Each source of a subwoofer with two or more | **-6 dB or less**, best -6.02 dB | [The mono sum](#the-mono-sum-of-a-subwoofer) |
| High-pass of a tweeter | **800 Hz or above** | [Tweeters come last](#tweeters-come-last) |
| Low-pass of a subwoofer | Must be there | Without it, the subwoofer plays voices |
| Subsonic high-pass of a ported subwoofer | **0.65 times the tuning or above** | [Ported subwoofers](#ported-subwoofers) |
| Limiter | **-12.0 to -0.1 dBFS**, on every output | The same range as on the [audio worker](safety-invariants.md#limiter-headroom-and-cuts) |
| Delay | **0 to 20 ms** | Nothing can play before it arrives: delay the others instead. A stored configuration accepts at most 20 ms |
| Play cap | **240 minutes or less** | A forgotten system stops within 4 hours. The verifier only compares numbers: it stops nothing |

**A limiter is no protection against heat.** It bounds peaks and not the power over time. -1 dBFS suits no driver in particular:
[work out your own](gain-staging-and-limiter-guide.md#5-set-the-limiter).

### FAIL

One `FAIL` makes the whole plan `FAIL`, with exit status 1.

| Code | When |
|---|---|
| `DAC_RANGE` | The DAC channel does not exist |
| `DAC_COLLISION` | Two outputs use the same DAC channel |
| `CAPTURE_RANGE` | The capture channel does not exist |
| `NO_SOURCE` | An output has no source |
| `TWEETER_HPF` | A tweeter has no high-pass, or only one below 800 Hz |
| `SUB_SUM` | A subwoofer has two or more sources, and one of them is above -6 dB |
| `SUB_LOWPASS` | A subwoofer has no low-pass |
| `SUBSONIC_HPF` | A ported subwoofer has no high-pass, or one below 0.65 times the tuning |
| `LIMITER` | No limiter, or one outside -12 to -0.1 dBFS |
| `GAIN_BOOST` | A gain above 0 dB |
| `DELAY_NEGATIVE` | A delay below 0 ms |
| `DELAY_CAP` | A delay above 20 ms, the most that a stored configuration accepts. Check the units and distances |
| `PLAY_CAP` | A play cap above 240 minutes |
| `DSP_LINTER` | The linter fails the plan, and none of the checks above does |

### WARN

**A `WARN` has exit status 0**, so a script that looks only at that will miss it.

| Code | When |
|---|---|
| `UNUSED_OUTPUTS` | DAC outputs have no route, and `unused_outputs` does not list them |
| `UNUSED_DECLARATION` | `unused_outputs` lists a channel that is in use or does not exist |
| `LIMITER_HOT` | A limiter above -1 dBFS, up to the limit of -0.1 dBFS. Exactly -1 is fine |
| `SESSION` | `session_minutes` is longer than the play cap |
| `PORT_TUNING` | A ported subwoofer without `port_tuning_hz` |
| `DUPLICATE_SOURCE` | The same capture channel is in one output more than once |
| `PASSBAND` | The highest high-pass of an output is at or above its lowest low-pass, so it is nearly silent |
| `WOOFER_LOWPASS` | A `woofer_left` or `woofer_right` without a low-pass, in a plan that has tweeters |

If the linter only warns, and no other check says anything, `DSP_LINTER` appears here too.

Two of them in one plan:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset long-session-limiter-near-cap \
  | sed -n '/^Warnings:/,$p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Warnings:
  [WARN] LIMITER_HOT: main_left on DAC Out 0 (jack 1): Its limiter at -0.5 dBFS leaves little room for peaks
      between the samples.
      -> Prefer -1 dBFS or less.
  [WARN] LIMITER_HOT: main_right on DAC Out 1 (jack 2): Its limiter at -0.5 dBFS leaves little room for
      peaks between the samples.
      -> Prefer -1 dBFS or less.
  [WARN] LIMITER_HOT: subwoofer on DAC Out 2 (jack 3): Its limiter at -0.5 dBFS leaves little room for peaks
      between the samples.
      -> Prefer -1 dBFS or less.
  [WARN] SESSION: A session of 300 minutes is longer than the play cap of 240 minutes.
      -> Plan a break, and start playback again by hand.

Linter cross-check: PASS (garage_audio.dsp_linter)

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: WARN
exit status: 0
```

### The linter cross-check

The verifier builds the CamillaDSP configuration of the plan in memory and gives it to [`garage_audio.dsp_linter`](../dsp-linter.md), with the tweeters and
the ported subwoofers named. The linter calculates the level of every chain at every frequency, so it finds what no single gain shows. **The worse
of the two verdicts counts.** Its messages are under `Linter cross-check`. It counts outputs from 0 and gives no jacks.

The two do not judge the same things. The linter has no play cap and accepts any limiter up to 0 dBFS, so it can say `PASS` where the verifier fails a
plan.

## Check your own routing

A plan is one JSON object. Start from the preset that is nearest to your system, because `plan` in the JSON output is a complete one:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset active-biamp-2-1-on-6-out --json \
  | python3 -c 'import json, sys; print(json.dumps(json.load(sys.stdin)["plan"], indent=2))' > /tmp/my-biamp.json
```

Or write a short one. This is a 2.1 system with a ported subwoofer on a 4-out interface, and the last jack feeds a mono speaker at the bench:

```sh
cat > /tmp/my-routing.json <<'EOF'
{
  "capture_channels": 2,
  "dac_outputs": 4,
  "play_cap_minutes": 180,
  "session_minutes": 120,
  "unused_outputs": [],
  "outputs": [
    {
      "dac_channel": 0, "role": "main_left", "jack_label": "OUT 1",
      "sources": [{"capture": 0, "gain_db": 0}],
      "filters": [{"type": "highpass", "freq_hz": 80}],
      "delay_ms": 1.5, "limiter_dbfs": -3
    },
    {
      "dac_channel": 1, "role": "main_right", "jack_label": "OUT 2",
      "sources": [{"capture": 1, "gain_db": 0}],
      "filters": [{"type": "highpass", "freq_hz": 80}],
      "delay_ms": 1.5, "limiter_dbfs": -3
    },
    {
      "dac_channel": 2, "role": "subwoofer", "jack_label": "OUT 3",
      "sources": [{"capture": 0, "gain_db": -6.02}, {"capture": 1, "gain_db": -6.02}],
      "filters": [
        {"type": "highpass", "freq_hz": 24, "order": 4, "family": "butterworth"},
        {"type": "lowpass", "freq_hz": 80, "order": 4, "family": "linkwitz_riley"},
        {"type": "peaking", "freq_hz": 45, "gain_db": -4, "q": 3}
      ],
      "limiter_dbfs": -6, "ported": true, "port_tuning_hz": 30
    },
    {
      "dac_channel": 3, "role": "zone", "label": "Bench mono", "jack_label": "OUT 4",
      "sources": [{"capture": 0, "gain_db": -6.02}, {"capture": 1, "gain_db": -6.02}],
      "trim_db": -3, "limiter_dbfs": -3
    }
  ]
}
EOF
```

```sh
python3 examples/dac-routing/verify_dac_routing.py --plan-file /tmp/my-routing.json; echo "exit status: $?"
```

```text
DAC channel map and routing check

Plan: from --plan-file
Capture channels: 2
DAC outputs: 4
Play cap: 180 min, session 120 min

Routing matrix (channels count from 0, jacks from 1):

Output          Capture -> Mixer dB    -> Filter chain (Hz)          -> Delay ms -> Limiter -> DAC Out #
----------------------------------------------------------------------------------------------------------
main_left       0       -> 0           -> HP 80 LR4                  -> 1.5      -> -3      -> 0 (jack 1)
                                                                                               OUT 1
main_right      1       -> 0           -> HP 80 LR4                  -> 1.5      -> -3      -> 1 (jack 2)
                                                                                               OUT 2
subwoofer       0 + 1   -> -6.02/-6.02 -> HP 24 BW4, LP 80 LR4, PK   -> 0        -> -6      -> 2 (jack 3)
                                          45 -4dB                                              OUT 3
Bench mono      0 + 1   -> -6.02/-6.02 -> trim -3dB                  -> 0        -> -3      -> 3 (jack 4)
                                                                                               OUT 4

Failures:
  none

Warnings:
  none

Linter cross-check: PASS (garage_audio.dsp_linter)

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: PASS
exit status: 0
```

### The plan

| Key | Required | Value |
|---|---|---|
| `capture_channels` | Yes | 1 to 64. 2 for stereo |
| `dac_outputs` | Yes | 1 to 64. The channel count that you open the DAC with, not the number of jacks you use |
| `play_cap_minutes` | Yes | 1 to 100000, but above 240 is a `FAIL` |
| `outputs` | Yes | A list of 1 to 64 outputs |
| `session_minutes` | No | How long you want to listen |
| `unused_outputs` | No | A list of DAC channels that stay open on purpose |

Each output:

| Key | Required | Value |
|---|---|---|
| `dac_channel` | Yes | From **0** |
| `role` | Yes | `main_left`, `main_right`, `woofer_left`, `woofer_right`, `tweeter_left`, `tweeter_right`, `subwoofer` or `zone` |
| `sources` | Yes | A list of `{"capture": 0, "gain_db": -6.02}`. Both keys are required |
| `limiter_dbfs` | In effect | Without it, or with `null`, the plan is read but fails |
| `filters` | No | A list of up to 32 filters, see below |
| `trim_db`, `delay_ms` | No | Default 0 |
| `label`, `jack_label` | No | 1 to 40 printable ASCII characters. The default of `label` is the role |
| `ported` | No | `true` or `false`, only for a subwoofer. Default `false` |
| `port_tuning_hz` | No | 5 to 200, only with `"ported": true` |

Each filter:

| `type` | Other keys |
|---|---|
| `highpass`, `lowpass` | `freq_hz`, and optional `order` (1 to 8, default 4) and `family` (`linkwitz_riley`, the default, or `butterworth`). Linkwitz-Riley needs an even order |
| `peaking`, `lowshelf`, `highshelf` | `freq_hz`, `gain_db`, and optional `q` (0.1 to 20, default 0.707) |

`freq_hz` is 1 to 20000. The file can be up to 1 MiB.

- **The role decides what is checked.** Only `tweeter_left` and `tweeter_right` need a high-pass at 800 Hz. **A tweeter that you call `zone` or `main_left`
  is not protected by any check.**
- **An unknown key is refused.** A typing error such as `"portd": true` would otherwise switch a check off.
- **Values outside the safe limits are accepted as input**, so that you get a `FAIL` with a reason.

Change single values without touching the file. `--plan-file` and the value options go together:

```sh
python3 examples/dac-routing/verify_dac_routing.py --plan-file /tmp/my-routing.json --subsonic-hpf-hz 18 --limiter-dbfs -0.5 \
  | sed -n '/^Failures:/,$p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Failures:
  [FAIL] SUBSONIC_HPF: subwoofer on DAC Out 2 (jack 3): The subsonic high-pass at 18 Hz is below 19.5 Hz,
      0.65 times the port tuning of 30 Hz.
      -> Add a high-pass slightly below the port tuning: below it, the air in the port no longer holds the
         cone.

Warnings:
  [WARN] LIMITER_HOT: main_left on DAC Out 0 (jack 1): Its limiter at -0.5 dBFS leaves little room for peaks
      between the samples.
      -> Prefer -1 dBFS or less.
  [WARN] LIMITER_HOT: main_right on DAC Out 1 (jack 2): Its limiter at -0.5 dBFS leaves little room for
      peaks between the samples.
      -> Prefer -1 dBFS or less.
  [WARN] LIMITER_HOT: subwoofer on DAC Out 2 (jack 3): Its limiter at -0.5 dBFS leaves little room for peaks
      between the samples.
      -> Prefer -1 dBFS or less.
  [WARN] LIMITER_HOT: Bench mono on DAC Out 3 (jack 4): Its limiter at -0.5 dBFS leaves little room for
      peaks between the samples.
      -> Prefer -1 dBFS or less.

Linter cross-check: FAIL (garage_audio.dsp_linter)
  - Output 2 feeds a ported subwoofer and has a high-pass at only 18 Hz; at least 19.5 Hz is needed for a
    port tuned to 30 Hz.

Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a speaker
that can take it.

Status: FAIL
exit status: 1
```

## The CamillaDSP snippet

`--emit-yaml` prints the mixer, the filters and the pipeline, and nothing else:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset stereo-2-0-on-2-out --emit-yaml; echo "exit status: $?"
```

```text
# CamillaDSP routing, cut-only, not applied. Status: PASS
# Add your devices section: 2 capture and 2 playback channels.
# Channels count from 0, jacks from 1. The limiter is a filter and ends every chain.
mixers:
  dac_routing:
    channels:
      in: 2
      out: 2
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
filters:
  out0_main_left_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: true
  out1_main_right_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: true
processors: {}
pipeline:
  - type: Mixer
    name: dac_routing
  - type: Filter
    description: "main_left, jack 1"
    channels: [0]
    names: [out0_main_left_limiter]
  - type: Filter
    description: "main_right, jack 2"
    channels: [1]
    names: [out1_main_right_limiter]
exit status: 0
```

- **It is printed, not applied**, and it is not complete: you add the `devices` section. Its channel counts have to match the first comment.
- **The mixer** has one `mapping` entry for each output. `dest` is the DAC channel and `channel` the capture channel, both from 0.
- **The chain** of each output has its own `Filter` step: the filters in the order of your plan, then trim, delay and limiter.
- **The limiter is a filter** in CamillaDSP and not a processor, so `processors` is empty.
- **The filter names** contain the channel and the role, such as `out2_tweeter_left_highpass`, so a mix-up is easier to see.

The playback part of `devices` could contain this for an 8-out interface. It is a fragment; sample rate, format and capture are missing:

```yaml
devices:
  playback:
    type: Alsa
    device: "hw:USB"
    channels: 8
```

**A plan that fails is still printed**, with a warning at the top and exit status 1:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset bare-biamp-tweeter-no-hpf --emit-yaml \
  | sed -n '1,4p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
# CamillaDSP routing, cut-only, not applied. Status: FAIL
# DO NOT LOAD: this plan failed. Run it without --emit-yaml for the reasons.
# Add your devices section: 2 capture and 6 playback channels.
# Channels count from 0, jacks from 1. The limiter is a filter and ends every chain.
exit status: 1
```

A plan with a gain above 0 dB is not printed at all. You get one line on standard error:

```sh
python3 examples/dac-routing/verify_dac_routing.py --sub-sum-gain-db 3 --emit-yaml; echo "exit status: $?"
```

```text
note: no YAML: the plan has a gain above 0 dB, and only cut-only YAML is printed
exit status: 1
```

### With your own tweeter floor

The verifier always uses 800 Hz. The [linter example](camilladsp-safety-linting-guide.md) takes the floor of **your** tweeter, here 1800 Hz, and reads the
snippet from standard input:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset active-biamp-2-1-on-8-out --emit-yaml \
  | python3 examples/dsp-linter/lint_dsp_config.py --config - --sample-rate 48000 --speaker-mode biamp \
      --tweeter-channel 2 --tweeter-channel 3 --tweeter-hpf-floor 1800 --ported-sub-channel 4 --port-tuning-hz 30
echo "exit status: $?"
```

```text
DSP Config Audit: standard input (YAML)

CamillaDSP configuration at 48000 Hz
  Output 0: peak -0.03 dB at 401 Hz, limiter -1 dBFS, high-pass 80 Hz
  Output 1: peak -0.03 dB at 401 Hz, limiter -1 dBFS, high-pass 80 Hz
  Output 2: peak -4.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 2000 Hz
  Output 3: peak -4.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 2000 Hz
  Output 4: peak -0.77 dB at 39.73 Hz, limiter -1 dBFS, high-pass 28 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 1800 Hz or above.
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
Read-only: nothing was changed and no sound was played.
exit status: 0
```

Do the same with the complete file once your `devices` section is in it. Then `--sample-rate` is not needed.

## CLI reference

```text
python3 examples/dac-routing/verify_dac_routing.py [--preset NAME | --plan-file FILE] [value options] [--json | --emit-yaml]
python3 examples/dac-routing/verify_dac_routing.py --all | --list-presets [--json]
```

| Option | Meaning |
|---|---|
| `--preset NAME` | A built-in plan. Default: `garage-2-1-on-4-out` |
| `--plan-file FILE` | Your own plan, a JSON file |
| `--all` | Judge every preset. The worst status decides |
| `--list-presets` | List the presets and stop |
| `--json`, `--format json` | JSON instead of text |
| `--emit-yaml` | Only the CamillaDSP YAML. Not with `--all`, `--list-presets`, `--json` or `--format` |

These replace one value of the plan. They do not go with `--all` or `--list-presets`:

| Option | Changes |
|---|---|
| `--dac-outputs N` | Outputs of the DAC. Unused channels that no longer exist are dropped from `unused_outputs` |
| `--capture-channels N` | Channels of the capture device |
| `--play-cap-min N`, `--session-min N` | Play cap and session, in minutes |
| `--limiter-dbfs N` | The limiter of every output |
| `--tweeter-hpf-hz N` | The high-pass of every tweeter. Adds one if it is missing |
| `--sub-sum-gain-db N` | Each source of every subwoofer that has two or more |
| `--sub-lowpass-hz N` | The low-pass of every subwoofer. Adds one if it is missing |
| `--subsonic-hpf-hz N` | The subsonic high-pass of every **ported** subwoofer. Adds one if it is missing |
| `--sub-delay-ms N` | The delay of every subwoofer |

**An option changes the plan that is judged, not your file and not CamillaDSP.** If `--tweeter-hpf-hz 2000` turns a `FAIL` into a `PASS`, your
configuration still needs the filter.

| Exit status | Meaning |
|---|---|
| 0 | `PASS` **or `WARN`** |
| 1 | `FAIL` |
| 2 | Invalid input. One line `error: ...` on standard error, and nothing on standard output |

### JSON for scripts

The start of the report:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset dac-channel-out-of-range --json | python3 -m json.tool \
  | sed -n '1,16p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
{
    "schema_version": 1,
    "kind": "dac_routing_report",
    "read_only": true,
    "applied": false,
    "live_sound_changed": false,
    "preset": "dac-channel-out-of-range",
    "description": "A subwoofer on channel 4 of a 4-out interface: the number of the jack, not the channel.",
    "status": "FAIL",
    "ok": false,
    "exit_status": 1,
    "overrides": {},
    "capture_channels": 2,
    "dac_outputs": 4,
    "play_cap_minutes": 180.0,
    "session_minutes": null,
exit status: 1
```

`outputs` lists the outputs with their jacks, `findings` the reasons, `linter` the full report of the cross-check, and `plan` the plan with all defaults
filled in. Only what a script usually needs:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset dac-channel-out-of-range --json | python3 -c '
import json, sys
report = json.load(sys.stdin)
print(report["status"], report["exit_status"])
for item in report["findings"]:
    print(item["severity"], item["code"], "channel", item["dac_channel"], "jack", item["jack"])
'
```

```text
FAIL 1
fail DAC_RANGE channel 4 jack 5
```

To stop at a `WARN` as well, test `status` and not `ok`, which is `true` for a `WARN`.

### Invalid input

Input that cannot be used gets no verdict. Standard output is thrown away here, so the line that is left is the one on standard error:

```sh
python3 examples/dac-routing/verify_dac_routing.py --limiter-dbfs loud > /dev/null; echo "exit status: $?"
```

```text
error: argument --limiter-dbfs: must be a finite number from -150 to 150, not 'loud'
exit status: 2
```

An option that has nothing to change is an error too, so that it does not look as if it had worked:

```sh
python3 examples/dac-routing/verify_dac_routing.py --preset stereo-2-0-on-2-out --tweeter-hpf-hz 2000; echo "exit status: $?"
```

```text
error: --tweeter-hpf-hz: the plan does not have a tweeter
exit status: 2
```

And a file that is not there:

```sh
python3 examples/dac-routing/verify_dac_routing.py --plan-file /tmp/does-not-exist.json; echo "exit status: $?"
```

```text
error: --plan-file: No such file or directory
exit status: 2
```

## Verifier Limits

**The verifier checks the plan that you describe, not the hardware.** A `PASS` or a `WARN` is not permission to play loud.

What it cannot see:

- **The channel order of your interface.** It assumes that jack = channel + 1. It does not open ALSA or USB, and knows nothing about S/PDIF or headphones in
  between, the maker's own mixer, or what is printed at the jacks. `jack_label` is only text.
- **Your cables.** Two cables swapped at the interface, at the amplifier or at the speaker are a `PASS`.
- **The analog side:** polarity of the wires, ground loops, bridged amplifiers, a capacitor that is missing.
- **Whether CamillaDSP runs this plan**, runs at all, or was changed after the check. Nor does it see other programs that open the DAC.
- **Your drivers.** It does not know the resonance or power rating of a tweeter, the load, or the gain and power of the amplifier. A tweeter with a high-pass
  at 800 Hz is a `PASS`, even if it needs 2500 Hz.
- **Loudness.** It says nothing about dB SPL: [hearing safety](hearing-safety-and-noise-dose-guide.md).

What it does not judge, although it is in the plan or belongs there:

- **The slope of a crossover.** A tweeter with a 1st-order high-pass at 800 Hz passes. That is only 6 dB per octave, which is far too little. Use
  4th order.
- **A wrong role.** It believes you. A tweeter called `zone` gets no tweeter check, and a ported subwoofer without `"ported": true` gets no subsonic check.
- **A channel that exists but is the wrong one**, as in [the example with eight outputs](#channels-from-0-jacks-from-1).
- **A ported speaker or woofer.** `ported` is only for the role `subwoofer`.
- **Whether woofer and tweeter meet.** A gap or an overlap between their crossovers is no finding. Neither is a delay or trim that does not suit the room.
- **Polarity.** The plan has no field for it, so neither has the YAML.

About the cross-check:

- **It is a second calculation and not a second opinion on your data.** Both judge the same plan, so a wrong role or channel fools both.
- **It is calculated at 48000 Hz.** The verifier has no option for another rate. If yours differs, lint the finished file.
- **It takes one port tuning.** With several ported subwoofers it gets the lowest, and the verifier judges each by its own.
- **It gets 0.02 dB of room** if the loudest sum of a plan needs it, which is what two legs at exactly -6 dB add up to.
- **The YAML was never loaded into CamillaDSP by these tools.** Check the finished file with the CamillaDSP version that you run.

And the presets are **illustrative**. Do not copy a crossover, delay or limiter because the preset says `PASS`.

## Run the tests

```sh
python3 -m unittest discover -s examples/dac-routing -p 'test_*.py'
```

The 217 tests cover every preset, the limits of each check, the options, the YAML and the errors. They play nothing and need no DAC.

## See also

- [Active bi-amp and tweeter protection](active-biamp-guide.md): crossover, capacitor, limiters and first power-on
- [CamillaDSP safety linting](camilladsp-safety-linting-guide.md): check the finished configuration file
- [DAC and microphone compatibility](dac-and-mic-compatibility.md): which interfaces work, and the device policy
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md): cables, grounding and the checklist
- [Hardware blueprints](hardware-setups.md): complete systems with parts
- [Subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): port tuning and the high-pass below it
- [Add a second subwoofer](multi-sub-walkthrough.md): delays and trims for two subwoofers
- [Phase and crossover alignment](phase-and-crossover-alignment-guide.md): delays between drivers
- [Zone sync](zone-sync-and-garage-climate-guide.md): delays between places
- [Gain staging and the limiter](gain-staging-and-limiter-guide.md): DAC, amplifier and limiter levels
- [Safety invariants](safety-invariants.md): every hard limit and where it is enforced
