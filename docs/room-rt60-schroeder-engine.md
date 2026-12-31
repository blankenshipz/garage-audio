# Room RT60 and Schroeder engine

How long does sound hang in your garage, how close do you have to sit to hear the speaker instead of the room, and what does opening the roll-up door
change? This engine calculates it from the room size and the surfaces, in six octave bands from 125 Hz to 4 kHz. The code is in
`garage_audio/room_rt60_schroeder_engine.py` (standard library only).

It opens no audio device and no network connection, writes no file, plays nothing and applies nothing. **The results are calculated from textbook-style
absorption values, not measured.** For decay times from a recording, use [room decay](room-decay.md).

## Quickstart

Run the commands from the root of the checkout. Nothing has to be installed.

```console
$ python3 -m garage_audio.room_rt60_schroeder_engine presets
bare_two_car_door_closed       safe     two-car garage, concrete, drywall and block, steel door closed
bare_two_car_door_open         safe     the same garage with the roll-up door open
treated_workshop_mineral_wool  safe     workshop with treated walls under a hard ceiling, one car inside
small_single_car_concrete      safe     single-car garage, block walls, wood joists, nearfield bench
unsafe_invalid_absorption      REFUSED  a material that absorbs 120%, which is refused
unsafe_positive_eq_boost       REFUSED  a +3 dB shelf, which is refused
```

| Command | What it prints |
|---|---|
| `analyze` | RT60, Schroeder frequency, critical distance, bass ratio, flutter risk and treatment |
| `compare-door` | The same room with the door closed and open |
| `treatment` | How much 4 inch mineral wool a midband RT60 needs |
| `emit-yaml` | A cut-only CamillaDSP configuration |
| `presets` | The example rooms |

The first four need one of `--preset NAME`, `--input FILE` or `--all` (every safe preset). All take `--json`. The exit status is 0 when it is done, and 2 for a
refusal, unusable input or wrong arguments.

## Reading a report

```console
$ python3 -m garage_audio.room_rt60_schroeder_engine analyze --preset bare_two_car_door_closed
bare_two_car_door_closed: 6.1 x 6.1 x 2.7 m, 100.5 m3, door closed, model eyring
    Hz   Sabine  Eyring  Fitzroy    Dc m   D/R dB
   125    0.72    0.66     0.73    1.58     -4.0
   250    1.79    1.73     1.87    0.97     -8.2
   500    2.55    2.50     2.65    0.81     -9.8
  1000    2.71    2.66     2.99    0.78    -10.1
  2000    1.78    1.73     1.86    0.97     -8.2
  4000    1.36    1.32     1.34    1.11     -7.0
Midband RT60 2.58 s, Schroeder frequency 320 Hz
Critical distance 0.80 m with Q 5; D/R -9.9 dB at 2.5 m
Bass ratio 0.46: bright_harsh
Flutter risk: no. Fitzroy / Eyring 1.10, hardest pair floor and ceiling
Treatment: mineral_wool_4in on the ceiling (drywall_on_studs), target 0.45 s, now 2.58 s
  add 25.56 sabins (m2) = 27.05 m2 of panel; free on the face: 37.21 m2
  Fits on the face.
Calculated, not measured. No sound was played and no setting was applied.
```

- **Midband** is the mean of the 500 Hz and 1 kHz bands.
- **Dc** is the critical distance. **D/R** is the direct sound over the reverberant sound at your seat.
- **Bass ratio** is (RT60 at 125 Hz + 250 Hz) / (500 Hz + 1 kHz). Above 1.2 it is `boomy_bass`, below 0.9 `bright_harsh`, and `balanced` from 0.9 to 1.2. These
  thresholds are a judgement. A bare garage with drywall is usually bright: drywall on studs swallows bass, and nothing swallows the rest.
- **`-`** stands for a value that does not exist, such as the critical distance of a room without reverberation.

## Sabine, Eyring and Fitzroy in a concrete garage

V is the volume, S the total surface, A the sum of area times absorption, and 4mV the absorption of the air. The air counts at 2 kHz (m = 0.0019 per
metre) and 4 kHz (m = 0.0058), for about 20 °C and 50% humidity.

| Model | RT60 | Use it for |
|---|---|---|
| Sabine | 0.161 V / (A + 4mV) | Hard rooms. It is always the longest of the first two, and never reaches 0, even without walls |
| Eyring | 0.161 V / (−S ln(1 − ᾱ) + 4mV), with ᾱ = A / S without the air | The default. Also right when a large door is open |
| Fitzroy | Eyring for each pair of opposing faces, weighted with its share of S | Rooms with soft walls between a hard floor and a hard ceiling |

In a bare garage all three are close. They part when you treat the walls only:

