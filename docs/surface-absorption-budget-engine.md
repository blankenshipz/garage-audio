# Surface absorption budget engine

How long does the garage ring in each octave, what do panels change, and what does that cost? This engine answers with
the Sabine and Eyring formulas in 6 octave bands (125 to 4000 Hz), checks the balance between bass and treble, and gives
the cost for each 100 ms less reverberation.

It is read-only. It uses only the Python standard library, writes no file, uses no network, plays no sound and never
applies a setting.

## Quick start

```sh
python3 -m garage_audio.surface_absorption_budget_engine --list-presets
python3 -m garage_audio.surface_absorption_budget_engine --preset bare_2car_concrete_garage_untreated
python3 -m garage_audio.surface_absorption_budget_engine --preset thin_foam_dead_treble_trap_warning --json
python3 -m garage_audio.surface_absorption_budget_engine --preset balanced_mineral_wool_and_traps_target --emit-yaml
python3 -m garage_audio.surface_absorption_budget_engine --input my-garage.json
```

Without `--preset` or `--input`, the room is `balanced_mineral_wool_and_traps_target`.

| Preset | What it shows |
| --- | --- |
| `bare_2car_concrete_garage_untreated` | Over 1.6 s in every band: `OVER_REVERBERANT_BAND` |
| `balanced_mineral_wool_and_traps_target` | Every band in the window, no flag |
| `thin_foam_dead_treble_trap_warning` | 54 m² of thin foam: dead treble, boomy bass, all three flags |
| `workshop_ceiling_cloud_roi_upgrade` | One ceiling cloud, about 1 s less midband RT60 |
| `unsafe_alpha_above_1` | Refused, exit status 2 |
| `unsafe_treatment_exceeds_room_area` | Refused, exit status 2 |

## Sabine and Eyring in a concrete garage

RT60 is the time in which the sound falls by 60 dB. With the volume V, the total surface S and the absorption
coefficient α of each surface:

```text
A         = sum of area x alpha            (sabins, m2)
alpha_bar = A / S
Sabine    = 0.161 x V / A
Eyring    = 0.161 x V / (-S x ln(1 - alpha_bar))
```

- In **bare concrete**, α is about 0.01 to 0.02. Nearly everything is reflected, and both formulas almost agree. In the
  bare preset they are 2.39 and 2.33 s at 1000 Hz.
- In a **treated room**, Sabine is too long. It would still give an RT60 above 0 for a room that absorbs everything. Eyring
  does not have this error, so all flags and costs here use Eyring.
- Eyring is always the shorter one. If they are far apart, the room is quite dry.

Both assume that sound arrives evenly from all directions. A garage has separate room modes at 125 Hz, and flutter echo
between bare parallel walls. The formulas show neither, so treat the result as a budget and measure before and after.

## Why 4-inch mineral wool and corner traps beat 1-inch foam

A porous absorber works where the air moves, and at a wall it does not. One inch of foam is a small part of the
wavelength at 125 Hz, which is 2.7 m. Four inches with an air gap, or a deep corner trap, reach much further out.

| Material | 125 | 250 | 500 | 1000 | 2000 | 4000 Hz |
| --- | --- | --- | --- | --- | --- | --- |
| `thin_1in_eggcrate_foam` | 0.08 | 0.13 | 0.30 | 0.68 | 0.92 | 0.96 |
| `mineral_wool_4in_airgap` | 0.82 | 0.96 | 0.98 | 0.98 | 0.98 | 0.98 |
| `corner_superchunk_bass_trap` | 0.90 | 0.97 | 0.98 | 0.98 | 0.98 | 0.98 |

This is what 54 m² of thin foam do to a concrete garage:

```sh
python3 -m garage_audio.surface_absorption_budget_engine --preset thin_foam_dead_treble_trap_warning
```

