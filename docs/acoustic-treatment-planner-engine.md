# Garage acoustic treatment planner

A garage with a concrete floor and drywall rings for seconds. This guide shows what to hang, how much of it and where, and
the engine behind it does the arithmetic: reverberation time (RT60) before and after in six octave bands, the flutter echo,
the first-reflection points and a CamillaDSP configuration that only cuts.

The code is `garage_audio/acoustic_treatment_planner_engine.py`. It needs Python 3 and nothing else. It is read-only: it
opens no audio device and no network connection, plays nothing and changes no setting. It calculates from the values you
type in and measures nothing.

## Quick start

Run these from the top folder of the repository:

<!-- exit 0 -->
```sh
python3 -m garage_audio.acoustic_treatment_planner_engine --list-presets
```

```text
bare_two_car_concrete_echo_chamber        Two-car garage, bare concrete and drywall, no treatment: an echo chamber.
treated_mineral_wool_4in_airgap_balanced  The same garage with 30 panels of 4 in wool on a 4 in gap, and 4 corner traps.
thin_foam_hf_overdamped_boomy_trap        One-car garage with 32 panels of 1 in foam: dull treble, and the bass still booms.
one_car_workshop_plywood_moderate         One-car workshop with plywood walls, 8 panels of 4 in wool and 2 corner traps.
unsafe_boost_overdamped_treble            Asks for a treble boost to bring back what foam absorbed. Refused.
unsafe_panels_exceed_surface_area         More panel area than 80 % of all surfaces of the room. Refused.
```

The last two show what is refused. `--json` prints JSON, and `--emit-yaml` prints only the CamillaDSP configuration.

The bare garage:

<!-- exit 0 -->
```sh
python3 -m garage_audio.acoustic_treatment_planner_engine --preset bare_two_car_concrete_echo_chamber
```

