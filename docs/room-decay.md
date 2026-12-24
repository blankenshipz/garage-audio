# Room decay, clarity and acoustic treatment

`garage-audio decay` works out how long a room rings (EDT, T20, T30, RT60) and how clear it is (C50, C80, D50),
suggests what to change in the room, and compares a measurement before and after. The code is in
`garage_audio/room_decay.py` (standard library only).

**The safety rule: never boost to make up for decay, overhang, echo or a null.** Treat the room or move something. EQ
gain stays at or below 0 dB, and only a narrow ringing bass peak may be cut.

It is read-only: it applies no EQ, plays nothing and writes nothing. It does not measure either: you supply an impulse
response or RT60 values as a file, or the room dimensions for a rough estimate.

For the frequencies of room modes, boundary nulls (SBIR) and where to put speakers, see
[room modes, boundary nulls and placement](room-acoustics.md). That page is about level at a frequency; this one is
about time.

## Quick start

```sh
garage-audio decay analyze --input ./impulse.json
garage-audio decay analyze --input ./bands.json --room-type living_room
garage-audio decay analyze --length 6 --width 4 --height 3
garage-audio decay treatment --input ./bands.json --length 6 --width 4 --height 3
garage-audio decay compare --before ./before.json --after ./after.json
```

## Why the room and not the EQ

An equalizer changes how loud a sound is, not how long the room keeps it.

| Problem | Why EQ does not fix it | What does |
|---|---|---|
| Long decay | The direct sound changes along with the reverberation | Absorption |
| Bass overhang | A cut makes one peak quieter at one seat; the room rings as long as before | Bass traps, placement |
| Slap or flutter echo | An echo is a matter of time, not of level at a frequency | Absorb or scatter one of the surfaces |
| Poor clarity | Early and late sound change alike, so their ratio stays the same | Less late sound: absorption |
| Dull, over-damped treble | A boost brightens the direct sound but brings no reflections back | Less thin absorption, slats, scatterers |
| A null | The reflection cancels the direct sound, and a boost raises both | Move the speaker, sub or listener |

`treatment` therefore keeps two lists apart:

- `physical_treatment_required`: every problem found, each with `"eq_can_fix": false` and the reason. It always ends
  with `acoustic_null`, with `"detected": null`: a decay profile cannot show a null, but this is where people reach for
  a boost.
- `dsp_cut_only_candidates`: the bands at 63, 125 and 250 Hz whose RT60 is above the target. Each has
  `"max_gain_db": 0.0` and `"suggested_gain_db": [-6.0, 0.0]`. With the room dimensions, `likely_modes_hz` lists the
  axial modes in that band.

