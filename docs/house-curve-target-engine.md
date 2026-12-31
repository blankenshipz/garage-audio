# House-curve target engine

A speaker that measures flat at the seat usually sounds thin. Most people prefer more bass than treble in a room: a
house curve. The usual way to get one is to boost the bass, which costs amplifier power, cone movement and digital
headroom just where a garage system has least to spare.

This tool gets the same curve by cuts only. It compares the response at your seat with a target, and works out filters
that never raise any frequency. It only calculates: it opens no audio device or network connection and changes nothing.
It needs Python and this repository, no other packages.

## Quick start

1. Measure at the seat and save the result as JSON, see [your measurement](#your-measurement).
2. Work out the room volume (length x width x height) and the RT60. If you do not know the RT60, 0.7 s is a fair start
   for a garage with things in it and 1.1 s for a bare one. See [room decay](room-decay.md).
3. Look at the plan, then write the configuration:

   ```bash
   python3 -m garage_audio.house_curve_target_engine --target harman_6db --measurement seat.json \
     --room-volume-m3 95 --rt60-s 0.9 --f3-hz 38
   python3 -m garage_audio.house_curve_target_engine --target harman_6db --measurement seat.json \
     --room-volume-m3 95 --rt60-s 0.9 --f3-hz 38 --emit-yaml > house-curve.yml
   ```

4. Replace the placeholder device names, start with the volume down, and measure again.

Without `--measurement` you get a synthetic room, which is good for trying things and not for your system.

## A +6 dB bass rise without a boost

Only the difference between bass and treble makes a house curve. "Bass 6 dB up" and "everything above the bass 6 dB
down" are the same curve at a different volume:

| | Bass | Midrange | Highest digital gain |
| --- | --- | --- | --- |
| +6 dB low shelf | +6 dB | 0 dB | +6 dB: clips on a full-scale bass note |
| -6 dB high shelf | 0 dB | -6 dB | 0 dB: cannot clip |

So `harman_6db` is a high shelf of -6 dB at about 105 Hz, and a gentle roll-off above 2 kHz. In a room the shelf is
moved and shared with other filters, so that room and filters together follow the target:

```console
$ python3 -m garage_audio.house_curve_target_engine --preset bright_concrete_garage_harman_6db
Target: harman_6db: Harman-style +6 dB bass rise below about 105 Hz, gentle roll-off above 2 kHz
Response: synthetic, judged from 38 to 16000 Hz
Schroeder frequency: 215.2 Hz
Tracking error: 3.03 dB before, 1.00 dB after
Headroom cost: 5.8 dB
Highest filter gain -1.30 dB, highest level of the chain -0.105 dB: no overshoot
Filters:
  type            Hz      dB       Q  region
  Peaking       73.7   -3.00       8  below_schroeder
  Highshelf    150.0   -5.30     0.5  below_schroeder
  Peaking      237.9   -1.30     1.2  above_schroeder
  Peaking     4770.1   -3.95     0.6  above_schroeder
  Highshelf   9600.0   -2.15  0.7071  above_schroeder
Note: Calculation only: nothing was changed and no sound was played.
Note: All gains are at or below 0 dB. The midband is 5.8 dB quieter: turn the volume up by as much only if the amplifier and the woofers have it to spare.
Note: Above 215 Hz only broad filters are used: peaking Q up to 1.2, shelf Q up to 0.7071.
Note: Left alone, not boosted: nulls near 110 Hz. Move the speaker or the seat instead.
Note: This is a synthetic room, not yours. Measure at the seat before you use the filters.
```

**The headroom cost** is what you pay: how much quieter 500 Hz to 2 kHz gets, where most of the loudness is. Turn the
volume up by that much and you are as loud as before, with more bass. The amplifier and the woofers then have to deliver
those extra decibels in the bass: 6 dB is four times the power. If they cannot, listen quieter or take a smaller
rise. A target that only cuts the bass costs nothing.

**The tracking error** is the RMS difference from the target between the larger of f3 and 30 Hz, and 16 kHz, after
taking out the best constant offset. It does not go to zero, mostly because nulls are left alone.

## Why the shelf Q stops at 0.7071

A shelf with a high Q does not go straight from one level to the other. It overshoots at both ends, and a *negative* shelf
overshoots upward: a cut that boosts. For a -6 dB high shelf:

| Q | Highest level | Lowest level |
| --- | --- | --- |
| 0.5 | 0.00 dB | -6.00 dB |
| 0.7071 | 0.00 dB | -6.00 dB |
| 0.8 | +0.07 dB | -6.07 dB |
| 1.0 | +0.44 dB | -6.44 dB |
| 1.2 | +0.91 dB | -6.91 dB |
| 2.0 | +2.87 dB | -8.87 dB |

0.7071 (one over the square root of two) is the steepest shelf that still falls all the way, whatever its gain. A
peaking cut never goes above 0 dB at any Q. When no filter is above 0 dB anywhere, no chain of them is either. The engine
still calculates the whole chain at 96 points per octave from 20 Hz to 20 kHz, and refuses its own result above
+0.01 dB.

```console
$ python3 -m garage_audio.house_curve_target_engine --preset unsafe_shelf_q_overshoot
error: Refused: shelf_q 1.2. A shelf Q above 0.7071 overshoots 0 dB, also with a negative gain.
```

## Equalize the room only below the Schroeder frequency

The Schroeder frequency is `2000 * sqrt(RT60 / volume)`, with the RT60 in seconds and the volume in cubic metres:

| Garage | Volume | RT60 | Schroeder frequency |
| --- | --- | --- | --- |
| one car, furnished | 40 m3 | 0.5 s | 224 Hz |
| workshop, concrete floor | 60 m3 | 0.9 s | 245 Hz |
| two cars, some storage | 90 m3 | 0.7 s | 176 Hz |
| two cars, bare concrete | 95 m3 | 1.1 s | 215 Hz |

**Below it** single room modes stand out as humps that are much the same around the seat. A narrow cut on a hump works,
with a Q up to 8.

**Above it** thousands of reflections overlap. The narrow peaks and dips you measure there move when you move your head,
so a filter that fits them is wrong everywhere else, and it damages the direct sound, which was fine. Only broad
filters are used: peaking Q up to 1.2, shelf Q up to 0.7071. In a small, very live room the formula can give more than
500 Hz; narrow cuts still stop at 500 Hz.

**Nulls are never boosted.** At a null the reflections cancel the direct sound, and more level cancels just the same. The
engine names the nulls it leaves alone. It also does not lower everything around a null to make up for it. Move the
speaker or the seat: see [early reflections](early-reflection-comb-filter-engine.md).

## Targets

| Family | Curve |
| --- | --- |
| `harman_6db` | 6 dB more bass than midrange, turning at about 105 Hz; -0.5 dB per octave above 2 kHz |
| `harman_8db` | the same with 8 dB |
| `bk_tilt` | -0.8 dB per octave from 100 Hz to 16 kHz, flat outside, after Bruel & Kjaer |
| `toole_in_room` | -0.5 dB per octave, what a speaker with a flat direct sound tends to give in a room |
| `garage_workshop_warm` | flat to 2 kHz, then -1.5 dB per octave, against glare from concrete and steel |
| `late_night_bass_tamed` | up to 7 dB less low bass, from about 80 Hz down, for the neighbors |

They are simple curves in the style of the ones they are named after, not copies of published data. Taste differs by
several decibels: start with one and adjust by ear.

## Presets

`--preset NAME` loads an example room; any other option replaces its value. The numbers are for the presets as they are.

| Preset | Target | Error before, after | Headroom cost |
| --- | --- | --- | --- |
| `bright_concrete_garage_harman_6db` | `harman_6db` | 3.0, 1.0 dB | 5.8 dB |
| `two_car_modal_bass_bk_tilt` | `bk_tilt` | 2.4, 1.4 dB | 1.6 dB |
| `workshop_fatigue_tamer` | `garage_workshop_warm` | 2.4, 0.4 dB | 1.2 dB |
| `late_night_suburban_tamed` | `late_night_bass_tamed` | 2.3, 1.0 dB | 0.0 dB |
| `unsafe_positive_bass_boost` | refused, exit status 2 | | |
| `unsafe_shelf_q_overshoot` | refused, exit status 2 | | |

```console
$ python3 -m garage_audio.house_curve_target_engine --list-presets
Presets:
  bright_concrete_garage_harman_6db  bare concrete two-car garage, bright treble, Harman +6 dB bass
  two_car_modal_bass_bk_tilt         two-car garage with strong bass modes, downward tilt
  workshop_fatigue_tamer             workshop with steel shelves and a concrete floor, less glare
  late_night_suburban_tamed          attached suburban garage at night, less low bass
  unsafe_positive_bass_boost         a request for a +6 dB bass boost, which is refused
  unsafe_shelf_q_overshoot           a request for a shelf Q of 1.2, which overshoots and is refused
Target families:
  harman_6db                         Harman-style +6 dB bass rise below about 105 Hz, gentle roll-off above 2 kHz
  harman_8db                         Harman-style +8 dB bass rise below about 105 Hz, gentle roll-off above 2 kHz
  bk_tilt                            Bruel & Kjaer style tilt: -0.8 dB per octave from 100 Hz to 16 kHz, flat outside
  toole_in_room                      predicted in-room slope of a speaker with a flat direct sound: -0.5 dB per octave
  garage_workshop_warm               flat to 2 kHz, then -1.5 dB per octave against glare from concrete and steel
  late_night_bass_tamed              up to 7 dB less low bass, from about 80 Hz down, for the neighbors
```

## Your measurement

A JSON list of 8 to 20000 points in rising order, which has to reach from f3 (or 30 Hz, if that is higher) to 16 kHz:

```json
[{"freq_hz": 20.0, "db": 71.2}, {"freq_hz": 21.2, "db": 72.0}]
```

The absolute level does not matter. Between the points it is interpolated over the logarithm of the frequency. Export
it with 1/12 octave smoothing: the engine looks at 24 points per octave and does not smooth for you. An average of a
few positions around the seat is better than one. See the [measurement guide](DIY_ACOUSTIC_MEASUREMENT_GUIDE.md).

## The CamillaDSP configuration

`--emit-yaml` prints a stereo configuration with the same filters and a limiter at the end of both outputs. Before it is
printed, [the DSP linter](dsp-linter.md) checks it, and it has to pass without a warning.

```console
$ python3 -m garage_audio.house_curve_target_engine --preset late_night_suburban_tamed --emit-yaml
# python3 -m garage_audio.house_curve_target_engine: late_night_bass_tamed, cut-only. Placeholder device names: replace them.
# Headroom cost 0.0 dB. Tracking error 2.25 dB before, 0.95 dB after.
# Calculation only: nothing was changed and no sound was played.
# All gains are at or below 0 dB. The midband is 0.0 dB quieter: turn the volume up by as much only if the amplifier and the woofers have it to spare.
# Above 158 Hz only broad filters are used: peaking Q up to 1.2, shelf Q up to 0.7071.
# Left alone, not boosted: nulls near 104 Hz. Move the speaker or the seat instead.
# This is a synthetic room, not yours. Measure at the seat before you use the filters.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  fit_1_peaking:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 40.0
      q: 8.0
      gain: -3.63
  fit_2_lowshelf:
    type: "Biquad"
    parameters:
      type: "Lowshelf"
      freq: 48.0
      q: 0.7071
      gain: -9.35
  fit_3_peaking:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 69.2
      q: 8.0
      gain: -3.91
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
pipeline:
  - type: "Filter"
    channels:
      - 0
      - 1
    names:
      - "fit_1_peaking"
      - "fit_2_lowshelf"
      - "fit_3_peaking"
      - "output_limiter"
```

It has no crossover and no protection for a ported woofer or a bare tweeter. For those, put the filters into the
configuration that you already have.

## Options

| Option | Bounds | Default |
| --- | --- | --- |
| `--target FAMILY` | see [targets](#targets) | `harman_6db` |
| `--room-volume-m3` | 10 to 2000 | 90 |
| `--rt60-s` | 0.1 to 5 | 0.7 |
| `--f3-hz` | 10 to 300, the -3 dB corner of the speaker | 40 |
| `--limiter-dbfs` | -12 to -0.1 | -1 |
| `--shelf-q` | 0.3 to 0.7071, the highest shelf Q the fit may use | 0.7071 |
| `--filter TYPE:FREQ:GAIN:Q` | your own cut, up to 8 of them: `peaking`, `lowshelf` or `highshelf`, 20 to 20000 Hz, -12 to 0 dB | none |
| `--measurement FILE` | see [your measurement](#your-measurement) | synthetic room |
| `--json`, `--emit-yaml` | the report as JSON, the configuration; together the YAML is in the field `yaml` | text |

Your own filters are kept as they are, and the rest is fitted around them.

## Safety bounds

The exit status is 0 with a result and 2 if anything is refused, with the reason on stderr. With `--json`, stdout has
an object with `code` and `message` too. A value outside its bounds is refused, never adjusted.

* **No boost.** Any gain above 0 dB and `--allow-boost` are refused.
* **Shelf Q** above 0.7071 is refused.
* **Peaking Q** above 8 is refused, and above 1.2 from the Schroeder frequency (or 500 Hz) up.
* **Limiter** outside -12 to -0.1 dBFS is refused.
* **Room volume, RT60 and f3** outside the bounds above, and values that are not finite numbers, are refused.
* **Unknown targets and presets, and malformed measurements** are refused.

```console
$ python3 -m garage_audio.house_curve_target_engine --preset unsafe_positive_bass_boost
error: Refused: positive gain (+6 dB). This engine only cuts; a bass rise is made by lowering everything else.
```

## Limits

* It works on the level only, not on decay or phase. A cut on a mode shortens its ringing, but treatment does more.
* One curve for both channels. If left and right differ much, plan each and use the filters on that side.
* The filters are for a sample rate of 48 kHz.
* Turn the volume up slowly after a change: cuts leave room to play louder than the woofers can take.

## Related tools

* [Target curves](target-curves.md): store your own target curve and make a peaking-only plan for it. Use it for a curve
  that is not in the list above; use this engine for shelves, the Schroeder split and the headroom cost.
* [Equal-loudness contour engine](equal-loudness-contour-engine.md): changes the balance with the volume, on top of a
  house curve.
* [Microphone calibration engine](mic-calibration-engine.md): correct the microphone first, or you equalize its errors.
