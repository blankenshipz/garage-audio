# In-room tonality: tilt, smoothness, score and cut-only shelves

This engine answers three questions about a measured garage: is it too bright, too dark or too boomy? Which of several setups is
best? And which gentle cut would help? The code is in `garage_audio/preference_tonality_score_engine.py` (standard library only).

It is read-only: it plays nothing, opens no device and applies nothing. It never boosts. For how to take a measurement, see the
[measurement guide](DIY_ACOUSTIC_MEASUREMENT_GUIDE.md); for other targets, see [target curves](target-curves.md).

## What a good room looks like

A speaker that is flat in open air does not measure flat in a room. Its bass spreads in all directions and is reinforced by the
walls, while its treble is a narrow beam and is absorbed. So a good system shows a smooth line that **falls towards the treble**,
usually by about **0.8 to 1.1 dB per octave**. The engine accepts -1.2 to -0.7 dB per octave as the preferred range and aims for
-0.95. An in-room curve that is flat sounds thin and bright.

| Metric | What it is | Good |
|---|---|---|
| `slope_db_per_oct` | Least squares slope of dB against log2(Hz), points from 100 Hz to 10 kHz | -1.2 to -0.7 |
| `smoothness_r2` | Squared Pearson correlation of the same points: how much of the variation is the straight line | near 1 |
| `nbd_db` | Narrowband deviation: mean distance of each point from 100 Hz to 12 kHz to the mean of all points within 1/4 octave of it, itself included | below 1 |
| `lfx_hz` | Low-frequency extension: going down from 300 Hz, where the curve first falls more than 6 dB below its 300 to 1000 Hz mean | 30 or lower |
| `bass_balance_db` | Mean level from 40 to 120 Hz minus that from 300 to 1200 Hz | about +3 |

Band means are taken over log frequency on the interpolated curve, so the spacing of your points does not matter.

- **r2 also depends on the tilt.** A flat curve has little tilt to explain, so even a small ripple gives an r2 near 0. Read it
  together with NBD, which does not have this effect. A curve with no variation at all counts as 1.
- **NBD needs resolution.** Use 1/12 octave points or finer. With points more than about 1/4 octave apart it cannot see narrow
  peaks, and the report says so.
- **LFX stops at the first gap.** A deep null at 90 Hz gives an LFX near 90 Hz, even if there is bass below it. If the curve never
  falls that far, LFX is the lowest frequency that was measured, not the real limit of the speaker.

## Flags

| Flag | Condition | Shelf |
|---|---|---|
| `BRIGHT_HARSH_TILT` | slope above -0.3 dB per octave | Highshelf cut at 1500 Hz |
| `DARK_MUFFLED_TILT` | slope below -1.8 dB per octave | none: the treble is never boosted |
| `EXCESSIVE_BASS_BLOOM` | bass balance above +6 dB | Lowshelf cut at 80 Hz |
| `JAGGED_RESPONSE_HIGH_NBD` | NBD above 2.5 dB | none: a broad shelf does not remove narrow peaks |
| `BALANCED_IN_ROOM_TONALITY` | none of the others | none |

A curve can have several flags, and a bright room with too much bass gets both shelves. A curve without a flag can still be outside
the preferred range: `slope_in_preferred_range` in the JSON shows that.

## Score and A/B grading

Each part goes in a straight line from 1 at its target to 0 at its limit, and is held between 0 and 1. For LFX, the line is
straight over log frequency.

```text
score = 100 * (0.35 * slope + 0.15 * smoothness + 0.20 * nbd + 0.15 * bass_balance + 0.15 * lfx)

slope        = 1 - |slope_db_per_oct + 0.95| / 1.25
smoothness   = smoothness_r2
nbd          = 1 - nbd_db / 3
bass_balance = 1 - |bass_balance_db - 3| / 9
lfx          = log(120 / lfx_hz) / log(120 / 30)
```