```console
$ python3 -m garage_audio.room_rt60_schroeder_engine analyze --preset treated_workshop_mineral_wool
treated_workshop_mineral_wool: 7.3 x 6.1 x 2.7 m, 120.2 m3, door closed, model eyring
    Hz   Sabine  Eyring  Fitzroy    Dc m   D/R dB
   125    0.52    0.45     0.52    2.08      4.8
   250    0.55    0.48     1.05    2.01      4.5
   500    0.56    0.50     1.58    1.97      4.3
  1000    0.57    0.50     1.85    1.97      4.3
  2000    0.52    0.46     1.22    2.06      4.7
  4000    0.48    0.43     0.87    2.14      5.0
Midband RT60 0.50 s, Schroeder frequency 129 Hz
Critical distance 1.97 m with Q 5; D/R 4.3 dB at 1.2 m
Bass ratio 0.93: balanced
Flutter risk: yes. Fitzroy / Eyring 3.41, hardest pair floor and ceiling
Treatment: mineral_wool_4in on the ceiling (drywall_on_studs), target 0.45 s, now 0.50 s
  add 3.47 sabins (m2) = 3.67 m2 of panel; free on the face: 44.53 m2
  Fits on the face.
Calculated, not measured. No sound was played and no setting was applied.
```

Eyring spreads the absorption evenly over the room and reports a short decay. Sound that bounces between the concrete floor and the drywall ceiling hardly
meets the panels, and Fitzroy shows that. When the midband Fitzroy value is 1.5 times the Eyring value or more, the report says **flutter risk**: clap your
hands and listen for a metallic zing. The cure is absorption on one face of the hardest pair, mostly the ceiling. Fitzroy tends to overstate the decay of rooms
with scattering objects in them, so read the two values as a range.

Fitzroy is at or above Eyring as long as no pair of faces absorbs more than about 86% (1 − e⁻²). Beyond this, in a nearly dead room, it can fall below.

With `--model sabine` or `--model fitzroy`, all values that depend on RT60 use that model.

## The Schroeder frequency

f = 2000 · √(RT60 / V). Below it, single room modes stand out and a **narrow cut** can tame one. Above it, modes overlap and the response changes
every few centimetres, so a narrow filter is right for one microphone position only: use broad cuts and absorption there. Small and hard rooms have a high
Schroeder frequency; absorption lowers it. `emit-yaml` adds a note when a peaking cut with a Q above 3 lies above it.

[Room acoustics](room-acoustics.md) calculates the modes themselves.

## Critical distance and the workbench

Dc = 0.057 · √(Q · V / RT60). At this distance the direct and the reverberant sound are equally loud (D/R = 0 dB). At twice the distance the room is 6 dB
louder than the speaker.

Q is the directivity of the speaker: 1 radiates in all directions, 2 into a half space, and a typical two-way speaker has about 5 in the midband. Q
rises with the frequency, so with one value the bass rows look better than they are.

At a workbench you can use this: a speaker 1 m away is often near the critical distance even in a hard garage.

```console
$ python3 -m garage_audio.room_rt60_schroeder_engine analyze --preset small_single_car_concrete
small_single_car_concrete: 5.5 x 3 x 2.4 m, 39.6 m3, door closed, model eyring
    Hz   Sabine  Eyring  Fitzroy    Dc m   D/R dB
   125    0.74    0.70     0.71    0.96     -0.3
   250    1.11    1.06     1.19    0.78     -2.2
   500    1.21    1.17     1.21    0.74     -2.6
  1000    1.26    1.22     1.22    0.73     -2.8
  2000    1.06    1.02     1.03    0.80     -2.0
  4000    0.99    0.96     0.96    0.82     -1.7
Midband RT60 1.19 s, Schroeder frequency 347 Hz
Critical distance 0.73 m with Q 5; D/R -2.7 dB at 1 m
Bass ratio 0.74: bright_harsh
Flutter risk: no. Fitzroy / Eyring 1.02, hardest pair front and rear
Treatment: mineral_wool_4in on the ceiling (exposed_wood_joists), target 0.45 s, now 1.19 s
  add 7.73 sabins (m2) = 9.04 m2 of panel; free on the face: 16.50 m2
  Fits on the face.
Calculated, not measured. No sound was played and no setting was applied.
```

Moving closer is free and works at once. Check the bench reflection with the
[early reflection engine](early-reflection-comb-filter-engine.md).

## Door closed or open

An open door is the largest absorber that a garage has: sound that leaves does not come back, so its absorption is 1.0 in all bands.