```text
Surface absorption budget: thin_foam_dead_treble_trap_warning
Room 6 x 6 x 2.7 m, V = 97.2 m3, S = 136.8 m2

           ------- before -------   ------- after --------
Band Hz    sabins  Sabine  Eyring   sabins  Sabine  Eyring  status
    125       9.1    1.71    1.65     12.9    1.21    1.15  above_window
    250       7.8    2.02    1.96     14.2    1.10    1.04  above_window
    500       6.9    2.26    2.21     22.3    0.70    0.64  in_window
   1000       6.5    2.39    2.33     42.2    0.37    0.31  below_window
   2000       6.1    2.57    2.52     54.7    0.29    0.22  below_window
   4000       6.1    2.57    2.52     56.8    0.28    0.21  below_window

Target window: 0.35 to 0.65 s (Eyring)
Flags: OVER_REVERBERANT_BAND, OVER_DAMPED_DEAD_TREBLE, BASS_TREBLE_TILT_IMBALANCE
Treatment: 54.0 m2, about 1620 USD
Midband RT60 reduction: 1793 ms
Cost per 100 ms: 90.36 USD
Recommendation: The treble is dead while the bass still booms. Replace part of the thin foam by 4-inch mineral wool with an air gap and by corner bass traps; do not add more thin foam. Measure the RT60 before and after.
Read-only: nothing was changed and no sound was played.
```

The treble is gone and the bass still rings for more than 1 s. The room sounds dull and boomy at once, and more foam
makes the difference larger. Now the same garage with 25 m² of thick treatment. Save this as `my-garage.json`:

```json
{
  "room": {"length_m": 6.0, "width_m": 6.0, "height_m": 2.7},
  "surfaces": [
    {"material": "bare_concrete", "area_m2": 90.4},
    {"material": "exposed_joist_ceiling", "area_m2": 36.0},
    {"material": "bare_steel_door", "area_m2": 10.4}
  ],
  "treatments": [
    {"material": "mineral_wool_4in_airgap", "area_m2": 17.0, "covers": "bare_concrete"},
    {"material": "corner_superchunk_bass_trap", "area_m2": 8.0, "covers": "bare_concrete"}
  ]
}
```

```sh
python3 -m garage_audio.surface_absorption_budget_engine --input my-garage.json
```

```text
Surface absorption budget: own room
Room 6 x 6 x 2.7 m, V = 97.2 m3, S = 136.8 m2

           ------- before -------   ------- after --------
Band Hz    sabins  Sabine  Eyring   sabins  Sabine  Eyring  status
    125       9.1    1.71    1.65     30.0    0.52    0.46  in_window
    250       7.8    2.02    1.96     31.6    0.50    0.44  in_window
    500       6.9    2.26    2.21     31.0    0.50    0.44  in_window
   1000       6.5    2.39    2.33     30.5    0.51    0.45  in_window
   2000       6.1    2.57    2.52     30.1    0.52    0.46  in_window
   4000       6.1    2.57    2.52     30.1    0.52    0.46  in_window

Target window: 0.35 to 0.65 s (Eyring)
Flags: none
Treatment: 25.0 m2, about 2514 USD
Midband RT60 reduction: 1821 ms
Cost per 100 ms: 138.07 USD
Recommendation: Every band is in the window. No more absorption is needed. Measure the RT60 before and after.
Read-only: nothing was changed and no sound was played.
```

Less than half of the area gives an even decay in all bands. It costs more, but it solves the problem.

## Cost per 100 ms

```text
midband RT60     = mean of the Eyring RT60 at 500 and 1000 Hz
reduction        = midband before - midband after   (ms)
cost per 100 ms  = cost / (reduction / 100)
```

```sh
python3 -m garage_audio.surface_absorption_budget_engine --preset workshop_ceiling_cloud_roi_upgrade
```