```text
bare_two_car_concrete_echo_chamber: warn
  Room       6.1 x 6.1 x 2.6 m, 96.7 m3, 137.9 m2 of surface
  Materials  floor bare_concrete, walls painted_drywall, ceiling painted_drywall
  Treatment  0 x mineral_wool_4in, 0 corner traps, 0.0 m2
  RT60 (s)       125    250    500   1000   2000   4000 Hz
  Eyring before   1.44   1.79   2.73   4.08   4.08   5.59
  Eyring after    1.44   1.79   2.73   4.08   4.08   5.59
  Sabine before   1.49   1.85   2.79   4.14   4.14   5.65
  Sabine after    1.49   1.85   2.79   4.14   4.14   5.65
  Mid-band   3.63 s before, 3.63 s after (Eyring); target 0.45 s
  Bass tilt  0.40
  To target  37 more panels
  Depth      panel 10.2 cm, quarter wave at 844 Hz; corner trap 211 Hz
  Flutter    28.1 Hz, one echo every 35.6 ms
  Mirror     left wall: 1.64 m from the end wall at the speaker
  Mirror     right wall: 2.24 m from the end wall at the speaker
  Glare trim Highshelf -3.00 dB at 4000 Hz, Q 0.7071
  Protection high-pass 20 Hz, limiter -1 dBFS
  [BARE_GARAGE_EXCESSIVE_REVERB_WARN]
  [PARALLEL_WALL_FLUTTER_ECHO_RISK]
  [NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED]
  Note: The side walls are hard and parallel. Put a panel at each first-reflection point.
  Note: 37 more panels of this type would reach the target at 500 to 1000 Hz.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

3.6 seconds in the mid-band is an echo chamber: speech smears, and every cymbal hangs in the air. The bass rings for a
shorter time than the treble, because drywall flexes and absorbs some of it.

## Why 1-inch foam makes a room muddy

A porous absorber works where the air moves, and at a wall the air stands still. It moves most a quarter of a wavelength
away. So an absorber works well down to about the frequency whose quarter wave equals its depth, and gets weak below:

```text
f = c / (4 x depth)        c = 343 m/s, depth = panel plus the air gap behind it
```

| Treatment | Depth | Quarter wave | Absorption at 125 Hz | at 250 Hz | at 1 kHz |
|---|---|---|---|---|---|
| `thin_foam_1in` | 2.5 cm | 3376 Hz | 0.08 | 0.15 | 0.65 |
| `mineral_wool_2in` | 5.1 cm | 1688 Hz | 0.15 | 0.45 | 0.95 |
| `mineral_wool_4in` | 10.2 cm | 844 Hz | 0.35 | 0.75 | 1 |
| `mineral_wool_4in_airgap` | 20.3 cm | 422 Hz | 0.6 | 0.95 | 1 |
| corner trap | 40.6 cm | 211 Hz | 0.65 | 0.9 | 1 |

Foam of 1 inch takes the treble and leaves the bass. Cover the walls with it and the room is dull and boomy together:

<!-- exit 0 -->
```sh
python3 -m garage_audio.acoustic_treatment_planner_engine --preset thin_foam_hf_overdamped_boomy_trap
```

```text
thin_foam_hf_overdamped_boomy_trap: warn
  Room       6.1 x 3.6 x 2.5 m, 54.9 m3, 92.4 m2 of surface
  Materials  floor bare_concrete, walls painted_drywall, ceiling painted_drywall
  Treatment  32 x thin_foam_1in, 0 corner traps, 23.8 m2
  RT60 (s)       125    250    500   1000   2000   4000 Hz
  Eyring before   1.17   1.46   2.25   3.41   3.41   4.73
  Eyring after    1.17   1.13   0.76   0.46   0.33   0.32
  Sabine before   1.22   1.51   2.29   3.46   3.46   4.78
  Sabine after    1.22   1.18   0.80   0.51   0.38   0.37
  Mid-band   3.02 s before, 0.52 s after (Eyring); target 0.45 s
  Bass tilt  2.26
  To target  11 more panels
  Depth      panel 2.5 cm, quarter wave at 3376 Hz; corner trap 211 Hz
  Flutter    47.6 Hz, one echo every 21.0 ms
  Glare trim released, 0 dB
  Protection high-pass 20 Hz, limiter -1 dBFS
  [RT60_IN_TARGET_RANGE]
  [THIN_FOAM_HF_OVERDAMPING_WARN]
  [NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED]
  Note: The bass rings 2.26 times as long as the mids. Use thick panels with an air gap and corner traps, not more thin absorption.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The mid-band is on target, so one number would call this room good. But the bass rings more than twice as long as the
mids. The flag appears for any thin foam, and for any room with a bass-to-mid ratio above 1.75.

## What works: 4 inches of mineral wool, an air gap, and corner traps

- **Panels**: 4 inches of mineral wool in a frame with cloth. The air gap costs nothing: 4 inches of it double the depth, and
  halve the quarter-wave frequency from 844 to 422 Hz.
- **Corner traps**: thick wool straddling a corner. All room modes have their pressure maximum there, and the deep
  triangle of air behind the panel is free depth. The engine assumes 0.41 m in total.
- **Order**: first the reflection points on both side walls, then the corners, then the rest spread over the walls.

Wear gloves, goggles and a dust mask for mineral wool, and wrap it. Keep all treatment away from heaters, flames,
welding and hot lamps, and keep doors and electrical panels free.

<!-- exit 0 -->
```sh
python3 -m garage_audio.acoustic_treatment_planner_engine --preset treated_mineral_wool_4in_airgap_balanced
```