```console
$ python3 -m garage_audio.room_rt60_schroeder_engine compare-door --preset bare_two_car_door_closed
bare_two_car_door_closed: 6.1 x 6.1 x 2.7 m, 100.5 m3, door compared, model eyring
    Hz   closed    open    drop   drop %   Dc closed   Dc open
   125     0.66    0.46    0.20     30.6        1.58      1.89
   250     1.73    0.83    0.91     52.4        0.97      1.41
   500     2.50    0.95    1.54     61.9        0.81      1.31
  1000     2.66    0.97    1.69     63.5        0.78      1.30
  2000     1.73    0.80    0.93     53.9        0.97      1.43
  4000     1.32    0.70    0.63     47.4        1.11      1.53
   mid     2.58    0.96    1.62     62.7        0.80      1.30
Opening 10.29 m2: critical distance x 1.64, D/R 4.3 dB better, Schroeder 320 -> 196 Hz
Calculated, not measured. No sound was played and no setting was applied.
```

The door helps least at 125 Hz, where the drywall already absorbs. An open door also lets the sound out to the neighbours, and lets the noise of the street in.
Tune the system in the state in which you listen, and keep two profiles if you use both.

## How much mineral wool

```console
$ python3 -m garage_audio.room_rt60_schroeder_engine treatment --preset bare_two_car_door_closed
bare_two_car_door_closed: 6.1 x 6.1 x 2.7 m, 100.5 m3, door closed, model eyring
Treatment: mineral_wool_4in on the ceiling (drywall_on_studs), target 0.45 s, now 2.58 s
  add 25.56 sabins (m2) = 27.05 m2 of panel; free on the face: 37.21 m2
  Fits on the face.
Calculated, not measured. No sound was played and no setting was applied.
```

A panel hides the surface behind it, so only the difference counts: `added sabins = panel area × (wool − covered material)`. The area is the
smallest that brings the midband of the chosen model to the target (`--target-rt60-s`, 0.45 s if not given). `--cover` chooses the face; the
panels replace its base material. A room at or below the target needs 0:

```console
$ python3 -m garage_audio.room_rt60_schroeder_engine treatment --preset treated_workshop_mineral_wool --target-rt60-s 0.6
treated_workshop_mineral_wool: 7.3 x 6.1 x 2.7 m, 120.2 m3, door closed, model eyring
Treatment: mineral_wool_4in on the ceiling (drywall_on_studs), target 0.60 s, now 0.50 s
  add 0.00 sabins (m2) = 0.00 m2 of panel; free on the face: 44.53 m2
  The room is at or below the target. Nothing has to be added.
Calculated, not measured. No sound was played and no setting was applied.
```

The result is `more_than_this_face` in JSON when the face is too small, and `not_reachable` when the model cannot reach the target from this face. The
second is common with Fitzroy, if you treat the wrong pair. Building plans are in the
[treatment guide](DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md).

## CamillaDSP configuration

```console
$ python3 -m garage_audio.room_rt60_schroeder_engine emit-yaml --preset bare_two_car_door_closed
# Room: bare_two_car_door_closed. Cut-only stereo, not applied. For CamillaDSP 2.1.
# EQ lowers the level of the sound. It does not shorten the decay: absorption does.
# Schroeder frequency 320 Hz: narrow modal cuts belong below it.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Stdin
    channels: 2
    format: S32LE
  playback:
    type: Stdout
    channels: 2
    format: S32LE
filters:
  reverb_cut_1:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 2000.0
      q: 0.5
      gain: -3.79
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [reverb_cut_1, output_limiter]
```

**EQ does not shorten the decay.** It makes the sound that feeds the reverberation quieter, and the direct sound with it. Without `eq` in the input, the engine
writes at most two broad shelves, each half of the excess and at most 4 dB:

- a low shelf at 250 Hz if the bass ratio is above 1.2, of 5 · log10(bass ratio) dB
- a high shelf at 2 kHz if the midband is above the target, of 5 · log10(RT60 / target) dB

Your own `eq` list replaces both. The limiter is always last. The text is returned only if [the DSP linter](dsp-linter.md) passes it without
a violation or a warning.

The devices are stdin and stdout, so nothing plays by accident. **The sample format depends on the version of CamillaDSP:** the default is written for
2.1 (`S32LE`). Version 4, which this project ships, spells it `S32_LE` and refuses the other one: use `--camilladsp 4.1`.

## Your own room