The weights are a rule of thumb for comparing setups **in one room**. The score is not a listening-test model and cannot be
compared with published loudspeaker preference ratings. Measure all profiles with the same microphone, position and smoothing.
Curves are ranked by score; equal scores go by name, and the order of the input does not matter.

```console
$ python3 -m garage_audio.preference_tonality_score_engine --preset ab_compare_flat_vs_warm_vs_bright
1. warm: 95.0 / 100  [BALANCED_IN_ROOM_TONALITY]
   Balanced: no tilt, bass or narrowband problem was found.
   slope -0.89 dB/oct, r2 0.948, NBD 0.32 dB, LFX 21.4 Hz, bass balance +2.76 dB
   - No shelf is needed.
   DSP linter: pass, 0 violations, 0 warnings
2. flat: 51.0 / 100  [BRIGHT_HARSH_TILT]
   Bright and probably harsh: the treble does not fall enough towards the top.
   slope +0.01 dB/oct, r2 0.002, NBD 0.31 dB, LFX 24.6 Hz, bass balance -0.05 dB
   predicted with shelf: 91.8 / 100, slope -0.93 dB/oct, bass balance +0.76 dB
   - Apply a Highshelf of -5 dB at 1500 Hz, Q 0.5, then measure again.
   - Bare concrete reflects treble. If the room is bare, rugs, moving blankets and panels treat the cause.
   DSP linter: pass, 0 violations, 0 warnings
...
```

## Why bare concrete sounds harsh

Concrete, steel doors and drywall reflect almost all treble, where carpet, curtains and sofas would absorb it. The reflected
treble adds to the direct sound, the curve no longer falls, and cymbals and voices get an edge. Raising the bass to compensate
costs amplifier power and driver excursion. **Lowering the treble gives the same balance without a boost**:

```console
$ python3 -m garage_audio.preference_tonality_score_engine --preset bright_bare_concrete_glare_tilt
1. bare_concrete: 44.6 / 100  [BRIGHT_HARSH_TILT]
   Bright and probably harsh: the treble does not fall enough towards the top.
   slope +0.36 dB/oct, r2 0.337, NBD 0.55 dB, LFX 34.2 Hz, bass balance -0.19 dB
   predicted with shelf: 89.0 / 100, slope -0.95 dB/oct, bass balance +0.95 dB
   - Apply a Highshelf of -7 dB at 1500 Hz, Q 0.5, then measure again.
   - Bare concrete reflects treble. If the room is bare, rugs, moving blankets and panels treat the cause.
   DSP linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A shelf changes the balance, but not the echo. Treat the room as well: see the
[treatment guide](DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md).

The shelf has a Q of 0.5 by default, so it acts like a gentle tilt. Up to a Q of 0.7071 a shelf goes smoothly from one level to
the other. Above that it overshoots, and even a "cut" boosts a little near its corner. The engine tries cuts from 0.5 to 9 dB in
steps of 0.5 dB. Of those that clear the flag it takes the one with the best predicted score. The prediction assumes that the room
responds as the filter does, so always measure again.

A subwoofer in a corner gets a low shelf instead:

```console
$ python3 -m garage_audio.preference_tonality_score_engine --preset boomy_corner_sub_bass_heavy
1. corner_sub: 83.0 / 100  [EXCESSIVE_BASS_BLOOM]
   Boomy: the bass is far above the midrange.
   slope -1.05 dB/oct, r2 0.870, NBD 0.33 dB, LFX 20.0 Hz, bass balance +9.08 dB
   predicted with shelf: 88.0 / 100, slope -0.82 dB/oct, bass balance +5.83 dB
   - Apply a Lowshelf of -6 dB at 80 Hz, Q 0.5, then measure again.
   DSP linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Try moving the subwoofer first. A shelf lowers all the bass, while a single boomy note needs a narrow cut or a better position.

## CamillaDSP configuration

`--emit-yaml` prints the configuration for the best-ranked curve. With `--json`, every curve has its own `camilladsp_yaml`.