```text
treated_mineral_wool_4in_airgap_balanced: pass
  Room       6.1 x 6.1 x 2.6 m, 96.7 m3, 137.9 m2 of surface
  Materials  floor bare_concrete, walls painted_drywall, ceiling painted_drywall
  Treatment  30 x mineral_wool_4in_airgap, 4 corner traps, 25.3 m2
  RT60 (s)       125    250    500   1000   2000   4000 Hz
  Eyring before   1.44   1.79   2.73   4.08   4.08   5.59
  Eyring after    0.61   0.46   0.47   0.49   0.49   0.51
  Sabine before   1.49   1.85   2.79   4.14   4.14   5.65
  Sabine after    0.67   0.51   0.53   0.55   0.55   0.57
  Mid-band   3.63 s before, 0.48 s after (Eyring); target 0.45 s
  Bass tilt  1.27
  To target  3 more panels
  Depth      panel 20.3 cm, quarter wave at 422 Hz; corner trap 211 Hz
  Flutter    28.1 Hz, one echo every 35.6 ms
  Mirror     left wall: 1.64 m from the end wall at the speaker
  Mirror     right wall: 2.24 m from the end wall at the speaker
  Glare trim released, 0 dB
  Protection high-pass 20 Hz, limiter -1 dBFS
  [RT60_IN_TARGET_RANGE]
  [NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED]
  Note: 3 more panels of this type would reach the target at 500 to 1000 Hz.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Thirty panels are many: 22 m2 for a two-car garage. That is what a bare concrete box needs for 0.5 s. Insulation left open
between the rafters does much of the work at once: try `--ceiling-material open_rafters_insulation` with fewer panels, and
watch the bass ratio.

The presets side by side, RT60 after treatment in seconds (Eyring):

| Preset | 125 Hz | 250 Hz | 500 Hz | 1 kHz | 2 kHz | 4 kHz | Mid-band | Bass ratio | Glare trim |
|---|---|---|---|---|---|---|---|---|---|
| `bare_two_car_concrete_echo_chamber` | 1.44 | 1.79 | 2.73 | 4.08 | 4.08 | 5.59 | 3.63 | 0.40 | -3 dB |
| `treated_mineral_wool_4in_airgap_balanced` | 0.61 | 0.46 | 0.47 | 0.49 | 0.49 | 0.51 | 0.48 | 1.27 | 0 dB |
| `thin_foam_hf_overdamped_boomy_trap` | 1.17 | 1.13 | 0.76 | 0.46 | 0.33 | 0.32 | 0.52 | 2.26 | 0 dB |
| `one_car_workshop_plywood_moderate` | 0.47 | 0.47 | 0.50 | 0.67 | 0.64 | 0.63 | 0.60 | 0.78 | 0 dB |

## Find the first-reflection points with a tape measure

The first reflection leaves the speaker, hits a side wall and reaches your ear a few milliseconds late. A panel at that
point does more than one anywhere else.

1. Measure `x` from the left side wall across the width, and `y` along the length, for one speaker and for your head.
2. `d_spk` and `d_lst` are the distances of both to the side wall in question. For the left wall they are the `x` values, for
   the right wall the width minus `x`.
3. The point on that wall is at:

   ```text
   y_mirror = y_spk + (y_lst - y_spk) x d_spk / (d_spk + d_lst)
   ```

4. Measure it from the end wall next to the speaker, mark it at ear height, and center a panel on it.

For a check, sit down while a helper slides a mirror along the wall. Where you see the speaker is the point.

<!-- exit 0 -->
```sh
python3 -m garage_audio.acoustic_treatment_planner_engine --length-m 6 --width-m 5 --height-m 2.5 --broadband-panel-count 2 \
  --speaker-x-m 1.5 --speaker-y-m 1 --listener-x-m 2.5 --listener-y-m 3
```

```text
custom: warn
  Room       6 x 5 x 2.5 m, 75.0 m3, 115.0 m2 of surface
  Materials  floor bare_concrete, walls painted_drywall, ceiling painted_drywall
  Treatment  2 x mineral_wool_4in, 0 corner traps, 1.5 m2
  RT60 (s)       125    250    500   1000   2000   4000 Hz
  Eyring before   1.32   1.65   2.52   3.78   3.78   5.20
  Eyring after    1.26   1.44   1.92   2.58   2.58   3.16
  Sabine before   1.37   1.70   2.57   3.83   3.83   5.25
  Sabine after    1.32   1.49   1.98   2.63   2.63   3.21
  Mid-band   3.36 s before, 2.36 s after (Eyring); target 0.45 s
  Bass tilt  0.54
  To target  27 more panels
  Depth      panel 10.2 cm, quarter wave at 844 Hz; corner trap 211 Hz
  Flutter    34.3 Hz, one echo every 29.2 ms
  Mirror     left wall: 1.75 m from the end wall at the speaker
  Mirror     right wall: 2.17 m from the end wall at the speaker
  Glare trim Highshelf -3.00 dB at 4000 Hz, Q 0.7071
  Protection high-pass 20 Hz, limiter -1 dBFS
  [BARE_GARAGE_EXCESSIVE_REVERB_WARN]
  [NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED]
  Note: 27 more panels of this type would reach the target at 500 to 1000 Hz.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

