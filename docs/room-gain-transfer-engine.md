# Room gain transfer engine

This engine estimates how much bass a closed garage adds to a subwoofer, how much of it disappears when the door is rolled up, and whether
the result booms. If it does, it writes a cut-only CamillaDSP configuration that the [DSP linter](dsp-linter.md) has checked. The code is
[garage_audio/room_gain_transfer_engine.py](../garage_audio/room_gain_transfer_engine.py), standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## Why the garage changes the bass

Below its lowest mode, `f_pressure`, a closed room has no standing waves. The cone pressurises the whole volume of air, and the level rises
toward lower frequencies. Stiff block walls hold that pressure; stud walls flex and thin sheet metal flexes more, so they gain less.

* **Sealed subwoofers dig deeper.** A sealed box falls by 12 dB per octave. A closed concrete garage gives back up to 9 dB per octave, so most of
  the rolloff is cancelled if the F3 of the box is near `f_pressure`.
* **Ported subwoofers can boom.** A ported box is still at nearly full level just below `f_pressure`, where the room already adds gain, so a hump
  forms. Below its tuning it falls by 24 dB per octave, plus the subsonic high-pass, faster than the room can make up for. The result is
  a boom instead of extension.
* **An open door vents the pressure.** With the door rolled up the garage is no longer a closed vessel and the gain is gone. The subwoofer did not
  get weaker, and nothing is wrong with it.

**Do not boost the bass back with the door open.** Every 3 dB doubles the amplifier power, and 6 dB needs twice the cone travel. The heat stays in
the voice coil and the cone runs into its limits, while the pressure still escapes through the door. Accept the reduced extension at 30 Hz, or
close the door. The engine refuses any request for such a boost. Never run an engine in a closed garage to get more bass.

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.room_gain_transfer_engine --preset closed_cmu_sealed_12in_deep_coupling
```

```text
closed_cmu_sealed_12in_deep_coupling: pass
  Room       4.8 x 3 x 2.4 m, concrete_cmu_stiff, door closed
  Room gain  9 dB/oct below 35.75 Hz (c 343.2 m/s)
  Subwoofer  sealed, F3 34 Hz
  -3 dB from 35 Hz anechoic, 16 Hz in the room
  Door       closed gives 2.28 dB more than open at 30 Hz
  Boom       0.00 dB, trim none
  Protection subsonic high-pass none, limiter -1 dBFS
  DSP linter pass
  Flags      SEALED_CABIN_COUPLING_OPTIMAL, CUT_ONLY_NO_OPEN_DOOR_BOOST_VERIFIED
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

A small bay with a ported box, where the boom is cut:

<!-- exit 0 -->
```sh
python3 -m garage_audio.room_gain_transfer_engine --preset closed_cmu_ported_28hz_cabin_boom_trimmed
```

```text
closed_cmu_ported_28hz_cabin_boom_trimmed: pass
  Room       3.6 x 3 x 2.4 m, concrete_cmu_stiff, door closed
  Room gain  9 dB/oct below 47.67 Hz (c 343.2 m/s)
  Subwoofer  ported, Fb 28 Hz, F3 28 Hz
  -3 dB from 30 Hz anechoic, 21 Hz in the room
  Door       closed gives 6.01 dB more than open at 30 Hz
  Boom       3.16 dB, trim -3.16 dB low shelf at 47.7 Hz, Q 0.7071
  Protection subsonic high-pass 21 Hz, limiter -1 dBFS
  DSP linter pass
  Flags      CLOSED_DOOR_CABIN_BOOM_TRIMMED, SHELF_Q_BOUND_VERIFIED, PORTED_SUBSONIC_HPF_VERIFIED, CUT_ONLY_NO_OPEN_DOOR_BOOST_VERIFIED
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

The configuration alone:

<!-- exit 0 -->
```sh
python3 -m garage_audio.room_gain_transfer_engine --preset closed_cmu_ported_28hz_cabin_boom_trimmed --emit-yaml
```

```yaml
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Stdin
    channels: 2
    format: F32_LE
  playback:
    type: Stdout
    channels: 2
    format: F32_LE
filters:
  subsonic_highpass:
    type: Biquad
    parameters:
      type: Highpass
      freq: 21.0
      q: 0.7071
  cabin_boom_trim:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 47.668698
      q: 0.7071
      gain: -3.164446
  limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, cabin_boom_trim, limiter]
```

Your own garage. Any input not given keeps its default, which is that of the first preset; with `--preset` it keeps the value of that preset:

<!-- exit 0 -->
```sh
python3 -m garage_audio.room_gain_transfer_engine --length-m 6.1 --width-m 5.8 --height-m 2.6 --wall-rigidity insulated_stud_drywall --garage-door-state open --sub-f3-hz 32
```

```text
custom: pass
  Room       6.1 x 5.8 x 2.6 m, insulated_stud_drywall, door open
  Room gain  0 dB/oct below 28.13 Hz (c 343.2 m/s)
  Subwoofer  sealed, F3 32 Hz
  -3 dB from 33 Hz anechoic, 33 Hz in the room
  Door       closed gives 0.00 dB more than open at 30 Hz
  Boom       0.00 dB, trim none
  Protection subsonic high-pass none, limiter -1 dBFS
  DSP linter pass
  Flags      OPEN_DOOR_PRESSURE_VENTED_INFO, CUT_ONLY_NO_OPEN_DOOR_BOOST_VERIFIED
  Advice     The door is open, so there is no room gain: accept the reduced 30 Hz extension, or close the door. Do not boost the bass.
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

A refusal, with exit status 2:

<!-- exit 2 -->
```sh
python3 -m garage_audio.room_gain_transfer_engine --preset unsafe_ported_subsonic_below_floor
```

```text
refused: subsonic_hpf_hz: 20 Hz is below the floor of 30 Hz, max(18 Hz, 0.75 x Fb): below its tuning a ported driver is unloaded
```

Without any argument the command evaluates all safe presets. `--json` prints the report with the whole curve, and `--help` lists every input.

## Presets

<!-- exit 0 -->
```sh
python3 -m garage_audio.room_gain_transfer_engine --list-presets
```

```text
closed_cmu_sealed_12in_deep_coupling       Sealed 12 inch in a closed single garage with block walls
closed_cmu_ported_28hz_cabin_boom_trimmed  Ported box tuned to 28 Hz in a small closed block-wall bay, boom cut
open_door_driveway_vented_no_boost         The sealed 12 inch with the door rolled up: less bass, no boost
insulated_stud_cracked_door_mild_gain      Sealed sub, stud walls and a door left ajar
unsafe_open_door_bass_boost                Refused: boost to replace the bass lost through the door
unsafe_positive_cabin_eq                   Refused: positive EQ gain
unsafe_ported_subsonic_below_floor         Refused: 20 Hz subsonic high-pass on a box tuned to 40 Hz
```

| Preset | `f_pressure` | Room gain | F3 anechoic | F3 in the room | Boom | Shelf |
| --- | --- | --- | --- | --- | --- | --- |
| `closed_cmu_sealed_12in_deep_coupling` | 35.8 Hz | 9 dB/oct | 35 Hz | 16 Hz | 0.00 dB | none |
| `closed_cmu_ported_28hz_cabin_boom_trimmed` | 47.7 Hz | 9 dB/oct | 30 Hz | 21 Hz | 3.16 dB | -3.16 dB |
| `open_door_driveway_vented_no_boost` | 35.8 Hz | 0 dB/oct | 35 Hz | 35 Hz | 0.00 dB | none |
| `insulated_stud_cracked_door_mild_gain` | 34.3 Hz | 1.8 dB/oct | 31 Hz | 29 Hz | 0.00 dB | none |

The three `unsafe_` presets are always refused with exit status 2.

## Formulas

```text
c           = 331.3 * sqrt(1 + T / 273.15)                      m/s, T in degrees C
f_pressure  = c / (2 * max(length, width, height))
G_room(f)   = min(12, slope * log2(f_pressure / f))             below f_pressure, otherwise 0 dB
sealed(f)   = 10 * log10(x^4 / (1 + x^4))                       x = f / sub_f3_hz
ported(f)   = 10 * log10(x^8 / (1 + x^8)) + 10 * log10(y^4 / (1 + y^4))     y = f / subsonic_hpf_hz
in_room(f)  = sealed(f) or ported(f), + G_room(f)
```

| Walls | Closed | Cracked (30 %) | Open |
| --- | --- | --- | --- |
| `concrete_cmu_stiff` | 9 dB/oct | 2.7 dB/oct | 0 |
| `insulated_stud_drywall` | 6 dB/oct | 1.8 dB/oct | 0 |
| `thin_metal_barn` | 3 dB/oct | 0.9 dB/oct | 0 |

* The curve has 106 points, 15 to 120 Hz in steps of 1 Hz.
* An F3 in the report is the first point at -3.0 dB or more. A Butterworth filter is at -3.01 dB at its corner, so a 34 Hz box reports 35 Hz.
* The ported curve is a 4th-order Butterworth high-pass times the subsonic high-pass: a smooth stand-in for a maximally flat box, not a simulation of
  the driver and port. Enter the F3 of the box without its subsonic filter.
* `closed_vs_open_delta_30hz_db` is the gain at 30 Hz that this room loses when its door goes from closed to open.
* `excess_cabin_boom_db` is the highest in-room level from 20 to 80 Hz, if above 0 dB.

## The boom trim

At 2 dB of boom or more the engine adds one low shelf at `f_pressure` with a gain of `max(-12, -boom)` dB and a Q of 0.7071. The shelf reaches half
its cut at `f_pressure` and all of it well below, so it also gives up some of the deepest bass. The curves and the F3 in the report are those
before the trim. With the door open there is no room gain and so no shelf. Remove the trim when you roll the door up.

## Safety bounds

Everything outside these bounds is refused with exit status 2. Nothing is clamped into range.

| Item | Bound |
| --- | --- |
| Filter gain | cut only, <= 0 dB |
| Shelf Q | <= 0.7071 |
| Limiter, always the last filter | -12.0 to -0.1 dBFS |
| Ported subsonic high-pass | >= max(18.0, 0.75 * Fb) Hz, which is also the default |
| Port tuning | required for a ported box, 18 to 70 Hz |
| Subwoofer F3 | 18 to 90 Hz |
| Length, width, height | 2.5 to 25 m, 2.5 to 20 m, 2 to 8 m |
| Temperature | -10 to 45 C |
| `--allow-open-door-bass-boost`, `--allow-positive-eq-boost` | always refused |

A sealed box has no subsonic high-pass unless you give `--subsonic-hpf-hz`, and then the curve includes it.

## Limits of the model

The slopes are typical values for the wall type, not measurements. Leaks, a flexible sectional door, room modes and the position of the subwoofer
change the result, and the 30 % for a cracked door is a rough figure. Measure at low level before you play loud. The configuration reads from `Stdin` and writes to
`Stdout` as placeholders, and it has no crossover: it is the protection stage for a stereo pair of subwoofer outputs, to be merged into your own.