```console
$ python3 -m garage_audio.preference_tonality_score_engine --preset bright_bare_concrete_glare_tilt --emit-yaml
# Cut-only tonality shaping for: bare_concrete
# Replace both device names, and set the format and channel counts of your interface.
# Full-range stereo only. Keep every crossover, tweeter high-pass and subsonic high-pass you already have.
# Never boost, and keep the limiter last.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "channels": 2, "format": "S32_LE", "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "channels": 2, "format": "S32_LE", "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  tonality_highshelf: {"type": "Biquad", "parameters": {"type": "Highshelf", "freq": 1500.0, "q": 0.5, "gain": -7.0}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["tonality_highshelf", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["tonality_highshelf", "limiter"]}
```

The text is read back and checked by the [DSP linter](dsp-linter.md). With any violation or warning, it is not printed.

**This is for full-range stereo speakers.** It has no crossover, no tweeter high-pass and no subsonic high-pass. If your setup has
those, keep your configuration and add only the shelf, before the limiter.

## Presets

```console
$ python3 -m garage_audio.preference_tonality_score_engine --list-presets
harman_warm_balanced_2car_garage   ok       Treated two-car garage with a smooth downward tilt
bright_bare_concrete_glare_tilt    ok       Bare concrete and a steel door: no treble fall, glare near 4 kHz
boomy_corner_sub_bass_heavy        ok       Subwoofer in a corner: far too much bass below 100 Hz
ab_compare_flat_vs_warm_vs_bright  ok       Three profiles of one garage, ranked
unsafe_positive_tilt_boost         refused  Asks for a treble boost
unsafe_shelf_q_1_2                 refused  Asks for a shelf with Q 1.2
```

The presets are made-up curves, not measurements. An unsafe one shows a refusal, with exit status 2:

```console
$ python3 -m garage_audio.preference_tonality_score_engine --preset unsafe_shelf_q_1_2
error: shelf Q 1.2: must be at most 0.7071, a steeper shelf overshoots
```

```console
$ python3 -m garage_audio.preference_tonality_score_engine --preset unsafe_positive_tilt_boost --json
{
  "schema_version": 1,
  "ok": false,
  "error": {
    "code": "unsafe_request",
    "message": "allow_positive_tilt_boost: must be false; this engine never boosts"
  }
}
error: allow_positive_tilt_boost: must be false; this engine never boosts
```

Without `--preset`, the command uses `harman_warm_balanced_2car_garage`. The exit status is 0 for a report and 2 for a refusal or
unusable arguments. A flag such as `BRIGHT_HARSH_TILT` does not change the exit status.

## Your own curves

The command takes presets only. Use Python for your own measurements:

```python
from garage_audio.preference_tonality_score_engine import evaluate

report = evaluate({
    'curves': [{'name': 'door closed', 'frequencies_hz': freqs, 'spl_db': levels}],
    'options': {'limiter_dbfs': -3.0},
})
print(report['best'], report['curves'][0]['score'], report['curves'][0]['flags'])
```

The options are `sample_rate_hz` (48000), `shelf_q` (0.5), `shelf_gain_db` (calculated if left out) and `limiter_dbfs` (-1).
A refusal raises `TonalityError`, or its subclass `UnsafeTonalityRequest` for a safety limit. Both are a `ValueError`.

## Safety bounds

No option relaxes these limits. Anything outside them is refused.

| Item | Allowed |
|---|---|
| Points per curve | at least 8, of which 3 from 100 Hz to 10 kHz |
| Lengths | as many levels as frequencies |
| Frequencies | strictly increasing, above 0 and below half the sample rate |
| Coverage | from 40 Hz or lower to 12 kHz or higher |
| Values | finite numbers; NaN, infinity, text and true/false are refused |
| `allow_positive_tilt_boost` | only `false` |
| Shelf gain | -9 to 0.0 dB, never a boost |
| Shelf Q | 0.3 to 0.7071 |
| Limiter | -12.0 to -0.1 dBFS, last on every output |
| DSP linter | 0 violations and 0 warnings |

The limiter catches digital peaks. It does not protect a speaker from too much power or excursion.