This is for one speaker. Run it again with the `x` of the other one. The ceiling has a reflection point as well, which is
not calculated here; the [early reflection guide](early-reflection-comb-filter-engine.md) covers all surfaces.

## Flutter echo between parallel walls

Clap once between two bare walls and you hear a metallic zing: the clap runs back and forth. It returns every
`2 x width / c`, so 35.6 ms and 28.1 times per second for walls 6.1 m apart. An equalizer cannot remove it, as it is a
matter of time and not of level. Absorption on one of the walls does.

The engine reports a risk if the walls absorb less than 0.15 at 1 kHz and fewer than two panels are planned. All three wall
materials here are that hard. It assumes that the first two panels go to the side walls.

## Why only a cut goes with it

Above a mid-band RT60 of 0.65 s the configuration has one Highshelf at 4 kHz with a Q of 0.7071. It takes 1 dB just above
0.65 s and 2 dB more per further second, at most 3 dB. This makes a live room less harsh; it does not shorten the echo. At
0.65 s or less it is released, and the filter is not in the configuration. From 0.55 to 0.65 s there is no trim either.

There is never a treble boost. If foam has made the room dull, the reflected treble is gone and the direct sound is still
right. A boost makes the direct sound too bright, and sends more power to the tweeters, which have the least to spare.
Take foam down instead.

<!-- exit 2 -->
```sh
python3 -m garage_audio.acoustic_treatment_planner_engine --preset unsafe_boost_overdamped_treble
```

```text
error: boost_overdamped_treble: refused; a treble boost cannot undo absorption, and it overloads tweeters. Replace thin foam with thick panels instead. This engine only cuts.
```

## Emit the configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.acoustic_treatment_planner_engine --preset bare_two_car_concrete_echo_chamber --emit-yaml
```

```text
# Cut-only companion of an acoustic treatment: bare_two_car_concrete_echo_chamber
# Channels: 0 left, 1 right, full range
# Replace both device names, and set the format and channel counts of your interface.
# Never boost the treble, and never remove the limiter or the subsonic high-pass.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  subsonic_highpass: {"type": "Biquad", "parameters": {"type": "Highpass", "freq": 20.0, "q": 0.7071}}
  glare_trim: {"type": "Biquad", "parameters": {"type": "Highshelf", "freq": 4000.0, "q": 0.7071, "gain": -3.0}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["subsonic_highpass", "glare_trim", "limiter"]}
