# Low-volume loudness compensation guide

At full volume the garage system sounds right. Late in the evening you turn it down, and the music does not only get quieter: the bass line is gone and the
rest sounds thin. Nothing is broken. Your hearing loses bass faster than midrange when the level falls. This guide shows how to work out how much is missing
and how to get the balance back **without a single boost**. A small script does the sums.

> **The one rule: cut the midrange, never boost the bass.** Every shelf and peak in the plan has a gain of 0 dB or less. You bring the level back with the
> volume control, slowly.

> **Bass is what gets through walls and doors.** Loudness compensation keeps bass. If people sleep next door, read
> [Late-night wrenching](#late-night-wrenching) before you use it.

> **Status:** the presets of the script are **illustrative values** and not measurements. All results are **estimates, calculated** from stated values.
> Nothing on this page was measured or played.

| You want to | Go to |
|---|---|
| Find the case that looks like yours | [Quiet hours in a real garage](#quiet-hours-in-a-real-garage) |
| Get a first answer | [Quick start](#quick-start) |
| Understand the curves | [Why quiet music sounds thin: ISO 226](#why-quiet-music-sounds-thin-iso-226) |
| Know why there is no bass boost | [Why cut-only](#why-cut-only) |
| Know what the cut costs | [The price: noise](#the-price-noise) |
| See worked examples | [Four quiet garages](#four-quiet-garages) |
| Repair a `WARN` or a `FAIL` | [When it says WARN](#when-it-says-warn), [When it says FAIL](#when-it-says-fail) |
| Get filters for CamillaDSP | [The CamillaDSP snippet](#the-camilladsp-snippet) |
| Look up an option or an exit status | [CLI reference](#cli-reference) |
| Know what a `PASS` does not tell you | [Advisor & Planner Limits](#advisor--planner-limits) |

| File | What it is |
|---|---|
| [`plan_loudness_contour.py`](../../examples/loudness-contour/plan_loudness_contour.py) | The planner. Standard library only, read-only, no network. It plays nothing and applies nothing |
| [`test_loudness_contour.py`](../../examples/loudness-contour/test_loudness_contour.py) | Its tests |

The contours, filters, figures and verdicts come from
[`garage_audio/loudness_contour_advisor.py`](../../garage_audio/loudness_contour_advisor.py). All formulas and fields are in the
[loudness contour advisor reference](../loudness-contour-advisor.md). The advisor has presets of its own, with other names and values than those of the planner.

## The short version

1. **Find two levels with the same meter at the same place:** how loud you listen now, and how loud it was when the balance was right.
2. **State the real f3 of the speaker.** Bass that it cannot play must not cost you midrange.
3. **For a ported box, state the subsonic high-pass** that is really in place.
4. **Aim for a cut of at most 12 dB.** Above that the planner warns, above 20 dB it fails.
5. **Watch the residual SNR.** Every dB of cut is a dB less between the music and the noise of the electronics.
6. **One set of filters fits one level.** For another level, plan again.
7. **Volume down before you load or remove the filters.** Without them, everything but the bass is louder at once.

## Quiet hours in a real garage

| You have | Typical trouble | Look at | Start from |
|---|---|---|---|
| Late-night wrenching, the house asleep | The kick drum is gone at 60 dB, and more bass would wake somebody | What goes through the wall, then the cut | `late-night-wrenching` |
| Morning coffee while you prep the shop | Quiet music in a quiet room, for less than an hour | Your own two levels and f3 | [your own values](#quiet-morning-coffee) |
| Nearfield monitoring at the workbench | Small speakers at arm's length sound thin | f3 | `nearfield-workbench-bookshelf` |
| A 2.1 system with a ported sub | You turn the sub up, and the cone flaps | The subsonic high-pass | `garage-2-1-ported-sub`, `ported-sub-without-hpf` |
| Whisper level at midnight | Hiss as soon as the volume goes up | Cut depth and residual SNR | `midnight-whisper-deep-cut`, `noisy-dac-whisper` |
| A fan heater in winter | Quiet passages disappear | The noise. No equalizer brings them back | `heater-fan-masking` |
| A project that takes all day | Music from morning to evening | The 4-hour play cap | `all-day-project-session` |

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. The outputs on this page are as printed. A line
`... (rest omitted)` marks the only places where lines were left out.

Without any option the planner judges the preset `late-night-wrenching`: 60 dB instead of 78 dB, from sealed speakers down to 55 Hz.

```sh
python3 examples/loudness-contour/plan_loudness_contour.py; echo "exit status: $?"
```

```text
Low-volume loudness contour plan

Status: PASS
Preset: late-night-wrenching
  Quiet music at 60 dB for late-night work, from sealed speakers down to 55 Hz.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Figures:
  Listening level     60 dB SPL
  Reference level     78 dB SPL
  Speaker             f3 55 Hz, enclosure sealed
  Midrange cut        7.17 dB, set by 55 Hz
  Volume makeup       7.17 dB more on the volume control
  Residual SNR        92.83 dB left of 100 dB
  Headroom            15.83 dB, peaks at -16.84 dBFS below a limiter at -1 dBFS
  Subsonic high-pass  none given, none in the filters
  Ambient margin      22.00 dB, listening level less 38 dBA of noise
  Play cap            120 min of 240 min, within the cap
  Largest fit error   0.74 dB between filters and target

Bands in dB (Needed is relative to 1000 Hz; Filters includes the high-pass):
       Hz    Needed    Target   Filters  Usable band
     31.5      8.48     -2.88     -2.75  no, below f3
       63      6.81     -0.35     -0.69  yes
      125      4.92     -2.25     -2.32  yes
      250      2.90     -4.27     -4.19  yes
     1000      0.00     -7.16     -7.63  yes
     4000     -0.67     -7.84     -7.80  yes
     8000      0.23     -6.93     -6.89  yes
    12500      2.89     -4.27     -4.94  yes

Findings:
  [PASS] COMPENSATION_READY: At 60 dB instead of 78 dB, 55 Hz needs 7.2 dB more than 1000 Hz. It
    stays at 0 dB, and the midrange is cut.
  [PASS] CUT_DEPTH_OK: The midrange is cut by 7.2 dB, at most 12 dB.
  [PASS] SNR_OK: 92.8 dB of SNR are left, of 100 dB, after the midrange cut.
  [PASS] HEADROOM_OK: With the volume turned up by 7.2 dB for the cut, peaks reach -16.8 dBFS, and
    the limiter is at -1 dBFS. 15.8 dB are left.
  [PASS] AMBIENT_OK: The listening level is 22.0 dB above the ambient noise of 38 dBA.
  [PASS] PLAY_CAP_OK: The session lasts 120 min, within the 4-hour play cap of 240 min.

Recommendations:
  - none

Not judged:
  - none

CamillaDSP YAML (cut-only, not applied, 5 shelf or peak filters):
  # Cut-only low-volume compensation. Merge it into your configuration, before any crossover.
  filters:
    loudness_taper:
      type: Biquad
      parameters:
        type: Lowshelf
        freq: 27.5
        q: 0.7
        gain: -7.2
    loudness_shelf_1:
      type: Biquad
      parameters:
        type: Highshelf
        freq: 113.6
        q: 0.7
        gain: -3.5
    loudness_shelf_2:
      type: Biquad
      parameters:
        type: Highshelf
        freq: 418.9
        q: 0.7
        gain: -0.4
    loudness_mid:
      type: Biquad
      parameters:
        type: Peaking
        freq: 1000.0
        q: 0.5
        gain: -3.5
    loudness_presence:
      type: Biquad
      parameters:
        type: Peaking
        freq: 5500.0
        q: 0.7
        gain: -3.9
    loudness_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]
      names:
        - loudness_taper
        - loudness_shelf_1
        - loudness_shelf_2
        - loudness_mid
        - loudness_presence
        - loudness_limiter

Equalizer warnings:
  - The filters only cut. Turn the volume up to get the midrange back to the listening level, and
    turn it down before you take the filters out: without them everything but the bass is louder at
    once.
  - They fit one listening level. For another one, calculate them again.
  - Never raise a gain above 0 dB. The headroom of the bass is what this design protects.
  - Put them before a crossover, on all channels alike, with the limiter last.

Assumptions:
  - ISO 226 holds for pure tones, a frontal free field and otologically normal listeners from 18 to
    25 years. Music in a garage is none of that, so take the curve as a starting point and trust
    your ears.
  - The levels are taken as phon, so as the dB SPL of a 1000 Hz tone that is as loud.
  - The sound is balanced as wanted at the reference level.
  - Peaks reach -6 dBFS at the reference level.
  - The filter responses are calculated for a sample rate of 48000 Hz.

Safety note:
  - Read-only: nothing was changed. This is an estimate from stated values and not a measurement.
    Turn the volume down before you load or remove the filters, and raise it slowly.

STATUS: PASS
exit status: 0
```

How to read it:

- **Midrange cut** is how far 1000 Hz comes down, so that the neediest bass can stay at 0 dB. Here 55 Hz, the f3 of the speaker, sets it.
- **Volume makeup** is the same number. It is how far you turn the volume up again.
- **Needed** is what each band lacks at 60 dB, relative to 1000 Hz. **Target** is that curve moved down until nothing is above 0 dB. **Filters** is what the
  filters really do. No number in the last two columns is positive.
- **Largest fit error** is the distance between filters and target in the usable band, without the high-pass.
- The snippet at the end is **printed, not applied**.

The figures are rounded toward the cautious side, so a cut can read 7.17 dB at the top and 7.16 dB in the table.

## Why quiet music sounds thin: ISO 226

Play a 1000 Hz tone and a 63 Hz tone at the same sound pressure, and the low one sounds quieter. How much quieter depends on the level. ISO 226:2003 describes
this with **equal-loudness contours**: all points on the contour of 60 phon sound as loud as a 1000 Hz tone at 60 dB SPL.

The contours are not parallel. In the bass they lie closer together, so **if everything drops by the same number of dB, the bass drops further for your ear**.
These are the contours of the advisor for the two levels of the quick start:

| Frequency | As loud as 1000 Hz at 78 dB | As loud as 1000 Hz at 60 dB | Missing at 60 dB |
|---|---|---|---|
| 31.5 Hz | 108.6 dB | 99.1 dB | 8.5 dB |
| 63 Hz | 97.1 dB | 85.9 dB | 6.8 dB |
| 125 Hz | 88.6 dB | 75.6 dB | 4.9 dB |
| 250 Hz | 82.6 dB | 67.5 dB | 2.9 dB |
| 1000 Hz | 78.0 dB | 60.0 dB | 0.0 dB |
| 4000 Hz | 76.2 dB | 57.6 dB | -0.7 dB |

Take 63 Hz. To keep the balance it may only fall from 97.1 to 85.9 dB, which is about 11 dB. The volume control takes 18 dB from everything. The difference of
about 7 dB is what you miss. The table is rounded, so the last digit can be off by one.

It is only this **difference between two levels** that counts, never a whole contour. An equalizer shaped like the 60 phon contour itself would be far too much:
the music was already balanced for ears, at the reference level.

- **The reference level** is where the sound was balanced as you like it. The nearer you listen to it, the less there is to do.
- **At the reference level nothing is compensated**: `reference-level-flat` is a `PASS` with a cut of 0.00 dB and no shelf or peak at all.
- **Above it** the curve would be inverted. The planner warns and compensates nothing.

## Why cut-only

There are two ways to the same balance. A classic loudness button boosts bass and treble. Garage Audio leaves the neediest bass at 0 dB and **attenuates the
midrange**, and you turn the volume up by the same amount. Every biquad has `gain_db <= 0.0`: the advisor checks this with `assert_cut_only()`, and the planner
calls that check once more before it prints anything.

| | Bass and treble boost | Midrange cut |
|---|---|---|
| Gain of the filters | Above 0 dB, most at the lowest notes | 0 dB at most, at every frequency |
| Digital headroom | A bass note near 0 dBFS plus the boost clips | The filters take no headroom: a steady tone never leaves them louder than it came in |
| Someone turns the volume up | The boost comes on top | At the same volume setting, no more bass than without the filters |
| Cone and port | The boost can demand more excursion and air than the flat system ever did | The filters add no demand at a given volume setting |
| What it costs | Headroom, amplifier power, excursion | Volume range and SNR |

**What it does not do.** The volume makeup lifts the bass too. At the same loudness, the woofer moves as far as it would with a correct boost; no filter gets
around that. So "speaker-safe" means that the filters themselves never ask for more than the flat system at the same volume setting. It is **no protection against
excursion**: someone can still turn the volume to full. A subsonic high-pass, a limiter and a sane amplifier gain are for that, see
[driver excursion and port chuffing](driver-excursion-and-port-chuffing-guide.md).

At the planned level there is room to spare. The advisor works it out like this:

```text
peak level = -6 dBFS + listening - reference + midrange cut
headroom   = limiter ceiling - peak level
```

In the quick start that is -6 + 60 - 78 + 7.16 = -16.84 dBFS, and 15.83 dB below a limiter at -1 dBFS. At the reference level it would be 5 dB. The cut is always smaller
than the drop in level, so the makeup does not eat up what listening quietly has gained.

### The price: noise

The filters sit in front of the converter. They make the midrange smaller, but the noise of the converter and of everything after it stays. Then you turn the volume up by
the cut to hear the midrange as before, and **that raises the noise floor by the same number of dB**:

```text
residual SNR = system SNR - midrange cut
```

This is literally so for a volume control after the converter, such as the knob of the amplifier. With a digital volume control in front of it, the noise in the room stays
where it is, and you use up digital range instead. The advisor does not ask which one you have and always takes the cut from the SNR. It also does not count what a digital
volume control costs at a low setting; see [the digital volume trap](noise-floor-and-gain-structure-guide.md#the-digital-volume-trap).

A cut of 7 dB from 100 dB does not matter. A cut of 17 dB from 72 dB does. That is why the plan is judged on both the depth and what is left:

| Check | `PASS` | `WARN` | `FAIL` |
|---|---|---|---|
| Midrange cut | Up to 12 dB | Above 12 dB (`DEEP_CUT`) | Above 20 dB (`EXTREME_CUT`) |
| Residual SNR | 75 dB or more | Below 75 dB (`LOW_SNR`) | Below 60 dB (`SNR_LOST`) |
| Headroom below the limiter | 0 dB or more | Below 0 dB (`LIMITER_ACTIVE`) | |
| Listening level above ambient noise | 10 dB or more | Below 10 dB (`MASKED_BY_AMBIENT`) | |
| Session | Up to 240 min | Above 240 min (`OVER_PLAY_CAP`) | |
| Listening above the reference level | | Always (`ABOVE_REFERENCE`) | |
| High-pass of a ported box | 0.75 to 1 times f3 | 0.5 up to 0.75 times f3, none at all, or above f3 | Below 0.5 times f3 |

The worst finding is the status. A ported box without a high-pass passes if nothing is compensated. For a sealed box, a high-pass is only judged if it is above f3, which warns.

## Four quiet garages

### Late-night wrenching

The output is in the [quick start](#quick-start): a cut of 7.17 dB, 92.83 dB of SNR left, `PASS`.

**The `PASS` does not mean that the house sleeps on.** The planner knows nothing about walls. With the filters and the full makeup, the lowest bass is about 7 dB louder than
without them at the same midrange level, and low bass is what a wall or a garage door stops least. So:

- **Somebody sleeps next door:** leave the compensation out. That is also the advice of the
  [neighbor noise guide](neighbor-noise-and-open-door.md#no-loudness-compensation-late-at-night).
- **You use the filters anyway:** do not turn the volume up afterwards. The bass then stays at most where it was, and the midrange gets quieter.
- **You need to be sure:** go and listen in the bedroom or at the property line, with the door as it will be.
- **Detached garage, nobody near:** this is what the preset is for.

Keep it quiet enough to hear a tool, a fan or a person.

### Quiet morning coffee

There is no preset for the first coffee while you lay out the tools, so state your own values. Only the two levels are required. A missing f3, enclosure,
noise or session is listed under `Not judged`; a missing SNR or limiter gets the default:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --listening-spl-db 62 --reference-spl-db 80 --f3-hz 48 --enclosure-type sealed --ambient-noise-dba 40 --session-minutes 45; echo "exit status: $?"
```

```text
Low-volume loudness contour plan

Status: PASS
Preset: none, only the values given by options

Figures:
  Listening level     62 dB SPL
  Reference level     80 dB SPL
  Speaker             f3 48 Hz, enclosure sealed
  Midrange cut        7.53 dB, set by 48 Hz
  Volume makeup       7.53 dB more on the volume control
  Residual SNR        88.47 dB left of 96 dB
  Headroom            15.47 dB, peaks at -16.47 dBFS below a limiter at -1 dBFS
  Subsonic high-pass  none given, none in the filters
  Ambient margin      22.00 dB, listening level less 40 dBA of noise
  Play cap            45 min of 240 min, within the cap
  Largest fit error   0.75 dB between filters and target

Bands in dB (Needed is relative to 1000 Hz; Filters includes the high-pass):
       Hz    Needed    Target   Filters  Usable band
     31.5      8.50     -2.29     -2.06  no, below f3
       63      6.84     -0.69     -0.74  yes
      125      4.94     -2.59     -2.78  yes
      250      2.91     -4.61     -4.49  yes
     1000      0.00     -7.53     -8.13  yes
     4000     -0.66     -8.19     -8.22  yes
     8000      0.24     -7.29     -7.30  yes
    12500      2.91     -4.62     -5.34  yes

Findings:
  [PASS] COMPENSATION_READY: At 62 dB instead of 80 dB, 48 Hz needs 7.5 dB more than 1000 Hz. It
    stays at 0 dB, and the midrange is cut.
  [PASS] CUT_DEPTH_OK: The midrange is cut by 7.5 dB, at most 12 dB.
  [PASS] SNR_OK: 88.4 dB of SNR are left, of 96 dB, after the midrange cut.
  [PASS] HEADROOM_OK: With the volume turned up by 7.5 dB for the cut, peaks reach -16.5 dBFS, and
    the limiter is at -1 dBFS. 15.4 dB are left.
  [PASS] AMBIENT_OK: The listening level is 22.0 dB above the ambient noise of 40 dBA.
  [PASS] PLAY_CAP_OK: The session lasts 45 min, within the 4-hour play cap of 240 min.

Recommendations:
  - none

Not judged:
  - none
... (rest omitted)
exit status: 0
```

No SNR was given, so the 96 dB default of the advisor was used. It is not a measurement of your converter. When the compressor starts, the plan is void: switch the
music to a normal level or accept that it is covered.

### Nearfield at the workbench

Small speakers at arm's length need little level in the room, and they do not reach very low. That makes this the cheapest case:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --preset nearfield-workbench-bookshelf; echo "exit status: $?"
```

```text
Low-volume loudness contour plan

Status: PASS
Preset: nearfield-workbench-bookshelf
  Small sealed bookshelf speakers at arm's length on the workbench.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Figures:
  Listening level     68 dB SPL
  Reference level     80 dB SPL
  Speaker             f3 65 Hz, enclosure sealed
  Midrange cut        4.53 dB, set by 65 Hz
  Volume makeup       4.53 dB more on the volume control
  Residual SNR        93.47 dB left of 98 dB
  Headroom            12.47 dB, peaks at -13.48 dBFS below a limiter at -1 dBFS
  Subsonic high-pass  none given, none in the filters
  Ambient margin      23.00 dB, listening level less 45 dBA of noise
  Play cap            150 min of 240 min, within the cap
  Largest fit error   0.49 dB between filters and target

Bands in dB (Needed is relative to 1000 Hz; Filters includes the high-pass):
       Hz    Needed    Target   Filters  Usable band
     31.5      5.68     -2.36     -2.40  no, below f3
       63      4.58     -0.10     -0.49  no, below f3
      125      3.31     -1.21     -1.17  yes
      250      1.96     -2.56     -2.52  yes
     1000      0.00     -4.52     -4.85  yes
     4000     -0.43     -4.96     -4.92  yes
     8000      0.16     -4.36     -4.30  yes
    12500      1.96     -2.56     -2.99  yes

Findings:
  [PASS] COMPENSATION_READY: At 68 dB instead of 80 dB, 65 Hz needs 4.5 dB more than 1000 Hz. It
    stays at 0 dB, and the midrange is cut.
  [PASS] CUT_DEPTH_OK: The midrange is cut by 4.5 dB, at most 12 dB.
  [PASS] SNR_OK: 93.4 dB of SNR are left, of 98 dB, after the midrange cut.
  [PASS] HEADROOM_OK: With the volume turned up by 4.5 dB for the cut, peaks reach -13.5 dBFS, and
    the limiter is at -1 dBFS. 12.4 dB are left.
  [PASS] AMBIENT_OK: The listening level is 23.0 dB above the ambient noise of 45 dBA.
  [PASS] PLAY_CAP_OK: The session lasts 150 min, within the 4-hour play cap of 240 min.

Recommendations:
  - none

Not judged:
  - none
... (rest omitted)
exit status: 0
```

**f3 is what saves the midrange here.** Only bass from f3 upward sets the cut. If you claim 30 Hz for a speaker that ends at 65 Hz, the cut gets deeper for notes that nobody hears.
The bench itself adds or removes bass, which the planner does not know. See [the nearfield workbench](headphone-and-workbench-monitoring.md#nearfield-workbench).

### A 2.1 system with a ported sub

Below its tuning, a ported box no longer holds the cone. Low-volume compensation leaves just those notes standing, so the high-pass is part of the plan:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --preset garage-2-1-ported-sub; echo "exit status: $?"
```

```text
Low-volume loudness contour plan

Status: PASS
Preset: garage-2-1-ported-sub
  A garage 2.1 system with a ported subwoofer that a subsonic high-pass protects.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Figures:
  Listening level     65 dB SPL
  Reference level     80 dB SPL
  Speaker             f3 34 Hz, enclosure ported
  Midrange cut        6.96 dB, set by 34 Hz
  Volume makeup       6.96 dB more on the volume control
  Residual SNR        97.04 dB left of 104 dB
  Headroom            12.04 dB, peaks at -14.05 dBFS below a limiter at -2 dBFS
  Subsonic high-pass  27 Hz given, and in the filters
  Ambient margin      23.00 dB, listening level less 42 dBA of noise
  Play cap            120 min of 240 min, within the cap
  Largest fit error   0.60 dB between filters and target

Bands in dB (Needed is relative to 1000 Hz; Filters includes the high-pass):
       Hz    Needed    Target   Filters  Usable band
     31.5      7.09     -0.38     -1.22  no, below f3
       63      5.71     -1.24     -1.05  yes
      125      4.13     -2.82     -3.10  yes
      250      2.44     -4.51     -4.19  yes
     1000      0.00     -6.95     -7.39  yes
     4000     -0.55     -7.50     -7.43  yes
     8000      0.20     -6.75     -6.66  yes
    12500      2.44     -4.51     -5.05  yes

Findings:
  [PASS] COMPENSATION_READY: At 65 dB instead of 80 dB, 34 Hz needs 7.0 dB more than 1000 Hz. It
    stays at 0 dB, and the midrange is cut.
  [PASS] CUT_DEPTH_OK: The midrange is cut by 7.0 dB, at most 12 dB.
  [PASS] SNR_OK: 97.0 dB of SNR are left, of 104 dB, after the midrange cut.
  [PASS] HEADROOM_OK: With the volume turned up by 7.0 dB for the cut, peaks reach -14.0 dBFS, and
    the limiter is at -2 dBFS. 12.0 dB are left.
  [PASS] AMBIENT_OK: The listening level is 23.0 dB above the ambient noise of 42 dBA.
  [PASS] PLAY_CAP_OK: The session lasts 120 min, within the 4-hour play cap of 240 min.
  [PASS] SUBSONIC_OK: The subsonic high-pass at 27 Hz is at 0.79 of f3.

Recommendations:
  - none

Not judged:
  - none

CamillaDSP YAML (cut-only, not applied, 4 shelf or peak filters):
  # Cut-only low-volume compensation. Merge it into your configuration, before any crossover.
  filters:
    loudness_subsonic:
      type: BiquadCombo
      parameters:
        type: ButterworthHighpass
        freq: 27.0
        order: 4
    loudness_shelf_1:
      type: Biquad
      parameters:
        type: Highshelf
        freq: 79.2
        q: 0.7
        gain: -3.4
    loudness_shelf_2:
      type: Biquad
      parameters:
        type: Highshelf
        freq: 362.6
        q: 0.7
        gain: -0.8
    loudness_mid:
      type: Biquad
      parameters:
        type: Peaking
        freq: 1000.0
        q: 0.5
        gain: -3.0
    loudness_presence:
      type: Biquad
      parameters:
        type: Peaking
        freq: 5500.0
        q: 0.7
        gain: -3.2
    loudness_limiter:
      type: Limiter
      parameters:
        clip_limit: -2.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]
      names:
        - loudness_subsonic
        - loudness_shelf_1
        - loudness_shelf_2
        - loudness_mid
        - loudness_presence
        - loudness_limiter

Equalizer warnings:
  - The filters only cut. Turn the volume up to get the midrange back to the listening level, and
    turn it down before you take the filters out: without them everything but the bass is louder at
    once.
  - They fit one listening level. For another one, calculate them again.
  - Never raise a gain above 0 dB. The headroom of the bass is what this design protects.
  - Put them before a crossover, on all channels alike, with the limiter last.

Assumptions:
  - ISO 226 holds for pure tones, a frontal free field and otologically normal listeners from 18 to
    25 years. Music in a garage is none of that, so take the curve as a starting point and trust
    your ears.
  - The levels are taken as phon, so as the dB SPL of a 1000 Hz tone that is as loud.
  - The sound is balanced as wanted at the reference level.
  - Peaks reach -6 dBFS at the reference level.
  - The filter responses are calculated for a sample rate of 48000 Hz.

Safety note:
  - Read-only: nothing was changed. This is an estimate from stated values and not a measurement.
    Turn the volume down before you load or remove the filters, and raise it slowly.

STATUS: PASS
exit status: 0
```

- For a ported box, `--f3-hz` stands for the **tuning**. The stated 27 Hz is 0.79 of 34 Hz, which is inside 0.75 to 1.
- The high-pass takes over the job of the low shelf `loudness_taper`, so there are only four shelves and peaks.
- **Put the filters before the crossover**, on left and right alike. Then sub and satellites keep their balance and their phase to each other.
- **The limiter belongs last.** If a crossover follows, take `loudness_limiter` out of this step and keep one limiter at the end of every output.

Without a stated high-pass the same kind of system is a `WARN`. The filters then have the recommended one at 0.8 of f3, but the warning stays until you state
it, because only you know if it is really in place:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --preset ported-sub-without-hpf; echo "exit status: $?"
```

```text
Low-volume loudness contour plan

Status: WARN
Preset: ported-sub-without-hpf
  A ported subwoofer without a subsonic high-pass at low volume.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Figures:
  Listening level     62 dB SPL
  Reference level     80 dB SPL
  Speaker             f3 36 Hz, enclosure ported
  Midrange cut        8.21 dB, set by 36 Hz
  Volume makeup       8.21 dB more on the volume control
  Residual SNR        91.79 dB left of 100 dB
  Headroom            14.79 dB, peaks at -15.80 dBFS below a limiter at -1 dBFS
  Subsonic high-pass  none given, 28.8 Hz recommended by the advisor and in the filters
  Ambient margin      22.00 dB, listening level less 40 dBA of noise
  Play cap            90 min of 240 min, within the cap
  Largest fit error   0.73 dB between filters and target

Bands in dB (Needed is relative to 1000 Hz; Filters includes the high-pass):
       Hz    Needed    Target   Filters  Usable band
     31.5      8.50     -0.79     -1.84  no, below f3
       63      6.84     -1.37     -1.14  yes
      125      4.94     -3.26     -3.65  yes
      250      2.91     -5.29     -5.02  yes
     1000      0.00     -8.20     -8.82  yes
     4000     -0.66     -8.86     -8.84  yes
     8000      0.24     -7.97     -7.93  yes
    12500      2.91     -5.29     -6.01  yes

Findings:
  [PASS] COMPENSATION_READY: At 62 dB instead of 80 dB, 36 Hz needs 8.2 dB more than 1000 Hz. It
    stays at 0 dB, and the midrange is cut.
  [PASS] CUT_DEPTH_OK: The midrange is cut by 8.2 dB, at most 12 dB.
  [PASS] SNR_OK: 91.7 dB of SNR are left, of 100 dB, after the midrange cut.
  [PASS] HEADROOM_OK: With the volume turned up by 8.2 dB for the cut, peaks reach -15.8 dBFS, and
    the limiter is at -1 dBFS. 14.7 dB are left.
  [PASS] AMBIENT_OK: The listening level is 22.0 dB above the ambient noise of 40 dBA.
  [PASS] PLAY_CAP_OK: The session lasts 90 min, within the 4-hour play cap of 240 min.
  [WARN] SUBSONIC_MISSING: No subsonic high-pass is given for the ported box. With the bass left
    standing and the volume up, the cone moves freely below the tuning.

Recommendations:
  - Keep the high-pass at 28.8 Hz that is in the filters.

Not judged:
  - none
... (rest omitted)
exit status: 0
```

With `--subsonic-hpf-hz 28.8` this preset is a `PASS`. A stated high-pass that is far too low is a `FAIL`: `--preset garage-2-1-ported-sub --subsonic-hpf-hz 15` is at 0.44 of
f3. See [subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md).

## When it says WARN

Whisper level on a full-range system: 32 dB below the reference, down to 30 Hz.

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --preset midnight-whisper-deep-cut; echo "exit status: $?"
```

```text
Low-volume loudness contour plan

Status: WARN
Preset: midnight-whisper-deep-cut
  Whisper level at midnight on a full-range system down to 30 Hz, which takes a deep cut.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Figures:
  Listening level     50 dB SPL
  Reference level     82 dB SPL
  Speaker             f3 30 Hz, enclosure sealed
  Midrange cut        15.20 dB, set by 30 Hz
  Volume makeup       15.20 dB more on the volume control
  Residual SNR        94.80 dB left of 110 dB
  Headroom            21.80 dB, peaks at -22.81 dBFS below a limiter at -1 dBFS
  Subsonic high-pass  none given, none in the filters
  Ambient margin      18.00 dB, listening level less 32 dBA of noise
  Play cap            60 min of 240 min, within the cap
  Largest fit error   1.27 dB between filters and target

Bands in dB (Needed is relative to 1000 Hz; Filters includes the high-pass):
       Hz    Needed    Target   Filters  Usable band
     31.5     15.00     -0.19     -1.15  yes
       63     12.01     -3.18     -3.05  yes
      125      8.64     -6.56     -7.19  yes
      250      5.07    -10.13     -9.40  yes
     1000      0.00    -15.19    -16.20  yes
     4000     -1.24    -16.43    -16.25  yes
     8000      0.38    -14.81    -14.66  yes
    12500      5.06    -10.13    -11.40  yes

Findings:
  [PASS] COMPENSATION_READY: At 50 dB instead of 82 dB, 30 Hz needs 15.2 dB more than 1000 Hz. It
    stays at 0 dB, and the midrange is cut.
  [WARN] DEEP_CUT: The midrange is cut by 15.2 dB, more than 12 dB. That takes much volume and
    brings the noise of the electronics up.
  [PASS] SNR_OK: 94.8 dB of SNR are left, of 110 dB, after the midrange cut.
  [PASS] HEADROOM_OK: With the volume turned up by 15.2 dB for the cut, peaks reach -22.8 dBFS, and
    the limiter is at -1 dBFS. 21.8 dB are left.
  [PASS] AMBIENT_OK: The listening level is 18.0 dB above the ambient noise of 32 dBA.
  [PASS] PLAY_CAP_OK: The session lasts 60 min, within the 4-hour play cap of 240 min.

Recommendations:
  - Listen a little louder, or give up the lowest bass with a higher f3_hz.

Not judged:
  - treble: above 80 phon ISO 226 holds only up to 4000 Hz. What is above is extrapolated with the
    same formula.

CamillaDSP YAML (cut-only, not applied, 5 shelf or peak filters):
  # Cut-only low-volume compensation. Merge it into your configuration, before any crossover.
  filters:
    loudness_taper:
      type: Biquad
      parameters:
        type: Lowshelf
        freq: 15.0
        q: 0.7
        gain: -12.0
    loudness_shelf_1:
      type: Biquad
      parameters:
        type: Highshelf
        freq: 72.1
        q: 0.7
        gain: -7.6
    loudness_shelf_2:
      type: Biquad
      parameters:
        type: Highshelf
        freq: 349.2
        q: 0.7
        gain: -2.0
    loudness_mid:
      type: Biquad
      parameters:
        type: Peaking
        freq: 1000.0
        q: 0.5
        gain: -6.2
    loudness_presence:
      type: Biquad
      parameters:
        type: Peaking
        freq: 5500.0
        q: 0.7
        gain: -6.6
    loudness_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]
      names:
        - loudness_taper
        - loudness_shelf_1
        - loudness_shelf_2
        - loudness_mid
        - loudness_presence
        - loudness_limiter

Equalizer warnings:
  - The filters only cut. Turn the volume up to get the midrange back to the listening level, and
    turn it down before you take the filters out: without them everything but the bass is louder at
    once.
  - They fit one listening level. For another one, calculate them again.
  - Never raise a gain above 0 dB. The headroom of the bass is what this design protects.
  - Put them before a crossover, on all channels alike, with the limiter last.

Assumptions:
  - ISO 226 holds for pure tones, a frontal free field and otologically normal listeners from 18 to
    25 years. Music in a garage is none of that, so take the curve as a starting point and trust
    your ears.
  - The levels are taken as phon, so as the dB SPL of a 1000 Hz tone that is as loud.
  - The sound is balanced as wanted at the reference level.
  - Peaks reach -6 dBFS at the reference level.
  - The filter responses are calculated for a sample rate of 48000 Hz.

Safety note:
  - Read-only: nothing was changed. This is an estimate from stated values and not a measurement.
    Turn the volume down before you load or remove the filters, and raise it slowly.

STATUS: WARN
exit status: 0
```

A `WARN` has exit status 0. The plan is usable, but read the finding. Here the SNR is fine only because the preset has a clean 110 dB chain. With the default of
96 dB, 80.8 dB would be left.

**`Not judged` is not a `PASS`.** At a reference level of 82 dB the treble is outside of the standard, and the planner says so.

### Repair it with overrides

With `--preset`, an option replaces that one value and the others stay. A little louder, and without the lowest bass:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --preset midnight-whisper-deep-cut --listening-spl-db 58 --f3-hz 45; echo "exit status: $?"
```

```text
Low-volume loudness contour plan

Status: PASS
Preset: midnight-whisper-deep-cut
  Whisper level at midnight on a full-range system down to 30 Hz, which takes a deep cut.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.
Overrides:
  --listening-spl-db 58
  --f3-hz 45

Figures:
  Listening level     58 dB SPL
  Reference level     82 dB SPL
  Speaker             f3 45 Hz, enclosure sealed
  Midrange cut        10.23 dB, set by 45 Hz
  Volume makeup       10.23 dB more on the volume control
  Residual SNR        99.77 dB left of 110 dB
  Headroom            18.77 dB, peaks at -19.78 dBFS below a limiter at -1 dBFS
  Subsonic high-pass  none given, none in the filters
  Ambient margin      26.00 dB, listening level less 32 dBA of noise
  Play cap            60 min of 240 min, within the cap
  Largest fit error   1.05 dB between filters and target

Bands in dB (Needed is relative to 1000 Hz; Filters includes the high-pass):
       Hz    Needed    Target   Filters  Usable band
     31.5     11.31     -2.63     -2.45  no, below f3
       63      9.09     -1.13     -1.09  yes
      125      6.56     -3.66     -3.93  yes
      250      3.87     -6.36     -6.09  yes
     1000      0.00    -10.22    -10.91  yes
     4000     -0.89    -11.12    -10.95  yes
     8000      0.31     -9.92     -9.72  yes
    12500      3.86     -6.36     -7.17  yes

Findings:
  [PASS] COMPENSATION_READY: At 58 dB instead of 82 dB, 45 Hz needs 10.2 dB more than 1000 Hz. It
    stays at 0 dB, and the midrange is cut.
  [PASS] CUT_DEPTH_OK: The midrange is cut by 10.2 dB, at most 12 dB.
  [PASS] SNR_OK: 99.7 dB of SNR are left, of 110 dB, after the midrange cut.
  [PASS] HEADROOM_OK: With the volume turned up by 10.2 dB for the cut, peaks reach -19.8 dBFS, and
    the limiter is at -1 dBFS. 18.7 dB are left.
  [PASS] AMBIENT_OK: The listening level is 26.0 dB above the ambient noise of 32 dBA.
  [PASS] PLAY_CAP_OK: The session lasts 60 min, within the 4-hour play cap of 240 min.

Recommendations:
  - none

Not judged:
  - treble: above 80 phon ISO 226 holds only up to 4000 Hz. What is above is extrapolated with the
    same formula.
... (rest omitted)
exit status: 0
```

The cut falls from 15.20 to 10.23 dB. A higher f3 than the speaker really has is a choice: you give up compensation for the lowest notes and get SNR back.

## When it says FAIL

Whisper level through a noisy converter:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --preset noisy-dac-whisper; echo "exit status: $?"
```

```text
Low-volume loudness contour plan

Status: FAIL
Preset: noisy-dac-whisper
  Whisper level through a noisy converter with only 72 dB of SNR.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Figures:
  Listening level     45 dB SPL
  Reference level     85 dB SPL
  Speaker             f3 40 Hz, enclosure sealed
  Midrange cut        17.49 dB, set by 40 Hz
  Volume makeup       17.49 dB more on the volume control
  Residual SNR        54.51 dB left of 72 dB
  Headroom            27.51 dB, peaks at -28.52 dBFS below a limiter at -1 dBFS
  Subsonic high-pass  none given, none in the filters
  Ambient margin      15.00 dB, listening level less 30 dBA of noise
  Play cap            60 min of 240 min, within the cap
  Largest fit error   1.55 dB between filters and target

Bands in dB (Needed is relative to 1000 Hz; Filters includes the high-pass):
       Hz    Needed    Target   Filters  Usable band
     31.5     18.69     -2.07     -2.26  no, below f3
       63     14.94     -2.55     -2.25  yes
      125     10.72     -6.77     -7.37  yes
      250      6.27    -11.21    -10.73  yes
     1000      0.00    -17.48    -18.76  yes
     4000     -1.58    -19.06    -18.92  yes
     8000      0.45    -17.03    -16.88  yes
    12500      6.26    -11.22    -12.76  yes

Findings:
  [PASS] COMPENSATION_READY: At 45 dB instead of 85 dB, 40 Hz needs 17.5 dB more than 1000 Hz. It
    stays at 0 dB, and the midrange is cut.
  [WARN] DEEP_CUT: The midrange is cut by 17.5 dB, more than 12 dB. That takes much volume and
    brings the noise of the electronics up.
  [FAIL] SNR_LOST: 54.5 dB of SNR are left, of 72 dB, after the midrange cut. That is below 60 dB,
    and noise is heard in quiet passages.
  [PASS] HEADROOM_OK: With the volume turned up by 17.5 dB for the cut, peaks reach -28.5 dBFS, and
    the limiter is at -1 dBFS. 27.5 dB are left.
  [PASS] AMBIENT_OK: The listening level is 15.0 dB above the ambient noise of 30 dBA.
  [PASS] PLAY_CAP_OK: The session lasts 60 min, within the 4-hour play cap of 240 min.

Recommendations:
  - Use a cleaner converter and amplifier chain, or less compensation.
  - Listen a little louder, or give up the lowest bass with a higher f3_hz.

Not judged:
  - treble: above 80 phon ISO 226 holds only up to 4000 Hz. What is above is extrapolated with the
    same formula.

CamillaDSP YAML (cut-only, not applied, 5 shelf or peak filters):
  # Cut-only low-volume compensation. Merge it into your configuration, before any crossover.
  filters:
    loudness_taper:
      type: Biquad
      parameters:
        type: Lowshelf
        freq: 20.0
        q: 0.7
        gain: -12.0
    loudness_shelf_1:
      type: Biquad
      parameters:
        type: Highshelf
        freq: 89.4
        q: 0.7
        gain: -8.8
    loudness_shelf_2:
      type: Biquad
      parameters:
        type: Highshelf
        freq: 380.7
        q: 0.7
        gain: -1.6
    loudness_mid:
      type: Biquad
      parameters:
        type: Peaking
        freq: 1000.0
        q: 0.5
        gain: -7.8
    loudness_presence:
      type: Biquad
      parameters:
        type: Peaking
        freq: 5500.0
        q: 0.7
        gain: -8.5
    loudness_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]
      names:
        - loudness_taper
        - loudness_shelf_1
        - loudness_shelf_2
        - loudness_mid
        - loudness_presence
        - loudness_limiter

Equalizer warnings:
  - The filters only cut. Turn the volume up to get the midrange back to the listening level, and
    turn it down before you take the filters out: without them everything but the bass is louder at
    once.
  - They fit one listening level. For another one, calculate them again.
  - Never raise a gain above 0 dB. The headroom of the bass is what this design protects.
  - Put them before a crossover, on all channels alike, with the limiter last.

Assumptions:
  - ISO 226 holds for pure tones, a frontal free field and otologically normal listeners from 18 to
    25 years. Music in a garage is none of that, so take the curve as a starting point and trust
    your ears.
  - The levels are taken as phon, so as the dB SPL of a 1000 Hz tone that is as loud.
  - The sound is balanced as wanted at the reference level.
  - Peaks reach -6 dBFS at the reference level.
  - The filter responses are calculated for a sample rate of 48000 Hz.

Safety note:
  - Read-only: nothing was changed. This is an estimate from stated values and not a measurement.
    Turn the volume down before you load or remove the filters, and raise it slowly.

STATUS: FAIL
exit status: 1
```

**Do not load this one.** 72 dB less 17.49 dB leaves 54.51 dB, below the limit of 60 dB. This converter is below 75 dB even without any cut, so it always gets at least a `WARN`.

| Way out | Result |
|---|---|
| A cleaner chain: `--system-snr-db 100` | 82.51 dB left. Still a `WARN` for the depth of 17.49 dB |
| Less compensation: listen louder, or a higher f3 | The cut must be 12 dB or less for this converter to leave the `FAIL` |
| No compensation | Thin, but quiet. Often the right answer at whisper level |

If you hear hiss already without music, fix that first: see [noise floor, hiss and gain structure](noise-floor-and-gain-structure-guide.md).

The other failing preset, `extreme-attenuation`, has a clean chain with 87.44 dB left. It fails on the depth alone: 24.56 dB is more than 20 dB.

## The CamillaDSP snippet

`--emit-yaml` prints only the snippet, for one preset or one set of values:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --preset garage-2-1-ported-sub --emit-yaml
```

```yaml
# Cut-only low-volume compensation. Merge it into your configuration, before any crossover.
filters:
  loudness_subsonic:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 27.0
      order: 4
  loudness_shelf_1:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 79.2
      q: 0.7
      gain: -3.4
  loudness_shelf_2:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 362.6
      q: 0.7
      gain: -0.8
  loudness_mid:
    type: Biquad
    parameters:
      type: Peaking
      freq: 1000.0
      q: 0.5
      gain: -3.0
  loudness_presence:
    type: Biquad
    parameters:
      type: Peaking
      freq: 5500.0
      q: 0.7
      gain: -3.2
  loudness_limiter:
    type: Limiter
    parameters:
      clip_limit: -2.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names:
      - loudness_subsonic
      - loudness_shelf_1
      - loudness_shelf_2
      - loudness_mid
      - loudness_presence
      - loudness_limiter
```

**A failing plan is printed too**, so check the exit status before you use one:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --preset noisy-dac-whisper --emit-yaml > /dev/null; echo "exit status: $?"
```

```text
exit status: 1
```

Nothing here loads the snippet. It is meant for a CamillaDSP of your own, version 3 or later because of the `channels:` list. The worker of the Docker stack builds its
configuration itself and does not take a file.

1. **Turn the volume down** and keep a copy of the present configuration.
2. **Merge** the filters into your `filters:` and the step into your `pipeline:`. A second key of the same name makes the file invalid.
3. **Place the step** before any crossover, on all channels alike, with one limiter at the very end.
4. **Check the file** with `camilladsp --check`, and with the [DSP linter](camilladsp-safety-linting-guide.md).
5. **Load it, then raise the volume slowly**, by the volume makeup at most.
6. **Before you take it out again, turn the volume down** by at least the same amount.

Do not stack it on another loudness function, such as a button on the amplifier. And never raise a gain above 0 dB.

## The ten presets

**All values are illustrative.** Each preset shows one thing, and none describes a measured garage.

| Preset | What it shows | Status | Exit status |
|---|---|---|---|
| `late-night-wrenching` (default) | Quiet music at 60 dB, sealed speakers down to 55 Hz | `PASS` | 0 |
| `nearfield-workbench-bookshelf` | Small sealed speakers at arm's length | `PASS` | 0 |
| `garage-2-1-ported-sub` | A ported sub with a subsonic high-pass | `PASS` | 0 |
| `reference-level-flat` | Listening at the reference level, nothing to compensate | `PASS` | 0 |
| `midnight-whisper-deep-cut` | Whisper level down to 30 Hz, a cut above 12 dB | `WARN` | 0 |
| `ported-sub-without-hpf` | A ported sub without a stated high-pass | `WARN` | 0 |
| `all-day-project-session` | 330 min, longer than the 240 min play cap | `WARN` | 0 |
| `heater-fan-masking` | Music only 6 dB above a fan heater | `WARN` | 0 |
| `noisy-dac-whisper` | A cut of 17.49 dB on a 72 dB converter | `FAIL` | 1 |
| `extreme-attenuation` | A cut above 20 dB | `FAIL` | 1 |

`--all` judges all of them, and the worst status decides:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --all; echo "exit status: $?"
```

```text
Low-volume loudness contour plans of all presets

The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Status  Exit  Preset                          Listening  Reference   Cut dB   SNR dB  Headroom dB
PASS    0     late-night-wrenching                   60         78     7.17    92.83        15.83
PASS    0     nearfield-workbench-bookshelf          68         80     4.53    93.47        12.47
PASS    0     garage-2-1-ported-sub                  65         80     6.96    97.04        12.04
PASS    0     reference-level-flat                   80         80     0.00    98.00         5.00
WARN    0     midnight-whisper-deep-cut              50         82    15.20    94.80        21.80
WARN    0     ported-sub-without-hpf                 62         80     8.21    91.79        14.79
WARN    0     all-day-project-session                67         80     5.39    92.61        12.61
WARN    0     heater-fan-masking                     64         78     5.42    92.58        13.58
FAIL    1     noisy-dac-whisper                      45         85    17.49    54.51        27.51
FAIL    1     extreme-attenuation                    35         85    24.56    87.44        30.44

10 presets: 4 PASS, 4 WARN, 2 FAIL

Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn
the volume down before you load or remove the filters, and raise it slowly.

WORST STATUS: FAIL
exit status: 1
```

Exit status 1 is expected here, as two presets are made to fail.

`--list-presets` prints the descriptions and always has exit status 0:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --list-presets; echo "exit status: $?"
```

```text
The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.
  late-night-wrenching [PASS] (default): Quiet music at 60 dB for late-night work, from sealed
      speakers down to 55 Hz.
  nearfield-workbench-bookshelf [PASS]: Small sealed bookshelf speakers at arm's length on the
      workbench.
  garage-2-1-ported-sub [PASS]: A garage 2.1 system with a ported subwoofer that a subsonic
      high-pass protects.
  reference-level-flat [PASS]: Listening at the reference level, where nothing is to be compensated.
  midnight-whisper-deep-cut [WARN]: Whisper level at midnight on a full-range system down to 30 Hz,
      which takes a deep cut.
  ported-sub-without-hpf [WARN]: A ported subwoofer without a subsonic high-pass at low volume.
  all-day-project-session [WARN]: Five and a half hours of quiet music, longer than the 4-hour play
      cap.
  heater-fan-masking [WARN]: A fan heater that covers the quiet passages, which no equalizer brings
      back.
  noisy-dac-whisper [FAIL]: Whisper level through a noisy converter with only 72 dB of SNR.
  extreme-attenuation [FAIL]: Barely audible music, compensated down to 25 Hz.
exit status: 0
```

## CLI reference

```text
plan_loudness_contour.py [--preset NAME] [value options] [--json | --emit-yaml] | --all | --list-presets
```

| Option | Meaning |
|---|---|
| `--preset NAME` | Start from these values. Default: `late-night-wrenching`, unless values are given |
| `--all` | Judge every preset; the worst status decides. Takes no values |
| `--list-presets` | List the presets with their status. Takes no values |
| `--json`, `--format json` | JSON instead of text. Also with `--all` and `--list-presets` |
| `--format text` | The default |
| `--emit-yaml` | Only the CamillaDSP snippet. Not with `--all`, `--list-presets`, `--json` or `--format` |
| `--help` | All options and presets |

| Value | Range | Meaning |
|---|---|---|
| `--listening-spl-db` | 20 to 90 dB | Level at which you listen |
| `--reference-spl-db` | 20 to 90 dB | Level for which the sound was mixed or tuned |
| `--f3-hz` | 20 to 200 Hz | Lowest usable frequency, or the tuning of a ported box. Without it the compensation begins at 31.5 Hz |
| `--enclosure-type` | `sealed`, `ported` | A ported box needs a subsonic high-pass |
| `--subsonic-hpf-hz` | 10 to 200 Hz | Corner of the high-pass that you have |
| `--system-snr-db` | 50 to 140 dB, default 96 | SNR of converter and amplifier |
| `--ambient-noise-dba` | 0 to 120 dBA | Noise in the garage |
| `--session-minutes` | 0.1 to 1440 min | Length of the session |
| `--limiter-dbfs` | -12 to -0.1 dBFS, default -1 | Limiter ceiling |

- **With `--preset`**, a value replaces that one value of the preset. No option takes a value away.
- **With values and no `--preset`**, only these are judged. `--listening-spl-db` and `--reference-spl-db` are then required.

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN`, and always for `--list-presets` |
| 1 | `FAIL`, with `--all` if any preset fails |
| 2 | Invalid input: one line `error: ...` on stderr and nothing on stdout, also with `--json` |

### Invalid input

A limiter at 0 dBFS leaves no safety and is refused. Stdout is thrown away here, so what you see came from stderr:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --preset late-night-wrenching --limiter-dbfs 0 > /dev/null; echo "exit status: $?"
```

```text
error: --limiter-dbfs: must be a finite number from -12 to -0.1 dBFS
exit status: 2
```

One level alone is not enough:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --listening-spl-db 60; echo "exit status: $?"
```

```text
error: --reference-spl-db: is required
exit status: 2
```

A snippet fits one level and one speaker, so there is none for all presets:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --all --emit-yaml; echo "exit status: $?"
```

```text
error: --emit-yaml: cannot be combined with --all
exit status: 2
```

### JSON for scripts

`--json` prints the whole result, with the full report of the advisor under `advisor`. This picks out the key figures:

```sh
python3 examples/loudness-contour/plan_loudness_contour.py --preset garage-2-1-ported-sub --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
names = ("status", "ok", "exit_status", "applied", "live_sound_changed", "midrange_cut_db", "residual_snr_db", "headroom_margin_db", "derived")
picked = {name: result[name] for name in names}
picked["subsonic"] = result["advisor"]["subsonic"]
picked["filters"] = list(result["advisor"]["eq"]["camilladsp_filters"])
print(json.dumps(picked, indent=2))'
```

```json
{
  "status": "PASS",
  "ok": true,
  "exit_status": 0,
  "applied": false,
  "live_sound_changed": false,
  "midrange_cut_db": 6.950824,
  "residual_snr_db": 97.049176,
  "headroom_margin_db": 12.049176,
  "derived": {
    "exit_status": 0,
    "biquad_count": 4,
    "highest_biquad_gain_db": -0.8,
    "subsonic_hpf_source": "stated",
    "note": "Worked out by this script from the results of the advisor, and not by the advisor."
  },
  "subsonic": {
    "enclosure_type": "ported",
    "stated_hz": 27.0,
    "recommended_hz": 27.2,
    "used_hz": 27.0
  },
  "filters": [
    "loudness_subsonic",
    "loudness_shelf_1",
    "loudness_shelf_2",
    "loudness_mid",
    "loudness_presence",
    "loudness_limiter"
  ]
}
```

In a pipe, `$?` is the exit status of the last command and not that of the planner, so read `exit_status` instead. The JSON has up to six decimals.

## Advisor & Planner Limits

A `PASS` means that the numbers you typed fit a simple model. It does not promise that it sounds right, that the speaker is safe or that nobody wakes up.

**What the advisor takes for granted:**

- **ISO 226 is about pure tones**, heard from straight ahead in a free field, by listeners from 18 to 25 years with normal hearing. Music in a garage is none of that, and you may not
  be either. Take the curve as a starting point and trust your ears. Use less if it booms.
- **It is the edition of 2003**, not that of 2023. It covers 20 Hz to 12.5 kHz, and above 80 phon only up to 4 kHz. Beyond that the treble is extrapolated.
- **The levels are what you say they are.** They are estimates taken as phon. A phone app can be wrong by several dB, and a dBA reading hides most of the bass. The difference
  between the two levels matters most, so use one meter, one place and the same music.
- **The sound was balanced at the reference level**, with peaks at -6 dBFS. If it was not, the filters keep that fault.
- **The filters only approximate the curve.** The largest error is 0.74 dB in the default preset and 1.27 dB in `midnight-whisper-deep-cut`. The responses are calculated for 48 kHz.

**What it leaves out:**

- **No room and no measurement correction.** Corners and room modes can add more bass than is compensated here. Correct the room first, at a normal level: see
  [measure, improve, verify](measure-improve-verify.md).
- **One static setting for one level.** The filters do not follow the volume control or the music. Quiet passages get no more than loud ones.
- **No excursion, distortion, port noise or power.** f3 is no safe level, and a high-pass that passes here is only at a sensible place.
- **No neighbors.** Nothing here estimates what is heard behind a wall.
- **No hearing protection.** The play cap is compared with the number you type, and it stops no music. See [hearing safety and noise dose](hearing-safety-and-noise-dose-guide.md).

**What the planner adds.** These values are derived by the script and do **not** come from the advisor:

- `biquad_count`: the number of shelves and peaks;
- `highest_biquad_gain_db`: the highest gain among them, never above 0, and `null` if there are none;
- `subsonic_hpf_source`: `stated`, `advisor` or `none`;
- the exit status, and with `--all` the worst status and the counts.

**The planner is read-only.** It opens no device, uses no network, writes no file and applies nothing. The preset values are made up. It is no second opinion either: it uses the
advisor, so a mistake in the model is in both.

## A checklist for tonight

1. Measure the reference level and the listening level: same meter, same chair, same track.
2. Look up f3, or the tuning of a ported box, and the high-pass that is really in place.
3. Run the planner with **your** values. `FAIL`? Do not load it.
4. Think of the people behind the wall. If in doubt, leave it out.
5. Volume down, load the filters, raise the volume slowly by the makeup at most.
6. Boomy? The room may already add bass. Plan again with a smaller difference between the levels.
7. Volume down before you take the filters out.

## Run the tests

```sh
python3 -m unittest discover -s examples/loudness-contour -p 'test_*.py'
```

They test the script: presets, options, limits, refusals, and that every figure is that of the advisor. They prove nothing about your garage. The links and anchors of this page are
checked with all others:

```sh
python3 -m unittest tests/docs_links.py
```

## Where next

- [Loudness contour advisor](../loudness-contour-advisor.md): the reference, with every formula, and the same functions from Python
- [Loudness planner](../loudness-planner.md): another cut-only compensation, with adjustable strength and an amplifier budget, but without f3 and enclosure
- [Neighbor noise and the open garage door](neighbor-noise-and-open-door.md): what gets out, and what to do about it
- [Noise floor, hiss and gain structure](noise-floor-and-gain-structure-guide.md): get SNR back before you spend it
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): the levels from the source to the amplifier
- [Subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): why a ported sub needs a high-pass
- [Headphones and the nearfield workbench](headphone-and-workbench-monitoring.md): the quietest way of all for everybody else
- [Safety invariants](safety-invariants.md): every hard limit, and whether it is live or only advice