```json
{
  "name": "my_garage",
  "room": {"length_m": 6.0, "width_m": 5.5, "height_m": 2.6},
  "surfaces": {
    "front": {"material": "drywall_on_studs", "patches": [{"material": "mineral_wool_4in", "area_m2": 4.0}]},
    "rear": {"material": "drywall_on_studs"},
    "left": {"material": "painted_cinderblock"},
    "right": {"material": "plywood_shelves"},
    "floor": {"material": "bare_concrete", "patches": [{"material": "parked_vehicle_area", "area_m2": 8.0}]},
    "ceiling": {"material": "exposed_wood_joists"}
  },
  "materials": {"plywood_shelves": [0.28, 0.22, 0.17, 0.09, 0.10, 0.11]},
  "door": {"face": "rear", "width_m": 4.8, "height_m": 2.1, "material": "insulated_garage_door", "open": false},
  "speaker_q": 5.0,
  "listening_distance_m": 1.5,
  "treatment": {"target_rt60_s": 0.45, "cover": "ceiling"},
  "eq": [{"type": "peaking", "freq_hz": 48.0, "q": 4.0, "gain_db": -5.0}],
  "limiter_dbfs": -1.0
}
```

Save it as a file and give it to `--input`. Length runs from the front to the rear face, and width from left to right. A patch replaces that much of the base
material. Only `room`, all six `surfaces` and `listening_distance_m` are required.

## Absorption values

| Material | 125 | 250 | 500 | 1000 | 2000 | 4000 | Source |
|---|---|---|---|---|---|---|---|
| `bare_concrete` | 0.01 | 0.01 | 0.02 | 0.02 | 0.02 | 0.03 | Typical table value |
| `painted_cinderblock` | 0.10 | 0.05 | 0.06 | 0.07 | 0.09 | 0.08 | Typical table value |
| `drywall_on_studs` | 0.29 | 0.10 | 0.05 | 0.04 | 0.07 | 0.09 | Typical table value |
| `steel_garage_door` | 0.15 | 0.10 | 0.06 | 0.05 | 0.04 | 0.04 | Assumption: thin panel that resonates in the bass |
| `insulated_garage_door` | 0.25 | 0.15 | 0.08 | 0.06 | 0.05 | 0.05 | Assumption: heavier damped panel |
| `exposed_wood_joists` | 0.25 | 0.20 | 0.15 | 0.12 | 0.12 | 0.12 | Assumption: thin plywood decking, a little more for the joist cavities |
| `open_door_aperture` | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | By definition: what leaves does not return |
| `mineral_wool_2in` | 0.17 | 0.86 | 0.99 | 0.99 | 0.99 | 0.98 | Typical table value, limited to 0.99 |
| `mineral_wool_4in` | 0.84 | 0.99 | 0.99 | 0.99 | 0.99 | 0.97 | Typical table value, limited to 0.99 |
| `heavy_shop_curtain` | 0.14 | 0.35 | 0.55 | 0.72 | 0.70 | 0.65 | Typical table value |
| `parked_vehicle_area` | 0.20 | 0.15 | 0.12 | 0.10 | 0.10 | 0.10 | Assumption, per m² of floor under a closed car |

"Typical table value" means a rounded value of the kind that acoustics textbooks and manufacturers print, entered from general knowledge and not
copied from one laboratory report. Values for the same material differ between sources, most of all at 125 Hz, by a factor of two or more. Laboratory
values of mineral wool often exceed 1.0 because the edges absorb too; they are limited to 0.99 here. If you have the data sheet of your product, enter it under
`materials`.

## Safety bounds

A value outside is **refused with exit status 2 and never clamped**:

| Value | Allowed |
|---|---|
| Room dimensions | finite, 0.5 to 100 m |
| Absorption | 0.0 to 1.0 |
| Speaker Q | above 0 (0.1 to 100) |
| Listening distance | above 0 (0.01 to 100 m) |
| EQ gain | 0 dB or lower, down to −40 dB |
| Q of a shelf | 0.7071 or lower |
| Limiter | −12.0 to −0.1 dBFS |

Unknown materials, presets and fields, a door or patches larger than their wall, duplicate JSON keys, NaN and files above 64 KB are refused too. So is a room
in which nothing absorbs sound.

```console
$ python3 -m garage_audio.room_rt60_schroeder_engine emit-yaml --preset unsafe_positive_eq_boost
error: Refused: eq[0].gain_db: 3 dB is a boost; only cuts are allowed
```

```console
$ python3 -m garage_audio.room_rt60_schroeder_engine analyze --preset unsafe_invalid_absorption
error: materials.miracle_foam[500 Hz]: must be from 0 to 1
```

## Limits of the model

- RT60 formulas assume a diffuse field. Below the Schroeder frequency a garage does not have one, so the 125 Hz row, and often the 250 Hz row, is a
  rough guide.
- The room is a box. Shelves and tools scatter sound, which makes the decay more even than Fitzroy says. A car also takes away volume, which is not
  subtracted.
- An open door is an ideal opening. A wall or a car close in front of it sends sound back.