```

The high-pass protects against subsonic content and the limiter is last. The engine reads the text back and checks it with
the [DSP linter](../garage_audio/dsp_linter.py); it prints nothing that has a violation or a warning.

Set the device names to yours and run `camilladsp --check` on the file. It is for full-range speakers: an active crossover
needs its own filters. Start at a low volume. Emit it again after every change of the treatment, so that the trim goes when
the echo does.

## The model and its limits

- `Sabine = 0.161 V / A` and `Eyring = 0.161 V / (-S ln(1 - A/S))`, with the volume V, the surface S and the absorption A.
  Eyring is always the shorter one, and the better one for a treated room. All flags, the bass ratio, the trim and the
  number of further panels use it. The JSON has both.
- The mid-band is the mean of 500, 1000 and 2000 Hz. The number of further panels compares 500 and 1000 Hz, so it can
  still ask for panels in a room that is already within the 15 % margin of the target.
- A panel replaces the wall behind it. The absorption is never taken below that of the bare room, a coefficient above 1
  counts as 1, and the mean absorption counts as at most 0.99.
- Both formulas assume sound from all directions. In a garage that is wrong in the bass, where single modes rule: take
  the 125 Hz column as a hint. Cars, shelves and people absorb too and are not counted. Measure before and after.

Absorption coefficients, typical published values and not those of one product:

| Material | 125 | 250 | 500 | 1000 | 2000 | 4000 Hz |
|---|---|---|---|---|---|---|
| `bare_concrete` | 0.01 | 0.01 | 0.015 | 0.02 | 0.02 | 0.02 |
| `epoxy_concrete` | 0.01 | 0.01 | 0.01 | 0.02 | 0.02 | 0.02 |
| `rubber_mat_tiles` | 0.04 | 0.04 | 0.08 | 0.12 | 0.1 | 0.1 |
| `painted_drywall` | 0.1 | 0.08 | 0.05 | 0.03 | 0.03 | 0.02 |
| `cinderblock` | 0.1 | 0.05 | 0.06 | 0.07 | 0.09 | 0.08 |
| `plywood_osb` | 0.28 | 0.22 | 0.17 | 0.09 | 0.1 | 0.11 |
| `open_rafters_insulation` | 0.25 | 0.55 | 0.8 | 0.9 | 0.9 | 0.85 |
| `thin_foam_1in` | 0.08 | 0.15 | 0.35 | 0.65 | 0.9 | 0.95 |
| `mineral_wool_2in` | 0.15 | 0.45 | 0.8 | 0.95 | 1 | 1 |
| `mineral_wool_4in` | 0.35 | 0.75 | 1 | 1 | 1 | 1 |
| `mineral_wool_4in_airgap` | 0.6 | 0.95 | 1.05 | 1 | 1 | 1 |
| corner trap | 0.65 | 0.9 | 1 | 1 | 1 | 1 |

`painted_drywall` is for walls and ceilings, and `cinderblock` is painted. For panels made of a known material see the
[treatment planner](treatment-planner.md), which calculates the absorption from the flow resistivity.

## Safety bounds

These are refused with exit status 2 and a message on stderr, and with `--json` also an error object on stdout:

| Setting | Allowed | Default |
|---|---|---|
| `boost_overdamped_treble` | never | off |
| `length_m`, `width_m`, `height_m` | 1.5 to 50 m | none, required without a preset |
| `target_rt60_s` | 0.15 to 2.0 s | 0.45 |
| `broadband_panel_count`, `corner_bass_trap_count` | whole numbers from 0 to 100000 | 0 |
| `panel_area_m2`, `trap_area_m2` | 0.01 to 10 m2 | 0.743 (2 x 4 ft) |
| all treatment together | at most 80 % of the surface of the room | |
| `speaker_x_m`, `listener_x_m` | above 0 and below the width, not on a side wall | none |
| `speaker_y_m`, `listener_y_m` | 0 to the length | none |
| `limiter_db` | -12.0 to -0.1 dBFS | -1.0 |

Give all four positions or none. Values that are not finite numbers, unknown materials, unknown fields and unknown presets
are refused too.

<!-- exit 2 -->
```sh
python3 -m garage_audio.acoustic_treatment_planner_engine --preset unsafe_panels_exceed_surface_area
```

```text
error: broadband_panel_count, corner_bass_trap_count: 89.2 m2 of treatment is above 80 % of the surfaces of the room (73.0 m2)
```

An option given together with `--preset` replaces that value of the preset.

## Flags

| Flag | Meaning |
|---|---|
| `RT60_IN_TARGET_RANGE` | Treated mid-band from 0.25 s to 1.15 times the target |
| `BARE_GARAGE_EXCESSIVE_REVERB_WARN` | Treated mid-band above 0.75 s |
| `THIN_FOAM_HF_OVERDAMPING_WARN` | Panels of 1-inch foam, or a bass ratio above 1.75 |
| `PARALLEL_WALL_FLUTTER_ECHO_RISK` | Hard side walls and fewer than two panels |
| `NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED` | On every accepted result: no gain in the configuration is above 0 dB |

A warning keeps the exit status at 0.

## Test

```sh
python3 scripts/run-synthetic-tests acoustic_treatment_planner_engine.py
```
