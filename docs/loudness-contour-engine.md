# Loudness contour engine

**Full-sounding music at 60 dB, without a single boost.** Turn music down and the bass seems to vanish first. This engine
works out how much your ears lose after ISO 226, gives the balance back **only by cutting**, and prints a CamillaDSP
configuration that has already passed the [DSP linter](dsp-linter.md). In the same run it checks your headroom, your quiet
hours and your hearing dose.

- **One command for each question:** one level, a whole volume ladder, the exposure of a session, or the finished YAML.
- **Nothing to install:** Python and a checkout. The code is in `garage_audio/loudness_contour_engine.py`, standard library only.
- **Nothing to break:** it is read-only. It opens no audio device, uses no network, plays nothing and applies nothing.

## Start in 30 seconds

Run this from the root of the checkout:

```sh
python3 -m garage_audio.loudness_contour_engine contour --preset morning-coffee
python3 -m garage_audio.loudness_contour_engine ladder --preset workshop-daytime
python3 -m garage_audio.loudness_contour_engine emit-yaml --preset workshop-daytime
```

Does one of the [presets](#presets) look like your garage? Then **make it yours now** with the one number that matters: the
level in dB SPL at 1 kHz, measured where you listen, with 0 dB in this chain.

```sh
python3 -m garage_audio.loudness_contour_engine contour --preset morning-coffee --reference-spl 83 --target-spl 60
```

Pick your next step:

| You want | Go to |
|---|---|
| Quiet music that is not thin | [Early-morning coffee](#1-early-morning-coffee) |
| Settings for every volume of the day | [Daytime volume ladder](#2-daytime-workshop-volume-ladder) |
| No trouble after 22:00 | [Quiet-hours guard](#3-late-night-quiet-hours-guard) |
| To know how long is too long | [Hearing dose and play cap](#4-hearing-dose-and-the-4-hour-play-cap) |
| A file for CamillaDSP | [Export and lint](#5-export-and-lint-a-camilladsp-configuration) |

## Why only cuts

A loudness button boosts the bass. In a garage, with big rooms, small boxes and long sessions, that is the expensive way:

| | With a bass boost | With this engine |
|---|---|---|
| **Digital clipping** | Bass that is already near full scale goes over it | No filter, no gain and no sum of them is above 0 dB, so the chain cannot push a sample peak past full scale by gain |
| **Cone excursion** | Every 6 dB more bass doubles it, and a ported box has little control below its tuning | The filters add none, and a 24 dB/octave high-pass is always there |
| **Limiter headroom** | The boost uses it up, and the limiter pumps on every kick | The cuts add to it: 11.89 dB are left in the [first example](#1-early-morning-coffee) |

The trick is to lower everything the ear still hears well and to leave the lowest bass alone. The midrange that this costs is
given back by a **smaller volume cut**, never by a boost.

> **Turn the volume up elsewhere and you spend that headroom again.** Leave the amplifier where it was when you measured the
> reference level.

Two limits of the promise: filters change the phase, so single peaks can still rise a little, and at the reference level there
are no cuts left. This is what the limiter at the end of the chain is for.

## Workflows

All outputs below are complete and unedited. `echo "exit $?"` shows the [exit status](#exit-status).

### 1. Early-morning coffee

The house is asleep, the kettle is on, and 60 dB SPL is plenty. The system was measured at 80 dB SPL.

```sh
python3 -m garage_audio.loudness_contour_engine contour --preset morning-coffee --target-spl 60; echo "exit $?"
```

```text
Loudness contour for 60 dB SPL, reference 80 dB SPL (ISO 226:2003, strength 0.75, 48000 Hz)
       Hz  delta dB  target dB     EQ dB  whole chain dB
       20     10.52       0.00     -0.36          -15.37
       25     10.00      -0.39     -0.53          -13.21
     31.5      9.43      -0.82     -0.78          -12.90
       40      8.84      -1.26     -1.14          -13.16
       50      8.24      -1.71     -1.56          -13.57
       63      7.58      -2.20     -2.08          -14.09
       80      6.88      -2.73     -2.69          -14.69
      100      6.17      -3.26     -3.29          -15.30
      125      5.47      -3.79     -3.91          -15.92
      160      4.66      -4.40     -4.57          -16.57
      200      3.95      -4.93     -5.11          -17.12
      250      3.23      -5.47     -5.58          -17.59
      315      2.50      -6.02     -5.99          -17.99
      400      1.77      -6.56     -6.33          -18.34
      500      1.19      -7.00     -6.63          -18.64
      630      0.64      -7.41     -6.97          -18.97
      800      0.22      -7.73     -7.43          -19.43
     1000      0.00      -7.89     -8.00          -20.00
     1250     -0.33      -8.14     -8.46          -20.47
     1600     -0.55      -8.30     -8.40          -20.41
     2000     -0.63      -8.36     -8.17          -20.18
     2500     -0.63      -8.36     -8.20          -20.21
     3150     -0.65      -8.38     -8.44          -20.44
     4000     -0.74      -8.45     -8.62          -20.62
     5000     -0.73      -8.44     -8.56          -20.57
     6300     -0.45      -8.23     -7.94          -19.95
     8000      0.26      -7.70     -7.32          -19.33
    10000      1.42      -6.83     -7.00          -19.01
    12500      3.22      -5.47     -6.83          -18.84
Filters, cuts only:
  loudness_slope_1     Highshelf       60 Hz  Q 0.5      -2.87 dB
  loudness_slope_2     Highshelf      150 Hz  Q 0.5      -3.81 dB
  loudness_mid         Peaking       1300 Hz  Q 1        -1.65 dB
  loudness_presence_1  Peaking       3300 Hz  Q 1        -0.95 dB
  loudness_presence_2  Peaking       5000 Hz  Q 1.2      -1.25 dB
  subsonic_highpass    Butterworth 24 dB/octave at 20 Hz
Master gain -12.00 dB, net -20.00 dB at 1 kHz, peak -12.89 dB, limiter -1 dBFS, headroom 11.89 dB
Fit error 0.30 dB RMS, at most 1.25 dB at 1.25e+04 Hz
Verdict: PASS
Read-only: nothing was changed and no sound was played. This is an estimate and not a measurement. Turn the amplifier down before you load a new configuration, and raise it slowly.
exit 0
```

- **delta dB** is how much more level a frequency needs than 1 kHz to sound as at the reference level: 8.24 dB at 50 Hz.
- **target dB** is that curve times the strength of 0.75, moved down until its peak is 0 dB.
- **EQ dB** is what the filters really do. **Whole chain dB** adds the master gain and the high-pass, but not the limiter.
- 1 kHz lands at -20 dB, exactly the way from 80 to 60 dB SPL. 50 Hz stays 6.43 dB above it, and still nothing is boosted.

Too much bass for your room? Use `--strength 0.5`. Walls and corners add bass of their own.

### 2. Daytime workshop volume ladder

One curve does not fit every volume. The ladder calculates each step from background music at 55 dB to loud at 85 dB SPL, here
for a system that reaches 85 dB SPL at 0 dB and a session of two hours:

```sh
python3 -m garage_audio.loudness_contour_engine ladder --reference-spl 85 --session-minutes 120 --steps 55,60,65,70,75,80,85; echo "exit $?"
```

```text
Volume ladder, reference 85 dB SPL, 120 min (ISO 226:2003, strength 0.75)
  dB SPL    used  master dB  1 kHz dB  peak dB  headroom dB  NIOSH %  OSHA %  bands  verdict
      55      55     -18.01    -30.00   -19.26        18.26     0.02    0.20      5  PASS
      60      60     -15.00    -25.00   -16.07        15.07     0.08    0.39      5  PASS
      65      65     -12.00    -20.00   -12.88        11.88     0.25    0.78      5  PASS
      70      70      -9.00    -15.00    -9.69         8.69     0.78    1.56      5  PASS
      75      75      -5.99    -10.00    -6.48         5.48     2.48    3.12      5  PASS
      80      80      -2.99     -5.00    -3.26         2.26     7.87    6.25      5  PASS
      85      85       0.00      0.00     0.00        -1.00    25.00   12.50      0  WARN
Verdict: WARN
  WARN LIMITER_HEADROOM_LOW: Peaks of 0 dBFS in the source exceed the limiter ceiling by 1.00 dB, so it works on them.
  WARN HEARING_DOSE_WARN: At 85 dB: the sustained level is above 80 dB.
Read-only: nothing was changed and no sound was played. This is an estimate and not a measurement. Turn the amplifier down before you load a new configuration, and raise it slowly.
exit 0
```

- **master dB** is the gain to set and **1 kHz dB** the sum with the filters. The difference is what the compensation gives back.
- **headroom dB** is the distance from the highest possible peak to the limiter. It shrinks as the filters flatten out.
- **85 dB SPL warns twice, and rightly so.** No cut is left, so peaks of 0 dBFS reach the limiter at -1 dBFS, and the level is one
  to watch. If your music peaks lower, say so with `--source-peak-dbfs -3`.

**bands** counts the cuts of each step. Add `--json` to get them all, or print one step with `contour --target-spl 65`.

### 3. Late-night quiet-hours guard

After 22:00 a ceiling holds, whatever the volume knob says. With `clamp`, the default, a level above it is lowered:

```sh
python3 -m garage_audio.loudness_contour_engine ladder --quiet-start 22:00 --quiet-end 07:00 --quiet-max-spl 65 --at 22:00 --session-minutes 60 --steps 55,65,75; echo "exit $?"
```

```text
Volume ladder, reference 80 dB SPL, 60 min (ISO 226:2003, strength 0.75)
  dB SPL    used  master dB  1 kHz dB  peak dB  headroom dB  NIOSH %  OSHA %  bands  verdict
      55      55     -15.03    -25.00   -16.10        15.10     0.01    0.10      5  PASS
      65      65      -8.99    -15.00    -9.69         8.69     0.12    0.39      5  PASS
      75      65      -8.99    -15.00    -9.69         8.69     0.12    0.39      5  WARN
Verdict: WARN
  WARN QUIET_HOURS_CLAMPED: 75 dB is above the 65 dB allowed in the quiet hours from 22:00 to 07:00, so 65 dB is used.
Read-only: nothing was changed and no sound was played. This is an estimate and not a measurement. Turn the amplifier down before you load a new configuration, and raise it slowly.
exit 0
```

75 dB was asked for and 65 dB is **used**, with the filters, the gain and the dose that belong to 65 dB. For a script that should
stop instead, use `flag`:

```sh
python3 -m garage_audio.loudness_contour_engine dose --target-spl 75 --quiet-max-spl 65 --quiet-mode flag --at 22:00 --session-minutes 60; echo "exit $?"
```

```text
Exposure at 75 dB for 60 min
  NIOSH (85 dB, 3 dB): 1.24 % of the day, 100 % after 4838 min
  OSHA (90 dB, 5 dB): 1.562 % of the day, 100 % after 3840 min
  Longest session: 240 min (play cap 240 min)
  Quiet hours: exceeded
Verdict: FAIL
  FAIL QUIET_HOURS_EXCEEDED: 75 dB is above the 65 dB allowed in the quiet hours from 22:00 to 07:00.
Read-only: nothing was changed and no sound was played. This is an estimate and not a measurement. Turn the amplifier down before you load a new configuration, and raise it slowly.
exit 1
```

- The window runs over midnight. 22:00 and 06:59 are in it, 07:00 is not.
- **The whole session counts.** One minute from 21:59 is free, and two minutes run into the quiet hours.
- **The engine does not read the clock.** Without `--at`, it warns with `QUIET_HOURS_UNVERIFIED` and enforces nothing. In a
  shell, `--at "$(date +%H:%M)"` gives the time of now.

The ceiling is a level at your ears and not next door. For what passes through walls and doors, read
[neighbor noise and the open door](guides/neighbor-noise-and-open-door.md).

### 4. Hearing dose and the 4-hour play cap

Four hours at 85 dB are half of what NIOSH allows for a day:

```sh
python3 -m garage_audio.loudness_contour_engine dose --level-db 85 --session-minutes 240; echo "exit $?"
```

```text
Exposure at 85 dB for 240 min
  NIOSH (85 dB, 3 dB): 50 % of the day, 100 % after 480 min
  OSHA (90 dB, 5 dB): 25 % of the day, 100 % after 960 min
  Longest session: 240 min (play cap 240 min)
Verdict: WARN
  WARN HEARING_DOSE_WARN: At 85 dB: 50 % of the daily NIOSH dose and the sustained level is above 80 dB.
Read-only: nothing was changed and no sound was played. This is an estimate and not a measurement. Turn the amplifier down before you load a new configuration, and raise it slowly.
exit 0
```

3 dB more double the dose, and the check fails:

```sh
python3 -m garage_audio.loudness_contour_engine dose --level-db 88 --session-minutes 240; echo "exit $?"
```

```text
Exposure at 88 dB for 240 min
  NIOSH (85 dB, 3 dB): 100 % of the day, 100 % after 240 min
  OSHA (90 dB, 5 dB): 37.89 % of the day, 100 % after 633.4 min
  Longest session: 240 min (play cap 240 min)
Verdict: FAIL
  FAIL HEARING_DOSE_EXCEEDED: At 88 dB: 100 % of the daily NIOSH dose.
Read-only: nothing was changed and no sound was played. This is an estimate and not a measurement. Turn the amplifier down before you load a new configuration, and raise it slowly.
exit 1
```

The play cap holds at any level. This session is quiet, but too long:

```sh
python3 -m garage_audio.loudness_contour_engine dose --level-db 70 --session-minutes 241; echo "exit $?"
```

```text
Exposure at 70 dB for 241 min
  NIOSH (85 dB, 3 dB): 1.569 % of the day, 100 % after 1.536e+04 min
  OSHA (90 dB, 5 dB): 3.138 % of the day, 100 % after 7680 min
  Longest session: 240 min (play cap 240 min)
Verdict: FAIL
  FAIL HEARING_DOSE_EXCEEDED: At 70 dB: 241 min is longer than the play cap of 240 min.
Read-only: nothing was changed and no sound was played. This is an estimate and not a measurement. Turn the amplifier down before you load a new configuration, and raise it slowly.
exit 1
```

What four hours mean at each level:

| Level | NIOSH dose | NIOSH 100 % after | OSHA dose | OSHA 100 % after | Verdict for 240 min |
|---|---|---|---|---|---|
| 75 dB | 4.961 % | 4838 min | 6.25 % | 3840 min | PASS |
| 80 dB | 15.75 % | 1524 min | 12.5 % | 1920 min | PASS |
| 82 dB | 25 % | 960 min | 16.49 % | 1455 min | WARN `HEARING_DOSE_WARN` |
| 85 dB | 50 % | 480 min | 25 % | 960 min | WARN `HEARING_DOSE_WARN` |
| 88 dB | 100 % | 240 min | 37.89 % | 633.4 min | FAIL `HEARING_DOSE_EXCEEDED` |
| 91 dB | 200 % | 120 min | 57.43 % | 417.9 min | FAIL `HEARING_DOSE_EXCEEDED` |
| 94 dB | 400 % | 60 min | 87.06 % | 275.7 min | FAIL `HEARING_DOSE_EXCEEDED` |
| 100 dB | 1600 % | 15 min | 200 % | 120 min | FAIL `HEARING_DOSE_EXCEEDED` |

| Finding | When | Exit status |
|---|---|---|
| `HEARING_DOSE_WARN` | From 50 % of the daily NIOSH dose, or a level above 80 dB | 0 |
| `HEARING_DOSE_EXCEEDED` | From 100 % of the daily NIOSH dose, or a session above 240 min | 1 |

The OSHA dose is shown for comparison. NIOSH is the stricter one wherever a warning is due, so it decides.

**Only this session is counted.** A table saw or a compressor on the same day comes on top. Add them with the
[hearing safety advisor](hearing-safety-advisor.md), and wear protection.

### 5. Export and lint a CamillaDSP configuration

```sh
python3 -m garage_audio.loudness_contour_engine emit-yaml --preset workshop-daytime --delay-ms 2.5; echo "exit $?"
```

```text
# Cut-only loudness-compensated volume, from garage_audio.loudness_contour_engine.
# 72 dB SPL at 1 kHz, with 80 dB SPL at 0 dB. ISO 226:2003, strength 0.75.
# It fits this one level. Never raise a gain above 0 dB and keep the limiter last.
# Replace both device names. Turn the amplifier down before you load it, and raise it slowly.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  subsonic_highpass:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 20.0
      order: 4
  loudness_slope_1:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 60.0
      q: 0.5
      gain: -1.12
  loudness_slope_2:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 150.0
      q: 0.5
      gain: -1.55
  loudness_mid:
    type: Biquad
    parameters:
      type: Peaking
      freq: 1300.0
      q: 1.0
      gain: -0.67
  loudness_presence_1:
    type: Biquad
    parameters:
      type: Peaking
      freq: 3300.0
      q: 1.0
      gain: -0.38
  loudness_presence_2:
    type: Biquad
    parameters:
      type: Peaking
      freq: 5000.0
      q: 1.2
      gain: -0.5
  master_gain:
    type: Gain
    parameters:
      gain: -4.796
      inverted: false
      mute: false
      scale: dB
  alignment_delay:
    type: Delay
    parameters:
      delay: 2.5
      unit: ms
      subsample: false
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, loudness_slope_1, loudness_slope_2, loudness_mid, loudness_presence_1, loudness_presence_2, master_gain, alignment_delay, output_limiter]
exit 0
```

The engine runs the linter itself and prints nothing on stdout if it finds a violation. To see its report, pipe the same
configuration as JSON into it:

```sh
python3 -m garage_audio.loudness_contour_engine emit-yaml --preset workshop-daytime --delay-ms 2.5 --json | python3 -m garage_audio.cli lint-dsp check -; echo "exit $?"
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0: peak -5.21 dB at 33.53 Hz, limiter -1 dBFS, high-pass 20 Hz
  Output 1: peak -5.21 dB at 33.53 Hz, limiter -1 dBFS, high-pass 20 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Read-only: nothing was changed and no sound was played.
exit 0
```

For a ported box, name the outputs and the tuning, and its high-pass is checked too:

```sh
python3 -m garage_audio.loudness_contour_engine emit-yaml --preset ported-sub-cinema --json | python3 -m garage_audio.cli lint-dsp check - --ported-sub-channel 0 --ported-sub-channel 1 --port-tuning-hz 28; echo "exit $?"
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0: peak -7.24 dB at 36.58 Hz, limiter -1 dBFS, high-pass 23 Hz
  Output 1: peak -7.24 dB at 36.58 Hz, limiter -1 dBFS, high-pass 23 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
Read-only: nothing was changed and no sound was played.
exit 0
```

**Ready to deploy?** Write it to a new file first, so that a refusal never empties the one in use:

```sh
python3 -m garage_audio.loudness_contour_engine emit-yaml --preset workshop-daytime > loudness.new.yaml && mv loudness.new.yaml loudness.yaml
```

1. Replace `hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER`, and the sample format if your device needs another one.
2. Turn the amplifier down. Only then load the file, and raise the level slowly.
3. Keep the limiter last. The file fits **one level**, so export one for each volume you use.

It treats all channels alike and has **no crossover**. For a bi-amped speaker, put the filters before your crossover instead, and
never connect a bare tweeter to this configuration. See [CamillaDSP safety linting](guides/camilladsp-safety-linting-guide.md).

## Presets

| Preset | For | Target / reference | Strength | High-pass | Limiter | Session | Verdict |
|---|---|---|---|---|---|---|---|
| `morning-coffee` | Quiet music next to the first coffee, sealed speakers | 62 / 80 dB SPL | 0.75 | 20 Hz | -1 dBFS | 60 min | `PASS` |
| `workshop-daytime` | Background music for hand-tool work during the day | 72 / 80 dB SPL | 0.75 | 20 Hz | -1 dBFS | 180 min | `PASS` |
| `woodshop-high-noise` | Music over machine noise; the dose of the machines is not in it, so wear protection | 82 / 88 dB SPL | 0.5 | 35 Hz | -3 dBFS | 90 min | `WARN` |
| `late-night-quiet` | Late at night with quiet hours of at most 60 dB SPL from 22:00 to 07:00 | 58 / 80 dB SPL | 0.75 | 20 Hz | -6 dBFS | 90 min | `PASS` |
| `garage-party-safe` | A loud but time-limited party, below half of the daily NIOSH dose | 84 / 88 dB SPL | 0.5 | 30 Hz | -2 dBFS | 180 min | `WARN` |
| `ported-sub-cinema` | Films with a ported subwoofer tuned to 28 Hz, protected below its tuning | 74 / 85 dB SPL | 0.75 | 23 Hz | -1 dBFS | 150 min | `PASS` |
| `nearfield-workbench` | Small sealed speakers close to the workbench, high-passed at 45 Hz | 66 / 78 dB SPL | 0.75 | 45 Hz | -1 dBFS | 120 min | `PASS` |

`python3 -m garage_audio.loudness_contour_engine presets` prints all values, also those of the ladder. An option replaces a value
of the preset. `--enclosure sealed` drops the port and the high-pass of `ported-sub-cinema`.

## Commands and options

| Command | What it answers |
|---|---|
| `contour` | The contours, the curve and the filters for one level |
| `ladder` | Filters, gain, headroom and dose for several levels |
| `dose` | The exposure of a session |
| `emit-yaml` | A CamillaDSP configuration for one level |
| `presets [NAME]` | The values of all presets, or of one. Takes only `--json` |

The other commands share these options:

| Option | Default | Meaning |
|---|---|---|
| `--preset NAME` | None | Start from a [preset](#presets) |
| `--config FILE` | None | JSON object with the [same values](#json-configuration), `-` for standard input |
| `--target-spl DB` | 65 | Listening level at 1 kHz, 45 to 95 dB SPL |
| `--reference-spl DB` | 80 | Level at 1 kHz with 0 dB in this chain, 45 to 95 dB SPL |
| `--strength N` | 0.75 | Share of the compensation, 0 to 1 |
| `--standard YEAR` | 2003 | Edition of ISO 226: `2003` or `2023` |
| `--sample-rate-hz HZ` | 48000 | `44100`, `48000` or `96000` |
| `--enclosure TYPE` | `sealed` | `sealed` or `ported` |
| `--port-tuning-hz HZ` | None | Tuning Fb, 15 to 100 Hz. Required for a ported box, refused for a sealed one |
| `--subsonic-hpf-hz HZ` | 20, or 0.8 * Fb | High-pass: from 20 Hz sealed, from 0.7 * Fb ported, up to 200 Hz |
| `--limiter-dbfs DBFS` | -1 | Limiter ceiling, -12.0 to -0.1 |
| `--trim-db DB` | 0 | Further cut of the master gain, -60 to 0 |
| `--delay-ms MS` | 0 | Delay of all channels, 0 to 20 |
| `--source-peak-dbfs DBFS` | 0 | Highest peak in the source, -60 to 0 |
| `--channels N` | 2 | Number of channels, 1 to 32 |
| `--session-minutes MIN` | 120 | Length of the session, 0.1 to 1440. Above 240 fails |
| `--steps DB,DB` | 55,60,65,70,75,80,85 | Up to 32 rising levels for `ladder` |
| `--quiet-start HH:MM` | 22:00 | Start of the quiet hours |
| `--quiet-end HH:MM` | 07:00 | End of the quiet hours |
| `--quiet-max-spl DB` | 68 | Highest level in the quiet hours, 45 to 95 dB SPL |
| `--quiet-mode MODE` | `clamp` | `clamp` lowers a level that is too high, `flag` fails |
| `--at HH:MM` | None | Start of the session, for the quiet hours |
| `--band TYPE:FREQ:Q:GAIN` | None | Further cut like `Peaking:63:4:-3`, up to 16. TYPE is `Peaking`, `Lowshelf` or `Highshelf` |
| `--level-db DB` | The target | Only for `dose`: the level to judge, 0 to 140 dB |
| `--json` | Off | Print JSON |

Quiet hours are off until one of the four `--quiet-` options is given, or a preset sets them. The others then take their defaults.
Write a negative number with an exponent with an equals sign: `--trim-db=-1e-3`.

### JSON configuration

The keys are the options with underscores, and levels in dB SPL end in `_spl_db`: `target_spl_db`, `steps_spl_db`. Bands are a
list in `extra_bands`, and `preset` may name a preset. An option on the command line wins over the file, and the file over the
preset.

```sh
echo '{"preset": "nearfield-workbench", "target_spl_db": 64, "extra_bands": [{"type": "Peaking", "freq_hz": 120, "q": 2, "gain_db": -3}]}' | python3 -m garage_audio.loudness_contour_engine dose --config - --session-minutes 90; echo "exit $?"
```

```text
Exposure at 64 dB for 90 min
  NIOSH (85 dB, 3 dB): 0.1465 % of the day, 100 % after 6.144e+04 min
  OSHA (90 dB, 5 dB): 0.5101 % of the day, 100 % after 1.764e+04 min
  Longest session: 240 min (play cap 240 min)
Verdict: PASS
Read-only: nothing was changed and no sound was played. This is an estimate and not a measurement. Turn the amplifier down before you load a new configuration, and raise it slowly.
exit 0
```

The input is strict: at most 1 MiB and 32 levels deep, UTF-8, no unknown key and no key twice. `true`, `"65"` and `NaN` are not
numbers and are refused.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`: a safety limit is violated, like a positive gain, a limiter at 0 dBFS or a session above the play cap |
| 2 | Unusable input, like `NaN`, a target of 20 dB or a file that is not JSON, or an output that cannot be written |

A warning is 0. To stop there too, read `verdict` from `--json`. A pipe that closes early, like with `| head`, does not change the
status and causes no error message. Bash gives the status of the last command of a pipe, unless you `set -o pipefail`.

```sh
python3 -m garage_audio.loudness_contour_engine emit-yaml --limiter-dbfs 0; echo "exit $?"
```

```text
error: limiter_dbfs: 0 dBFS is outside -12.0 to -0.1 dBFS
exit 1
```

```sh
python3 -m garage_audio.loudness_contour_engine contour --target-spl nan; echo "exit $?"
```

```text
error: target_spl_db: must be a finite number
exit 2
```

## Safety invariants

No option, preset or JSON file switches these off:

| Invariant | Limit | If it is violated |
|---|---|---|
| Filters, trim and master gain only cut | At most 0 dB each | `POSITIVE_GAIN` |
| The whole chain only cuts | At most 0 dB from 0 Hz to half the sample rate, checked at 44100, 48000 and 96000 Hz (within 1e-6 dB for rounding) | `CUT_ONLY_VIOLATION` |
| No shelf with an overshoot | Q at most 0.7071 | `SHELF_RESONANCE` |
| Limiter, always last | -12.0 to -0.1 dBFS | `LIMITER_OUT_OF_BOUNDS` |
| Subsonic high-pass, always first | From 20 Hz sealed, from 0.7 * Fb ported | `SUBSONIC_UNSAFE` |
| Delay | 0 to 20 ms | `DELAY_OUT_OF_BOUNDS` |
| Play cap and NIOSH dose | At most 240 min and below 100 % | `HEARING_DOSE_EXCEEDED` |
| Quiet hours in the mode `flag` | At most the stated ceiling | `QUIET_HOURS_EXCEEDED` |
| Emitted YAML passes the linter | No violation | `LINTER_REJECTED`, and no YAML |

Every one of them ends with exit status 1. See the [safety invariants](guides/safety-invariants.md) of the whole project.

## From Python

```python
from garage_audio import loudness_contour_engine as engine

config = engine.build_config('morning-coffee', target_spl_db=60)
report = engine.emit_yaml_report(config)
if report['ok']:
    print(report['yaml'])
```

`contour_report`, `ladder_report` and `dose_report` take the same configuration. Unusable input raises `LoudnessEngineError`, and a
violated limit its subclass `SafetyViolation`.

## What it does not know

- **Your levels are taken as true.** The reference must be measured at the listening position. A phone app can be several dB off.
- **It is a model and no measurement.** ISO 226 holds for pure tones, a free field and normal hearing from 18 to 25 years. Above 80 phon
  its treble is extrapolated.
- **The filters follow the curve closely, not exactly.** `Fit error` says how far off they are: 0.30 dB RMS in the first example, and
  1.25 dB at 12.5 kHz.
- **It does not know your room, speakers or amplifier.** A `PASS` is no permission to play loud.

## Related pages

- [Loudness contour advisor](loudness-contour-advisor.md): adds the f3 of the speaker and the noise of the converter.
- [Loudness planner](loudness-planner.md): adds the power of the amplifier.
- [Low-volume loudness compensation guide](guides/low-volume-loudness-compensation-guide.md): the background, step by step.
- [Subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md): why the high-pass matters.

## Try it, then share it

Run the tests, which need no hardware:

```sh
PYTHONPATH=. python3 -B tests/loudness_contour_engine.py
```

**Start with tomorrow's coffee:** measure your reference level, export one quiet configuration, and compare it with plain volume. If
a preset for your kind of garage is missing, [contribute it](../CONTRIBUTING.md).