```text
Surface absorption budget: workshop_ceiling_cloud_roi_upgrade
Room 7 x 6 x 3 m, V = 126.0 m3, S = 162.0 m2

           ------- before -------   ------- after --------
Band Hz    sabins  Sabine  Eyring   sabins  Sabine  Eyring  status
    125      29.5    0.69    0.62     32.2    0.63    0.56  in_window
    250      16.5    1.23    1.17     27.8    0.73    0.66  above_window
    500      12.0    1.69    1.63     26.6    0.76    0.70  above_window
   1000      10.4    1.96    1.89     25.7    0.79    0.73  above_window
   2000      11.4    1.78    1.71     26.9    0.75    0.69  above_window
   4000      12.6    1.61    1.55     28.0    0.72    0.66  above_window

Target window: 0.35 to 0.65 s (Eyring)
Flags: none
Treatment: 18.0 m2, about 1710 USD
Midband RT60 reduction: 1049 ms
Cost per 100 ms: 163.03 USD
Recommendation: Close to the window. A few more m2 of broadband absorption are enough. Measure the RT60 before and after.
Read-only: nothing was changed and no sound was played.
```

- **Compare plans for the same room only.** The first panels in a bare room take off the most time, and each further one
  less. A low cost in a bare garage does not carry over to a treated one.
- **Read the flags first.** The thin foam above has a lower cost per 100 ms than this cloud, and is still the wrong
  purchase. The midband figure does not see the bass.
- **`null` or `n/a`** means that there is no treatment, or that it does not shorten the midband RT60.
- Stop in the window. A shorter RT60 is not better below 0.35 s.

The costs are rough estimates for material, frame and fabric, without labor. Set `cost_per_m2` to your own price.

## Flags

| Flag | Condition, Eyring RT60 after treatment |
| --- | --- |
| `OVER_REVERBERANT_BAND` | Any band above 0.75 s |
| `OVER_DAMPED_DEAD_TREBLE` | 2000 and 4000 Hz both below 0.25 s, 125 and 250 Hz both above 0.80 s |
| `BASS_TREBLE_TILT_IMBALANCE` | RT60 at 125 Hz / RT60 at 2000 Hz above 2.2 |

The target window is 0.35 to 0.65 s. Each band has a `status`: `below_window`, `in_window` or `above_window`. A band
between 0.65 and 0.75 s is above the window, but has no flag. Without treatments, the untreated room is judged.

## Materials

15 materials: 8 base surfaces and 7 treatments.

- Base surfaces: `bare_concrete`, `epoxy_concrete`, `painted_drywall`, `bare_steel_door`, `insulated_garage_door`,
  `glass_window`, `wood_shelving`, `exposed_joist_ceiling`.
- Treatments, with USD per m²: `rubber_gym_mat` 22, `mineral_wool_2in_panel` 45, `mineral_wool_4in_panel` 75,
  `mineral_wool_4in_airgap` 82, `corner_superchunk_bass_trap` 140, `acoustic_ceiling_cloud` 95,
  `thin_1in_eggcrate_foam` 30.

The coefficients are typical planning values, not data of a product. Laboratories report 1.0 and more for thick panels,
because sound bends around the edges of the sample. Neither formula works with that, so the library stays below 1. Cap
your own values at 0.98 or so.

## Your own room

| Field | Meaning |
| --- | --- |
| `room` | `length_m`, `width_m`, `height_m`. Needed, each from 0.1 to 100 |
| `surfaces` | List of `material`, `area_m2`. Must add up to S within 0.5 %, and is scaled to exactly S |
| `treatments` | List of `material`, `area_m2`, and optionally `covers` and `cost_per_m2` |
| `custom_materials` | Name to `alpha` (6 numbers) and optionally `cost_per_m2` (otherwise 0) |
| `camilladsp_gain_db` | Trim of the YAML, -40 to 0. Default 0 |
| `shelf_q` | 0.1 to 0.7071. Default 0.7 |
| `limiter_dbfs` | -12.0 to -0.1. Default -1.0 |
| `allow_thin_foam_only` | Only `false` is accepted |

Without `surfaces`, the floor is `bare_concrete`, the ceiling `exposed_joist_ceiling`, the garage door
`insulated_garage_door` (10.4 m², at most 70 % of one wall), and all other walls are `painted_drywall`.