A candidate is **not a filter to apply**. It holds only if a measurement at the seat shows a narrow peak there; check
that with [`room-modes classify`](room-acoustics.md#peaks-and-dips). Without such a peak, do nothing.
`max_recommended_eq_gain_db` is always 0.

## The metrics

### Decay

The energy decay curve (EDC) comes from Schroeder backward integration: the squared impulse response is summed from the
end to the start. This gives a smooth curve of how much energy is still to come. Time zero is the direct sound, the
first sample within 20 dB of the peak.

A recording ends in noise, which would bend the curve and make the decay look too long. So the point where the decay
meets the **noise floor** is found with an iterative method after Lundeby. The curve is cut off there, the noise is
subtracted, and the energy the decay would still have had is added back.

Straight lines fitted to parts of the curve, each extended to 60 dB, give:

| Metric | Fitted from | Usable range needed: with a noise floor / without | What it says |
|---|---|---|---|
| `edt_s` | 0 to -10 dB | 20 / 13 dB | Early decay time, closest to how reverberant a room sounds |
| `t20_s` | -5 to -25 dB | 35 / 28 dB | Decay time from 20 dB |
| `t30_s` | -5 to -35 dB | 45 / 38 dB | Decay time from 30 dB, the most reliable of the three |

`rt60_s` is the best one available: T30, otherwise T20, otherwise EDT. `rt60_metric` says which. The usable range is
`dynamic_range_db`.

| `confidence` | When |
|---|---|
| `high` | From T30, `r_squared` of at least 0.995, and T30 within 10% of T20 |
| `medium` | From T30 or T20, `r_squared` of at least 0.98 |
| `low` | Everything else, and every band estimated from the room dimensions |

`r_squared` says how straight the decay is, with 1 for a perfect line. `curvature_pct` is how much longer T30 is than
T20. More than 10% either way adds a note: a coupled space such as an open door, a strong single reflection, or noise.
RT60 values you supply have no `confidence` unless the file gives one, and neither has a broadband value that is only
the mean of bands.

### Clarity

| Metric | What it compares | Mostly for |
|---|---|---|
| `c50_db` | Energy in the first 50 ms with the energy after it, in dB | Speech, vocals |
| `c80_db` | Energy in the first 80 ms with the energy after it, in dB | Music |
| `d50_pct` | Energy in the first 50 ms as a share of all energy, in percent | Speech |

Higher is clearer. `clarity_source` is `measured` for an impulse response or for clarity in the file. If only the RT60
is known it is `estimated_from_rt60`, calculated for a perfectly even decay. A real room is rarely that even.

### Slap and flutter echoes

Only an impulse response shows echoes. Reflections 3 to 200 ms after the direct sound count if they stand out clearly
from the decay around them and are no more than 30 dB below the direct sound.

| Echo | When | Risk |
|---|---|---|
| Slap | A single clear reflection, 25 ms or later | `high` from -10 dB relative to the direct sound, `medium` from -20 dB, otherwise `low` |
| Flutter | At least three evenly spaced reflections, 4 to 70 ms apart | `high` with four or more and the loudest at -15 dB or above, otherwise `medium` |

Without one, the risk is `none`. For a flutter echo, `surface_distance_m` is the distance between the two facing
surfaces. For a slap echo it is the distance to the surface, if source and microphone are close together.

## Octave bands

An impulse response is split into octave bands at 63, 125, 250, 500, 1000, 2000, 4000 and 8000 Hz. The filter runs
backwards in time, so that its own ringing does not lengthen the decay. A band without a usable result has a `note`
instead of an RT60:

| `note` | Meaning |
|---|---|
| `no_decay` | No decay could be found in this band |
| `insufficient_decay` | Too little range above the noise |
| `shorter_than_filter_resolves` | The decay is too short for a filter this narrow (RT60 x bandwidth below 4) |

Bands too close to half the sample rate are in `skipped_bands`. The 8000 Hz band needs a sample rate above about
18.8 kHz.

`summary` has the mean RT60 of the low (63 to 250 Hz), mid (500 and 1000 Hz) and high (2000 to 8000 Hz) bands, and:

- `bass_ratio`: low divided by mid. Above 1.35 the bass rings on noticeably longer than the rest.
- `treble_ratio`: high divided by mid. Below 0.70 the treble dies away early.

## Targets per room type

| `--room-type` | Broadband RT60 | Lowest C50 | Lowest C80 | Lowest D50 | Surfaces assumed |
|---|---|---|---|---|---|
| `garage` (default) | 0.30 to 0.70 s | 2 dB | 5 dB | 61.3% | `drywall` |
| `living_room` | 0.30 to 0.60 s | 3 dB | 6 dB | 66.6% | `furnished` |
| `studio_control` | 0.20 to 0.35 s | 7 dB | 12 dB | 83.4% | `treated` |
| `home_theater` | 0.20 to 0.40 s | 6 dB | 10 dB | 79.9% | `furnished` |
| `workshop` | 0.40 to 0.90 s | 0 dB | 3 dB | 50% | `drywall` |

They are starting points, not a standard. Small rooms keep more bass and air absorbs treble, so each band has its own
limits, as a factor of the broadband ones:

| Band (Hz) | 63 | 125 | 250 | 500 | 1000 | 2000 | 4000 | 8000 |
|---|---|---|---|---|---|---|---|---|
| Lower limit x | 1 | 1 | 1 | 1 | 1 | 0.9 | 0.8 | 0.65 |
| Upper limit x | 1.5 | 1.3 | 1.1 | 1 | 1 | 1 | 1 | 1 |

A band is `within_target`, `too_live` or `too_dead`. `compliance_score` is the mean over the bands, from 0 to 100: a
band within its limits counts fully, one at twice its upper limit half. `compliant` is true only if the broadband RT60
and every band with an RT60 are within the target and no known clarity value is too low.

The room type is that of `--room-type`, otherwise the `room_type` in the file, otherwise `garage`.

## Estimate from the room dimensions

Without a measurement, `analyze` and `treatment` estimate the RT60 of every band from the volume `V`, the surface area
`S`, the mean absorption coefficient `a` and the absorption of the air `A_air`:

```text
Sabine:  RT60 = 0.161 * V / (S * a + A_air)
Eyring:  RT60 = 0.161 * V / (-S * ln(1 - a) + A_air)
```

The profile uses the Eyring value; both are in `room.bands`. They agree in a room that absorbs little. In a treated
room Sabine gives the longer time.

| `--surface` | Floor | Walls | Ceiling |
|---|---|---|---|
| `concrete` | Bare concrete | Bare concrete | Bare concrete |
| `drywall` | Bare concrete | Drywall | Drywall |
| `furnished` | Carpet | Furnished walls | Drywall |
| `treated` | Carpet | Treated | Treated |

The coefficients are rounded textbook values. Furniture, openings, vehicles and resonances are not included, so
**measure before you buy anything**.

## Treatment advice

`treatment` first names what is wrong (`diagnoses`), then what to change (`treatments`), the most serious first.

| Diagnosis | When |
|---|---|
| `reflective_liveliness` | The mean RT60 of the mid or high bands is above the target, or the broadband RT60 if no such band is known |
| `flutter_echo`, `slap_echo` | Found in the impulse response |
| `flutter_echo_risk` | Not measured: facing surfaces that both absorb little, in a room that is too live or only estimated. Needs the dimensions |
| `bass_overhang` | The mean low RT60 is more than 10% above the target, or `bass_ratio` is above 1.35 |
| `over_damped_highs` | The mean high RT60 is below the target, or `treble_ratio` is below 0.70 while the highs are not too live |
| `over_damped_room` | The broadband RT60 is below the target |
| `poor_speech_clarity` | C50 or D50 is too low |
| `muddy_music_clarity` | C80 is too low |

| Treatment | For | What |
|---|---|---|
| `bass_trap` | Bass overhang | Corner traps, 150 to 300 mm deep. With a reflective face if the treble is already dull |
| `broadband_absorption` | Too live, echoes, poor clarity | Panels of 100 to 150 mm at the first reflection points, with an air gap |
| `ceiling_cloud` | Too live, poor clarity | Panels of 100 to 150 mm above the area between speakers and listener |
| `diffusion` | Echoes, too live | Diffusers or uneven filled shelves on the rear wall. Left out if the room is shorter than 3 m |
| `restore_reflections` | Over-damped treble or room | Swap some thin absorption for wood slats or scatterers |

Thin foam does nothing in the bass and makes the treble duller. Below about 80 Hz only very deep or tuned (membrane)
traps work.

### Estimated effect

With the room dimensions, every treatment gets an `area_m2` and an `estimated_impact` with the RT60 before and after,
by Sabine and by Eyring, **each on top of the treatments before it**. The absorption the room has now is worked out
from the RT60 of the profile. The absorption of a product counts only as far as it exceeds that of the surface it
covers.

`estimated_result` is the effect of everything together. `bands_still_above_target_hz` lists the bands that need more or
deeper treatment. Without the dimensions, `area_m2`, `estimated_impact` and `estimated_result` are `null`.

These are statistical estimates for evenly spread sound, and in the bass of a small room only a rough guide. Treat in
steps and measure after each.

## Before and after

`compare` judges both files for the same room type: that of `--room-type`, otherwise that of the `--before` file. Only
bands with an RT60 in both files are compared, and at least one is needed.

| `verdict` | When |
|---|---|
| `improved` | At least one band came closer to its target and none moved away |
| `regressed` | The reverse |
| `mixed` | Some of each |
| `unchanged` | No band changed enough to matter |

A shorter RT60 is not always better: a band that drops below its lower limit is a step back. Notes say when the two
files are of a different kind or use a different RT60 metric, or when clarity was calculated and not measured. For a
fair comparison, keep the speaker, the microphone, the level and the method the same.

## Commands

| Action | What it does |
|---|---|
| `analyze` | The decay profile of a file, or an estimate from the room dimensions. Not both at once |
| `compare` | What changed between two files. Needs `--before` and `--after` |
| `treatment` | Diagnosis and treatment advice. Needs `--input`, the dimensions, or both |

| Option | Actions | Meaning |
|---|---|---|
| `--input PATH` | `analyze`, `treatment` | JSON file in one of the [forms below](#input-files), at most 32 MiB |
| `--before PATH`, `--after PATH` | `compare` | The same kinds of file. Both are required |
| `--length`, `--width`, `--height` | `analyze`, `treatment` | Room size, 1 to 50 m. Give all three or none |
| `--units m\|ft` | `analyze`, `treatment` | Unit of the dimensions given. Default: `m`. Results in JSON are always in metres |
| `--surface NAME` | `analyze`, `treatment` | `concrete`, `drywall`, `furnished` or `treated`. Needs the dimensions. Default: that of the room type |
| `--room-type NAME` | All | `garage`, `living_room`, `studio_control`, `home_theater` or `workshop` |
| `--json` | All | Print JSON, also for a refusal (but not for a usage error) |

If `treatment` gets both a file and the dimensions, the RT60 comes from the file. `--surface` then only decides which
facing surfaces may cause a flutter echo.

### Exit status

| Exit status | Codes | Meaning |
|---|---|---|
| 0 | | Success, whatever the verdict or the score |
| 1 | `file_unreadable`, `invalid_file` | An input file cannot be opened, is too large or is not JSON |
| 2 | `invalid_argument`, `invalid_profile`, `unknown_room_type`, `invalid_samples`, `silent_impulse`, `no_decay`, `insufficient_decay`, `no_common_bands` | A usage error, a refused value, or JSON without a usable decay |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`.

## Examples

### Analyze an impulse response

```sh
garage-audio decay analyze --input ./impulse.json
```

The start of the output, for a synthetic response recorded at 16 kHz:

```text
Decay profile from impulse response, judged as garage
RT60: 0.90 s (t30, r2 0.9999, 81 dB usable, high confidence), target 0.30 to 0.70 s: too live
EDT 0.88 s, T20 0.91 s, T30 0.90 s
Clarity: C50 1.5 dB, C80 4.6 dB, D50 59%
Bass ratio 0.99, treble ratio 0.98
```

### Analyze a band profile

```sh
garage-audio decay analyze --input ./bands.json --room-type workshop --json
```

### Estimate from the dimensions

```sh
garage-audio decay analyze --length 6 --width 4 --height 3
garage-audio decay analyze --units ft --length 20 --width 13 --height 9 --surface concrete
```

The first gives 2.14 s for an empty room with a concrete floor and drywall. Bare concrete everywhere gives 4.64 s in
the second.

### Get treatment advice

```sh
garage-audio decay treatment --input ./bands.json
garage-audio decay treatment --input ./bands.json --length 6 --width 4 --height 3
garage-audio decay treatment --length 6 --width 4 --height 3 --surface furnished --room-type home_theater
```

Part of the output of the second, for the [band profile below](#band-profile):

```text
  1. Corner bass traps, 150 to 300 mm, about 10.2 m2
     Estimated RT60 (Eyring): low 1.33 -> 0.78 s, mid 0.95 -> 0.51 s, high 0.68 -> 0.41 s
All together, broadband: 0.95 s -> 0.44 s (Eyring), 0.48 s (Sabine)
```

### Compare before and after

```sh
garage-audio decay analyze --input ./impulse-before.json --json > before.json
garage-audio decay analyze --input ./impulse-after.json --json > after.json
garage-audio decay compare --before before.json --after after.json
```

`compare` also takes the impulse responses themselves. A saved profile is smaller and quicker to read.

```text
Before and after, judged as garage: improved
RT60: 0.95 s -> 0.50 s (-0.45 s, -47%)
    125 Hz  1.40 s -> 0.85 s  -0.55 s (-39%)  too live -> within target
Target score, common bands: 79 -> 98 of 100
```

## Input files

### Impulse response

```json
{"room_type": "garage", "sample_rate_hz": 48000, "samples": [0.0, 0.02, 1.0, -0.41, 0.27]}
```

| Field | Value |
|---|---|
| `samples` | 1 to 1000000 finite numbers within +/-1e9, one channel. The scale does not matter. This example is far too short to analyze |
| `sample_rate_hz` | 8000 to 384000 |
| `room_type` | May be left out |

It must be an impulse response, for example from a sweep that has been deconvolved, not the recording of the sweep
itself. WAV files are not read.

### Band profile

```json
{
  "room_type": "garage",
  "broadband": {"rt60_s": 0.95, "c50_db": 1.2},
  "bands": {"63": 1.5, "125": 1.4, "250": 1.1, "500": 1.0, "1k": 0.9, "2000": 0.85, "4000": 0.7, "8000": 0.5}
}
```

| Field | Value |
|---|---|
| `bands` | One to eight of the octave bands. Keys such as `125`, `125 Hz` or `1k`. Also accepted: a list of objects, each with a `center_hz` |
| `broadband` | May be left out. Then it is the mean of the mid bands, or of all bands if there are none |
| `room_type` | May be left out |

A value is an RT60 in seconds, 0.02 to 30, or an object with any of these:

| Field | Value |
|---|---|
| `rt60_s`, `t30_s`, `t20_s`, `edt_s` | 0.02 to 30. Without `rt60_s`, the first of the others in this order is used |
| `c50_db`, `c80_db` | -400 to 400. If no clarity value is given, all three are calculated from the RT60 |
| `d50_pct` | 0 to 100 |
| `r_squared`, `dynamic_range_db` | 0 to 1, and 0 to 400 |
| `confidence` | `high`, `medium` or `low` |

The bands alone are enough too: `{"125": 0.8, "500": 0.6, "1000": 0.5}`.

### Saved profile

The output of `decay analyze --json` can be used as an input, with or without its `{"ok": true, "profile": ...}`
wrapper. Targets are worked out again, so another `--room-type` works. The echoes found are kept. The dimensions are
not: give them again to `treatment`.

## JSON output

`analyze` prints `{"ok": true, "profile": {...}}`, `treatment` prints `{"ok": true, "advice": {...}}` and `compare`
prints `{"ok": true, "comparison": {...}}`. Every inner object has `room_type`, `notes` and `safety_rule`.

| Object | Main fields |
|---|---|
| `profile` | `source`, `broadband`, `bands`, `skipped_bands`, `summary`, `target`, `echoes`, `room` |
| `advice` | `source`, `summary`, `broadband`, `target`, `diagnoses`, `treatments`, `estimated_result`, `dsp_cut_only_candidates`, `physical_treatment_required`, `max_recommended_eq_gain_db` |
| `comparison` | `verdict`, `broadband`, `bands`, `bass_ratio`, `treble_ratio`, `clarity`, `compliance` |

| Inside | Fields |
|---|---|
| `broadband`, each of `bands` in `profile` | `edt_s`, `t20_s`, `t30_s`, `rt60_s`, `rt60_metric`, `r_squared`, `dynamic_range_db`, `confidence`, `c50_db`, `c80_db`, `d50_pct`, `clarity_source`. Bands also have `center_hz` and `note`. From an impulse response also `r_squared_by_metric` and `curvature_pct` (not in a band without a result), and `onset_ms` for `broadband` |
| `summary` | `low_rt60_s`, `mid_rt60_s`, `high_rt60_s`, `bass_ratio`, `treble_ratio` |
| `target` | `room_type`, `rt60_min_s`, `rt60_max_s`, `c50_min_db`, `c80_min_db`, `d50_min_pct`, `bands`, `broadband_status`, `clarity_met`, `compliance_score`, `compliant`. Each of `bands` has `center_hz`, `rt60_min_s`, `rt60_max_s`, `rt60_s`, `status` and `credit` (0 to 1) |
| `echoes` | `slap_echo_risk`, `flutter_echo_risk`, `slap`, `flutter`, `reflections` (at most 20). `null` without an impulse response |
| `room` | `dimensions_m`, `volume_m3`, `surface_area_m2`, `surface`, `bands` (`center_hz`, `mean_absorption`, `sabine_rt60_s`, `eyring_rt60_s`). `null` unless estimated from the dimensions |
| Each of `diagnoses` | `id`, `severity`, `message`, `evidence` |
| Each of `treatments` | `priority`, `type`, `title`, `severity`, `addresses`, `thickness_mm`, `placement`, `detail`, `area_m2`, `estimated_impact` |
| `estimated_impact` | `sabine` and `eyring`, each with `low_rt60_s`, `mid_rt60_s`, `high_rt60_s` and `broadband_rt60_s`, and in each of those `before_s`, `after_s` and `change_s` |
| `estimated_result` | `before` and `after`, each with `sabine` and `eyring` as above but with one value per field; `bands` (`center_hz`, `before_rt60_s`, `sabine_rt60_s`, `eyring_rt60_s`); `bands_still_above_target_hz`; `note` |
| Each of `dsp_cut_only_candidates` | `band_hz`, `rt60_s`, `filter`, `max_gain_db`, `suggested_gain_db`, `likely_modes_hz`, `condition`, `limits` |
| Each of `physical_treatment_required` | `issue`, `detected`, `eq_can_fix`, `reason` |
| `broadband`, each of `bands` in `comparison` | `before_s`, `after_s`, `change_s`, `change_pct`. Bands also have `center_hz`, `status_before` and `status_after` |
| `clarity` | `c50_db`, `c80_db` and `d50_pct`, each with `before`, `after` and `change`, and `measured` |
| `compliance` | `score_before`, `score_after`, `score_change`, `compliant_before`, `compliant_after`, `bands_newly_compliant_hz`, `bands_regressed_hz`, `bands_closer_hz`, `bands_further_hz` |

`source` is `impulse_response`, `octave_band_map` or `room_estimate`.

## From Python

```python
from garage_audio import room_decay

profile = room_decay.analyze_decay(samples, 48000, room_type='garage')
given = room_decay.analyze_band_rt60({125: 1.4, 500: 1.0, 1000: 0.9})
estimate = room_decay.estimate_room_decay(6, 4, 3, surface='drywall')
advice = room_decay.recommend_treatments(profile, length_m=6, width_m=4, height_m=3)
change = room_decay.compare_decay_profiles(given, profile)
curve = room_decay.energy_decay_curve(samples, 48000)
```

Lengths are in metres. `energy_decay_curve` gives the Schroeder curve as points for a graph. From Python, `surface` may
also be one absorption coefficient from 0.001 to 0.99 for every surface and band. Refusals are `RoomDecayError`, a
`ValueError` with a `code`.

## Limitations

- **RT60 assumes evenly spread sound.** In a small room that does not hold in the bass, where a few modes ring, each for
  its own time. Below the [Schroeder frequency](room-acoustics.md#schroeder-frequency), read the values as a guide.
- One measurement is one position. Measure several and compare the same ones.
- An octave band is wide. It shows that the bass rings, not which mode does. See
  [room modes](room-acoustics.md#room-modes).
- The estimates use typical absorption values, not those of a product you can buy.
- Areas are practical starting points, not a design. Fix heavy panels to the structure and keep absorbers away from
  heaters and lamps.