A treatment replaces the surface that it covers, so the total area stays S. `covers` names that surface, and the treatment
must fit on it. Without `covers`, it takes the largest base surface, and then the next largest. In many garages this is
the floor or the walls, so name it.

## JSON output

`--json` prints one object. Its main keys are `preset`, `room`, `bands_hz`, `before`, `after`, `flags_before`, `flags`,
`target_window_s`, `treatment_area_m2`, `estimated_cost_usd`, `midband_rt60_reduction_ms`, `cost_per_100ms_usd`,
`recommendation`, `camilladsp` and `read_only`. `before` and `after` have one entry per band, such as `"125"`, with
`sabins`, `alpha_bar`, `sabine_rt60_s`, `eyring_rt60_s` and `status`. An infinite RT60, in a room without any absorption,
is `null`.

## CamillaDSP YAML

```sh
python3 -m garage_audio.surface_absorption_budget_engine --preset balanced_mineral_wool_and_traps_target --emit-yaml
```

```yaml
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:Loopback,1"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:0"
    format: S32_LE
filters:
  trim:
    type: Gain
    parameters:
      gain: 0.0
  glare_shelf:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 3000.0
      gain: 0.0
      q: 0.7
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0]
    names: [trim, glare_shelf, output_limiter]
  - type: Filter
    channels: [1]
    names: [trim, glare_shelf, output_limiter]
```

The shelf only cuts: 3 dB for each second that the treble RT60 is above 0.65 s, at most 4 dB. The bare concrete preset
gets -4.0 dB, the balanced one 0 dB. It takes the glare off a bright room, but no equalizer shortens the RT60. Only
absorption does. Every configuration is read back and must pass the [DSP linter](dsp-linter.md) without a violation or
warning. Set the device names and check with `camilladsp --check` before use.

## Safety bounds and exit codes

| Exit status | Meaning |
| --- | --- |
| 0 | The room was audited, also if it has flags |
| 2 | Refused or invalid |

A refusal is one JSON object, on stdout with `--json` and otherwise on stderr:

```sh
python3 -m garage_audio.surface_absorption_budget_engine --preset unsafe_alpha_above_1 --json
```

```json
{
  "schema_version": 1,
  "kind": "surface_absorption_budget",
  "refused": true,
  "exit_code": 2,
  "error": {
    "code": "alpha_out_of_range",
    "message": "uncapped_lab_panel: alpha at 500 Hz: must be at least 0 and below 1"
  },
  "read_only": true
}
```

| Code | Refused |
| --- | --- |
| `invalid_room` | A dimension of 0 or less, or outside 0.1 to 100 m |
| `alpha_out_of_range` | α below 0, or 1 and more |
| `negative_area`, `negative_cost` | An area or cost below 0 |
| `treatment_area_exceeds_room` | More treatment than S |
| `covered_area_too_small` | More treatment than the surface in `covers` |
| `surface_area_mismatch` | Surfaces that do not add up to S |
| `thin_foam_only_refused` | `allow_thin_foam_only` is true |
| `unknown_material`, `not_a_treatment` | A name not in the library, or a base surface as a treatment |
| `gain_boost_refused` | A CamillaDSP gain above 0 dB |
| `shelf_q_out_of_range` | A shelf Q above 0.7071 or below 0.1 |
| `limiter_out_of_range` | A limiter outside -12.0 to -0.1 dBFS |
| `unknown_field`, `unknown_preset`, `invalid_input`, `invalid_arguments` | Everything else that is malformed |
| `unsafe_config` | A configuration that does not pass the DSP linter |

Mineral wool needs a breathable fabric cover, and gloves and a mask while cutting. Keep all panels, and foam above all,
away from heaters, sparks and welding. Fix ceiling clouds to the joists, never to drywall alone.

## See also

- [Bass trap advisor](bass-trap-advisor.md): depth and tuning of a single trap
- [Treatment planner](treatment-planner.md)
- [DIY garage acoustic treatment guide](DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md)
- [Measurement workflow](measurement-workflow.md)
