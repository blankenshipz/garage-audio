# Baffle step and boundary engine

Put a speaker against a garage wall and the bass gets louder; put it half a metre away and part of the bass disappears. This
engine estimates both from a few distances, says where to move the speaker, and offers a CamillaDSP configuration that
**only cuts**. The code is in `garage_audio/baffle_step_boundary_engine.py` (standard library only).

It is read-only: it plays nothing, applies nothing, writes no file and opens no audio device. The result is an estimate from the
distances you type in, not a measurement. Read the [limits of the model](#limits-of-the-model) before you use a cut.

## What it does and why

| Effect | What you hear | What the engine does |
|---|---|---|
| **Baffle step.** Above `115 / width` Hz the front of the box sends the sound forward; below, it spreads all around. | A small box on a stand sounds thin | Calculates the center and the width of the step |
| **Boundary loading.** Walls, floor and ceiling close to the speaker confine the low end. | Boom in a corner or on a shelf | Estimates the lift and cuts it with a low shelf |
| **SBIR** (speaker-boundary interference). The reflection cancels the direct sound at `c / (4 d)` and adds to it at `c / (2 d)`. | A hole in the mid-bass that no EQ fills | Warns from 80 to 300 Hz, says where to move, and cuts the first peak |

A null is never boosted. The reflection gets the same boost, so the two still cancel, and only the amplifier and the woofer work
harder.

## Quick start

Run every command from the root of the checkout.

```sh
python3 -m garage_audio.baffle_step_boundary_engine presets
python3 -m garage_audio.baffle_step_boundary_engine analyze --preset corner-shelf-bookshelf
python3 -m garage_audio.baffle_step_boundary_engine compare --all
python3 -m garage_audio.baffle_step_boundary_engine dsp-config --preset under-cabinet-monitor
python3 -m garage_audio.baffle_step_boundary_engine thresholds
```

Add `--json` to any of them for JSON. For your own speaker, measure from the front of the speaker to each surface and put the
distances in a file, for example `my-speaker.json`. Leave out a surface that is not there:

```json
{"baffle_width_m": 0.20, "front_wall_m": 0.18, "floor_m": 0.90, "voiced_for_free_space": true}
```

```sh
python3 -m garage_audio.baffle_step_boundary_engine analyze --input my-speaker.json
```

`voiced_for_free_space` is `true` for most finished speakers, whose crossover already corrects the baffle step. Set it to `false`
for a DIY box or a bare driver without that correction. With `--preset` and `--input` together, the fields of the file replace
those of the preset.

| Exit status | Meaning |
|---|---|
| 0 | PASS or WARN |
| 1 | FAIL: a value breaks a [safety bound](#safety-bounds), and no filter or configuration is given out |
| 2 | Invalid values or wrong arguments: one line on stderr, and with `--json` also an object with `code` and `message` on stdout |

The status stays the same if the reader of a pipe leaves early, as with `| head`, and stderr then stays empty.

## Quick reference

### Distance to null and peak

At 343 m/s, about 20 °C. A null in **bold** is in the critical band from 80 to 300 Hz.

| Distance | First null | First peak |
|---|---|---|
| 0.10 m | 858 Hz | 1715 Hz |
| 0.15 m | 572 Hz | 1143 Hz |
| 0.20 m | 429 Hz | 858 Hz |
| 0.30 m | **286 Hz** | 572 Hz |
| 0.40 m | **214 Hz** | 429 Hz |
| 0.50 m | **172 Hz** | 343 Hz |
| 0.60 m | **143 Hz** | 286 Hz |
| 0.80 m | **107 Hz** | 214 Hz |
| 1.00 m | **86 Hz** | 172 Hz |
| 1.20 m | 71 Hz | 143 Hz |
| 1.50 m | 57 Hz | 114 Hz |
| 2.00 m | 43 Hz | 86 Hz |
| 3.00 m | 29 Hz | 57 Hz |

So the advice is always the same: closer than 0.20 m, which puts the null above 429 Hz, or farther than 1.20 m, which puts it below
71 Hz.

### Regime to solid angle and gain

| Regime | Solid angle | Typical place | Most coherent gain | Most practical gain | Named from (coherent, 40 Hz) |
|---|---|---|---|---|---|
| Free space | 4π | outdoors, on a pole | 0 dB | 0 dB | below 3 dB |
| Half space | 2π | on a wall | +6 dB | +3 dB | 3 dB |
| Quarter space | π | wall and floor | +12 dB | +6 dB | 9 dB |
| Eighth space | π/2 | corner | +18 dB | +9 dB | 15 dB |

The coherent gain is the limit with everything in phase. The practical gain is half of it, as real walls give way; the cuts use this
one. The gain falls with the frequency and with the distance.

A report says "like half space" because the name follows the loading at 40 Hz and not the look of the room. It is the regime whose
limit is the nearest, so the gain can be up to 3 dB above or below that limit.

## Walkthroughs

### Corner shelf bookshelf

A bookshelf speaker on a shelf, with two walls and the shelf within 0.20 m.

```sh
python3 -m garage_audio.baffle_step_boundary_engine analyze --preset corner-shelf-bookshelf; echo "exit $?"
```

```text
Baffle step and boundaries: PASS
  Baffle step     575 Hz, from 192 to 1725 Hz
  Loading         like eighth space (pi/2) at 40 Hz: +17.5 dB coherent, +8.8 dB in practice
  Front wall      0.18 m, null 476 Hz, peak 953 Hz
  Side wall       0.19 m, null 451 Hz, peak 903 Hz
  Floor or bench  0.15 m, null 572 Hz, peak 1143 Hz
  Ceiling         1.3 m, null 66 Hz, peak 132 Hz
  Cut             Lowshelf 257.7 Hz, Q 0.7, -8.76 dB: low-frequency lift of the boundaries
  Cut             Peaking 131.9 Hz, Q 2, -3 dB: first peak of ceiling
Checks:
  [PASS] NO_NULL_IN_MID_BASS: No first null of a given boundary is in the critical band.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

All three near nulls are above the mid-bass, so the position passes. The price is almost the full corner lift. Start with the low
shelf, and add the narrow cut only if a measurement shows the peak.

### Workbench wall bracket

```sh
python3 -m garage_audio.baffle_step_boundary_engine analyze --preset workbench-wall-bracket; echo "exit $?"
```

```text
Baffle step and boundaries: WARN
  Baffle step     639 Hz, from 213 to 1917 Hz
  Loading         like quarter space (pi) at 40 Hz: +13.2 dB coherent, +6.6 dB in practice
  Front wall      0.16 m, null 536 Hz, peak 1072 Hz
  Side wall       1.5 m, null 57 Hz, peak 114 Hz
  Floor or bench  0.55 m, null 156 Hz, peak 312 Hz
  Ceiling         1.25 m, null 69 Hz, peak 137 Hz
  Cut             Lowshelf 138.5 Hz, Q 0.7, -6.58 dB: low-frequency lift of the boundaries
  Cut             Peaking 114.3 Hz, Q 2, -3 dB: first peak of side wall
  Cut             Peaking 137.2 Hz, Q 2, -3 dB: first peak of ceiling
Checks:
  [WARN] NULL_IN_MID_BASS: The floor or bench at 0.55 m cancels at 156 Hz, in the critical band from 80 to 300 Hz.
         Change the height of the speaker to less than 0.20 m from the floor or bench, which moves the null above 429 Hz, or to more than 1.20 m, which moves it below 71 Hz, where a subwoofer can play. Never boost a null: the reflection gets the same boost, so they still cancel. At a seat off the axis of this reflection the real null is higher, so measure it.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

The wall is fine; the bench 0.55 m below is the problem. Lower the speaker to less than 0.20 m above the bench. Raising it does not
help here: 1.20 m above the bench leaves only 0.60 m to the ceiling, which has a null in the critical band then.

### Free-standing two-car garage

```sh
python3 -m garage_audio.baffle_step_boundary_engine analyze --preset free-standing-two-car-garage; echo "exit $?"
```

```text
Baffle step and boundaries: WARN
  Baffle step     500 Hz, from 167 to 1500 Hz
  Loading         like half space (2pi) at 40 Hz: +7.1 dB coherent, +3.6 dB in practice
  Front wall      1.4 m, null 61 Hz, peak 122 Hz
  Side wall       1.7 m, null 50 Hz, peak 101 Hz
  Floor or bench  1 m, null 86 Hz, peak 172 Hz
  Ceiling         1.75 m, null 49 Hz, peak 98 Hz
  Cut             Lowshelf 67.3 Hz, Q 0.7, -3.56 dB: low-frequency lift of the boundaries
  Cut             Peaking 99.4 Hz, Q 2, -4.5 dB: first peak of ceiling and side wall
  Cut             Peaking 122.5 Hz, Q 2, -3 dB: first peak of front wall
Checks:
  [WARN] NULL_IN_MID_BASS: The floor or bench at 1 m cancels at 86 Hz, in the critical band from 80 to 300 Hz.
         Change the height of the speaker to less than 0.20 m from the floor or bench, which moves the null above 429 Hz, or to more than 1.20 m, which moves it below 71 Hz, where a subwoofer can play. Never boost a null: the reflection gets the same boost, so they still cancel. At a seat off the axis of this reflection the real null is higher, so measure it.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

On a stand in the middle of the bay, yet "like half space": at 40 Hz the wavelength is 8.6 m, so four surfaces 1.0 to 1.75 m away
still add 3.6 dB in practice. That is what the small shelf takes out. A stand 0.20 m higher moves the floor null out of the
critical band.

### Flush soffit woodshop

```sh
python3 -m garage_audio.baffle_step_boundary_engine analyze --preset flush-soffit-woodshop; echo "exit $?"
```

```text
Baffle step and boundaries: PASS
  Baffle step     460 Hz, from 153 to 1380 Hz
  Loading         like quarter space (pi) at 40 Hz: +10.5 dB coherent, +5.3 dB in practice
  Side wall       1.6 m, null 54 Hz, peak 107 Hz
  Floor or bench  1.5 m, null 57 Hz, peak 114 Hz
  Ceiling         1.25 m, null 69 Hz, peak 137 Hz
  Cut             Lowshelf 207.5 Hz, Q 0.7, -5.26 dB: low-frequency lift of the boundaries
  Cut             Peaking 110.7 Hz, Q 2, -4.5 dB: first peak of side wall and floor or bench
  Cut             Peaking 137.2 Hz, Q 2, -3 dB: first peak of ceiling
Checks:
  [PASS] NO_NULL_IN_MID_BASS: No first null of a given boundary is in the critical band.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

Flush in the wall there is no reflection from the front wall and no baffle step. A speaker that is voiced for a stand gets too much
bass there, hence the shelf. A speaker without a baffle step correction needs less or none of it: set `voiced_for_free_space` to
`false`.

### Under-cabinet monitor

```sh
python3 -m garage_audio.baffle_step_boundary_engine analyze --preset under-cabinet-monitor; echo "exit $?"
```

```text
Baffle step and boundaries: WARN
  Baffle step     719 Hz, from 240 to 2156 Hz
  Loading         like eighth space (pi/2) at 40 Hz: +17.3 dB coherent, +8.7 dB in practice
  Front wall      0.15 m, null 572 Hz, peak 1143 Hz
  Floor or bench  0.14 m, null 612 Hz, peak 1225 Hz
  Ceiling         0.3 m, null 286 Hz, peak 572 Hz
  Cut             Lowshelf 246.8 Hz, Q 0.7, -8.67 dB: low-frequency lift of the boundaries
Checks:
  [WARN] NULL_IN_MID_BASS: The ceiling at 0.3 m cancels at 286 Hz, in the critical band from 80 to 300 Hz.
         Change the height of the speaker to less than 0.20 m from the ceiling, which moves the null above 429 Hz, or to more than 1.20 m, which moves it below 71 Hz, where a subwoofer can play. Never boost a null: the reflection gets the same boost, so they still cancel. At a seat off the axis of this reflection the real null is higher, so measure it.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

The cabinet 0.30 m above puts a null just inside the critical band. Raise the monitor until it is less than 0.20 m from the cabinet,
or leave it and accept the dip.

This is the configuration for it. Both device names are placeholders on purpose:

```sh
python3 -m garage_audio.baffle_step_boundary_engine dsp-config --preset under-cabinet-monitor; echo "exit $?"
```

```text
# Offline proposal: replace both device placeholders, and check the channel order with the amplifiers off.
title: "Boundary compensation, cut-only"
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
  cut_1_lowshelf:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 246.8
      q: 0.7
      gain: -8.67
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [cut_1_lowshelf, output_limiter]
exit 0
```

### Ceiling bracket gym

A bi-amped speaker with a subwoofer.

```sh
python3 -m garage_audio.baffle_step_boundary_engine analyze --preset ceiling-bracket-gym; echo "exit $?"
```

```text
Baffle step and boundaries: WARN
  Baffle step     411 Hz, from 137 to 1232 Hz
  Loading         like quarter space (pi) at 40 Hz: +14.5 dB coherent, +7.3 dB in practice
  Front wall      0.4 m, null 214 Hz, peak 429 Hz
  Side wall       0.8 m, null 107 Hz, peak 214 Hz
  Floor or bench  2.3 m, null 37 Hz, peak 75 Hz
  Ceiling         0.35 m, null 245 Hz, peak 490 Hz
  Cut             Lowshelf 113.1 Hz, Q 0.7, -7.27 dB: low-frequency lift of the boundaries
  Cut             Peaking 428.8 Hz, Q 2, -3 dB: first peak of front wall
Checks:
  [WARN] NULL_IN_MID_BASS: The front wall at 0.4 m cancels at 214 Hz, in the critical band from 80 to 300 Hz.
         Move the speaker to less than 0.20 m from the front wall, which moves the null above 429 Hz, or to more than 1.20 m, which moves it below 71 Hz, where a subwoofer can play. Never boost a null: the reflection gets the same boost, so they still cancel.
  [WARN] NULL_IN_MID_BASS: The side wall at 0.8 m cancels at 107 Hz, in the critical band from 80 to 300 Hz.
         Move the speaker to less than 0.20 m from the side wall, which moves the null above 429 Hz, or to more than 1.20 m, which moves it below 71 Hz, where a subwoofer can play. Never boost a null: the reflection gets the same boost, so they still cancel. At a seat off the axis of this reflection the real null is higher, so measure it.
  [WARN] NULL_IN_MID_BASS: The ceiling at 0.35 m cancels at 245 Hz, in the critical band from 80 to 300 Hz.
         Change the height of the speaker to less than 0.20 m from the ceiling, which moves the null above 429 Hz, or to more than 1.20 m, which moves it below 71 Hz, where a subwoofer can play. Never boost a null: the reflection gets the same boost, so they still cancel. At a seat off the axis of this reflection the real null is higher, so measure it.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

Three nulls in the mid-bass: this is a problem of the position, not of the EQ. Move the bracket up to the ceiling and into the
corner, then run it again.

### Driveway open bay

```sh
python3 -m garage_audio.baffle_step_boundary_engine analyze --preset driveway-open-bay; echo "exit $?"
```

```text
Baffle step and boundaries: PASS
  Baffle step     383 Hz, from 128 to 1150 Hz
  Loading         like free space (4pi) at 40 Hz: +2.5 dB coherent, +1.3 dB in practice
  Floor or bench  1.25 m, null 69 Hz, peak 137 Hz
  Cut             Peaking 137.2 Hz, Q 2, -3 dB: first peak of floor or bench
Checks:
  [PASS] NO_NULL_IN_MID_BASS: No first null of a given boundary is in the critical band.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

With the door open and no wall near, there is only the ground. This speaker has no baffle step correction, so its low end is weak
already. It gets no shelf, and no boost is offered.

### A refused boost

This preset asks for +6 dB to fill the null of a wall 0.80 m away.

```sh
python3 -m garage_audio.baffle_step_boundary_engine analyze --preset unsafe-boost-attempt; echo "exit $?"
```

```text
Baffle step and boundaries: FAIL
  Baffle step     500 Hz, from 167 to 1500 Hz
  Loading         like half space (2pi) at 40 Hz: +6.3 dB coherent, +3.1 dB in practice
  Front wall      0.8 m, null 107 Hz, peak 214 Hz
  Side wall       1.3 m, null 66 Hz, peak 132 Hz
  Cuts            refused
Checks:
  [FAIL] BOOST_REFUSED: requested_shelf_gain_db: 6 dB is refused; it must be 0 dB or less.
         Move the speaker instead. Never boost a null: the reflection gets the same boost, so they still cancel.
  [WARN] NULL_IN_MID_BASS: The front wall at 0.8 m cancels at 107 Hz, in the critical band from 80 to 300 Hz.
         Move the speaker to less than 0.20 m from the front wall, which moves the null above 429 Hz, or to more than 1.20 m, which moves it below 71 Hz, where a subwoofer can play. Never boost a null: the reflection gets the same boost, so they still cancel.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 1
```

No configuration is given out either. The refusal is a YAML comment:

```sh
python3 -m garage_audio.baffle_step_boundary_engine dsp-config --preset unsafe-boost-attempt; echo "exit $?"
```

```text
# REFUSED: requested_shelf_gain_db: 6 dB is refused; it must be 0 dB or less.
exit 1
```

### All of them side by side

```sh
python3 -m garage_audio.baffle_step_boundary_engine compare --all; echo "exit $?"
```

```text
Placements, the best first: FAIL
  [PASS] driveway-open-bay: like free space, +1.3 dB in practice, no null in the mid-bass
         Cut Peaking 137.2 Hz, Q 2, -3 dB
  [PASS] flush-soffit-woodshop: like quarter space, +5.3 dB in practice, no null in the mid-bass
         Cut Lowshelf 207.5 Hz, Q 0.7, -5.26 dB
         Cut Peaking 110.7 Hz, Q 2, -4.5 dB
         Cut Peaking 137.2 Hz, Q 2, -3 dB
  [PASS] biamp-wall-shelf: like quarter space, +7.1 dB in practice, no null in the mid-bass
         Cut Lowshelf 204.5 Hz, Q 0.7, -7.1 dB
         Cut Peaking 132 Hz, Q 2, -4.5 dB
  [PASS] corner-shelf-bookshelf: like eighth space, +8.8 dB in practice, no null in the mid-bass
         Cut Lowshelf 257.7 Hz, Q 0.7, -8.76 dB
         Cut Peaking 131.9 Hz, Q 2, -3 dB
  [WARN] free-standing-two-car-garage: like half space, +3.6 dB in practice, nulls in the mid-bass at 86 Hz
         Cut Lowshelf 67.3 Hz, Q 0.7, -3.56 dB
         Cut Peaking 99.4 Hz, Q 2, -4.5 dB
         Cut Peaking 122.5 Hz, Q 2, -3 dB
  [WARN] workbench-wall-bracket: like quarter space, +6.6 dB in practice, nulls in the mid-bass at 156 Hz
         Cut Lowshelf 138.5 Hz, Q 0.7, -6.58 dB
         Cut Peaking 114.3 Hz, Q 2, -3 dB
         Cut Peaking 137.2 Hz, Q 2, -3 dB
  [WARN] under-cabinet-monitor: like eighth space, +8.7 dB in practice, nulls in the mid-bass at 286 Hz
         Cut Lowshelf 246.8 Hz, Q 0.7, -8.67 dB
  [WARN] ceiling-bracket-gym: like quarter space, +7.3 dB in practice, nulls in the mid-bass at 214, 107, 245 Hz
         Cut Lowshelf 113.1 Hz, Q 0.7, -7.27 dB
         Cut Peaking 428.8 Hz, Q 2, -3 dB
  [FAIL] unsafe-boost-attempt: like half space, +3.1 dB in practice, nulls in the mid-bass at 107 Hz
         requested_shelf_gain_db: 6 dB is refused; it must be 0 dB or less.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 1
```

The exit status is 1 because one of the placements fails. The others are still ranked.

## Safety bounds

Every bound is inclusive: the value itself is allowed. A usable number outside is FAIL with status 1.

| Value | Field | Allowed |
|---|---|---|
| Output limiter | `limiter_dbfs` | -12.0 to -0.1 dBFS |
| Measurement sweep | `sweep_ceiling_dbfs` | -12.0 dBFS or less |
| Identify tone | `identify_ceiling_dbfs` | -20.0 dBFS or less |
| Tweeter high-pass, required if bi-amped | `tweeter_hpf_hz` | 800 Hz or more |
| Subwoofer delay | `sub_delay_ms` | 0.0 to 20.0 ms |
| Play time | `play_minutes` | 240 minutes or less |
| Low shelf | `requested_shelf_gain_db` | 0.0 dB or less; limited to the estimated lift, with a warning |
| Every filter and mixer gain | | 0.0 dB or less |

A bool, NaN, an infinity, a text or an absurdly large number is invalid and ends with status 2. So does an input file that is larger
than 64 KiB, nested deeper than 8 levels, not a regular file, or that gives a field twice.

The sweep, identify and play time values are only checked. This engine plays nothing.

## Limits of the model

- It knows distances, not materials, room modes or the seat. Off the axis of a reflection the real null is higher.
- The low shelf is not deeper than the estimated lift at 40 Hz, but its slope differs from that of the lift. For the presets it cuts up
  to about 1.6 dB more than the lift between 50 and 150 Hz.
- The peak cuts have fixed depths of 3, 4.5 or 6 dB. They are starting values and are not calculated from a measured peak.
- The cuts are on the main speakers and not on the subwoofer.
- Measure before and after, one cut at a time, and start at a low volume.

## Shelf mode

Do you know how the speaker is built and roughly where it stands, but not every distance? Then use the module **without a
subcommand**. It adds up what the crossover does and what the walls do, and offers at most one shelf, which only cuts. (`shelf` as a
subcommand does the same.) The subcommands above and their presets work as before.

### Why a speaker sounds thin or muddy

**Baffle-step diffraction.** Above `f_bs = 115 / W` Hz, for a cabinet front of the width W in m, the front of the box sends the sound
forward. Below it the sound wraps around the box, and in free space up to 6 dB of the bass is missing in front of it. A
front of 0.20 m gives 575 Hz.

**The crossover may already correct it.** That is the baffle-step compensation, BSC (`passive_bsc_db`): 6 dB is a full one, as in many hi-fi
bookshelf speakers that are made for a stand; 3 dB is half; 0 dB is none, as in a monitor that is made for a wall.

**Walls give the bass back.** How much depends on the placement and on `wall_distance_m`, the distance d to the nearest wall:

| `placement` | Where | Most gain used here | In theory |
|---|---|---|---|
| `free_space_4pi` | on a stand, away from the walls | 0 dB | 0 dB |
| `near_wall_2pi` | at one wall | +4.5 dB | +6 dB |
| `wall_ceiling_pi` | where the wall meets the ceiling | +7 dB | +9 dB |
| `corner_pi_over_2` | in the corner | +9.5 dB | +12 dB |

All of the gain counts up to 0.15 m. Farther away it is multiplied by `0.15 / d`: half is left at 0.30 m, a tenth at 1.5 m.

The sum is the net bass tilt: `(passive_bsc_db - 6) + boundary gain`.

| Speaker | Place | Net bass tilt | What it gets |
|---|---|---|---|
| Full BSC | stand, free space | 0 dB | nothing, it is balanced |
| Full BSC | close to a wall | +4.5 dB | Lowshelf, -4.5 dB |
| Full BSC | close to a corner | +9.5 dB | Lowshelf, -9 dB (the limit) |
| No BSC | flush on a wall | -1.5 dB | Highshelf, -1.5 dB |
| No BSC | stand, free space | -6 dB | Highshelf, -6 dB |

- **Why a bookshelf speaker is muddy in a garage corner:** its crossover already fills in the 6 dB that free space takes away, and then the
  corner adds up to 9.5 dB more. The bass is corrected twice.
- **Monitors without BSC, wall or stand:** the wall does the work of the missing correction, so on the wall they are almost right. On a stand
  nothing does, and they sound thin.

### Why a high shelf cut and not a bass boost

To fill in 6 dB of bass, the amplifier needs four times the power and the cone moves twice as far, right where a small woofer has the
least to spare. A Highshelf cut at `f_bs` gives the same balance and costs neither. The speaker plays
quieter; make up for it with the volume control. The louder you then play, the more of that power and excursion you use after
all, but the limiter and the subsonic high-pass stay in place.

| Net bass tilt | Filter | Frequency |
|---|---|---|
| above +1 dB | Lowshelf, minus the tilt, at most 9 dB of cut | `min(f_bs, 343 / (4 max(0.15, d)))` |
| -1 to +1 dB | none | |
| below -1 dB | Highshelf, as deep as the tilt, at most 6 dB of cut | `f_bs` |

### Examples

The presets of this mode:

```sh
python3 -m garage_audio.baffle_step_boundary_engine --list-presets; echo "exit $?"
```

```text
full_bsc_bookshelf_free_space_balanced              hi-fi bookshelf with full BSC on a stand, away from the walls: balanced
full_bsc_bookshelf_garage_corner_lowshelf_cut       the same kind of ported bookshelf pushed into a garage corner: muddy, low shelf cut
uncompensated_pro_monitor_free_space_highshelf_cut  pro wall monitor without BSC on a stand: thin, high shelf cut
half_bsc_wall_bracket_garage_moderate               speaker with half BSC on a wall bracket: a little too much bass, small low shelf cut
unsafe_boost_baffle_step_bass                       asks to boost the bass against the baffle step; refused
unsafe_shelf_q_1_1                                  asks for a shelf with a Q of 1.1, which overshoots; refused
exit 0
```

A bookshelf speaker pushed into the corner:

```sh
python3 -m garage_audio.baffle_step_boundary_engine --preset full_bsc_bookshelf_garage_corner_lowshelf_cut; echo "exit $?"
```

```text
Baffle step and boundary shelf: WARN
  Baffle step     575 Hz for a width of 0.2 m
  Built-in BSC    6 of 6 dB
  Boundary        +9.50 dB, corner_pi_over_2 at 0.1 m (at most +9.5 dB, in theory +12 dB)
  Net bass tilt   +9.50 dB
  Cut             Lowshelf 571.667 Hz, Q 0.7071, -9 dB: bass lift of the boundaries
  Protection      high-pass 36 Hz for a port at 48 Hz, limiter -1 dBFS
  DSP linter      pass, 0 violations, 0 warnings
  [BOUNDARY_BASS_BLOAT_LOWSHELF_CUT]
  [CORNER_LOADING_HEAVY_TRIM_WARN]
  [NO_POSITIVE_BAFFLE_STEP_BOOST_VERIFIED]
  Note: The corner needs a heavy trim: move the speaker out of it before you rely on EQ.
  Note: The cut is limited to 9 dB, so 0.5 dB of the lift stay.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

A wall monitor on a stand:

```sh
python3 -m garage_audio.baffle_step_boundary_engine --preset uncompensated_pro_monitor_free_space_highshelf_cut; echo "exit $?"
```

```text
Baffle step and boundary shelf: PASS
  Baffle step     460 Hz for a width of 0.25 m
  Built-in BSC    0 of 6 dB
  Boundary        +0.00 dB, free_space_4pi at 2 m (at most +0 dB, in theory +0 dB)
  Net bass tilt   -6.00 dB
  Cut             Highshelf 460 Hz, Q 0.7071, -6 dB: bass loss of the baffle step, met by lowering what is above it
  Protection      high-pass 18 Hz, limiter -1 dBFS
  DSP linter      pass, 0 violations, 0 warnings
  [BAFFLE_STEP_LOSS_HIGHSHELF_CUT]
  [NO_POSITIVE_BAFFLE_STEP_BOOST_VERIFIED]
  Note: The cut makes the speaker quieter. Turn it up with the volume control, never with a bass boost.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

Your own speaker. Options also replace single values of a `--preset`:

```sh
python3 -m garage_audio.baffle_step_boundary_engine --baffle-width-m 0.22 --passive-bsc-db 6 --placement near_wall_2pi --wall-distance-m 0.3; echo "exit $?"
```

```text
Baffle step and boundary shelf: PASS
  Baffle step     523 Hz for a width of 0.22 m
  Built-in BSC    6 of 6 dB
  Boundary        +2.25 dB, near_wall_2pi at 0.3 m (at most +4.5 dB, in theory +6 dB)
  Net bass tilt   +2.25 dB
  Cut             Lowshelf 285.833 Hz, Q 0.7071, -2.25 dB: bass lift of the boundaries
  Protection      high-pass 18 Hz, limiter -1 dBFS
  DSP linter      pass, 0 violations, 0 warnings
  [BOUNDARY_BASS_BLOAT_LOWSHELF_CUT]
  [NO_POSITIVE_BAFFLE_STEP_BOOST_VERIFIED]
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

The numbers for a program:

```sh
python3 -m garage_audio.baffle_step_boundary_engine --preset half_bsc_wall_bracket_garage_moderate --json; echo "exit $?"
```

```text
{
  "schema_version": 1,
  "applied": false,
  "live_sound_changed": false,
  "mode": "shelf",
  "status": "PASS",
  "ok": true,
  "preset": "half_bsc_wall_bracket_garage_moderate",
  "inputs": {
    "baffle_width_m": 0.18,
    "passive_bsc_db": 3.0,
    "placement": "near_wall_2pi",
    "wall_distance_m": 0.12,
    "shelf_q": 0.7071,
    "limiter_db": -1.0,
    "enclosure_type": "sealed",
    "fb_hz": null,
    "sub_hpf_hz": 18.0,
    "boost_baffle_step_bass": false
  },
  "f_bs_hz": 638.888889,
  "boundary_gain_db": 4.5,
  "max_boundary_gain_db": 4.5,
  "theoretical_max_boundary_gain_db": 6.0,
  "f_boundary_hz": 571.666667,
  "net_bass_tilt_db": 1.5,
  "strategy": "lowshelf_cut",
  "filters": [
    {
      "type": "Lowshelf",
      "freq_hz": 571.667,
      "q": 0.7071,
      "gain_db": -1.5,
      "reason": "bass lift of the boundaries"
    }
  ],
  "flags": [
    "BOUNDARY_BASS_BLOAT_LOWSHELF_CUT",
    "NO_POSITIVE_BAFFLE_STEP_BOOST_VERIFIED"
  ],
  "notes": [],
  "lint": {
    "verdict": "pass",
    "violations": [],
    "warnings": []
  },
  "config": {
    "title": "Baffle step and boundary shelf, cut-only",
    "devices": {
      "samplerate": 48000,
      "chunksize": 1024,
      "capture": {
        "type": "Alsa",
        "channels": 2,
        "device": "hw:CAPTURE_PLACEHOLDER",
        "format": "S32_LE"
      },
      "playback": {
        "type": "Alsa",
        "channels": 2,
        "device": "hw:PLAYBACK_PLACEHOLDER",
        "format": "S32_LE"
      }
    },
    "filters": {
      "subsonic_highpass": {
        "type": "Biquad",
        "parameters": {
          "type": "Highpass",
          "freq": 18.0,
          "q": 0.7071
        }
      },
      "baffle_lowshelf_cut": {
        "type": "Biquad",
        "parameters": {
          "type": "Lowshelf",
          "freq": 571.667,
          "q": 0.7071,
          "gain": -1.5
        }
      },
      "output_limiter": {
        "type": "Limiter",
        "parameters": {
          "clip_limit": -1.0,
          "soft_clip": false
        }
      }
    },
    "pipeline": [
      {
        "type": "Filter",
        "channels": [
          0,
          1
        ],
        "names": [
          "subsonic_highpass",
          "baffle_lowshelf_cut",
          "output_limiter"
        ]
      }
    ]
  },
  "yaml": "title: \"Baffle step and boundary shelf, cut-only\"\ndevices:\n  samplerate: 48000\n  chunksize: 1024\n  capture:\n    type: Alsa\n    channels: 2\n    device: \"hw:CAPTURE_PLACEHOLDER\"\n    format: S32_LE\n  playback:\n    type: Alsa\n    channels: 2\n    device: \"hw:PLAYBACK_PLACEHOLDER\"\n    format: S32_LE\nfilters:\n  subsonic_highpass:\n    type: Biquad\n    parameters:\n      type: Highpass\n      freq: 18.0\n      q: 0.7071\n  baffle_lowshelf_cut:\n    type: Biquad\n    parameters:\n      type: Lowshelf\n      freq: 571.667\n      q: 0.7071\n      gain: -1.5\n  output_limiter:\n    type: Limiter\n    parameters:\n      clip_limit: -1.0\n      soft_clip: false\npipeline:\n  - type: Filter\n    channels: [0, 1]\n    names: [subsonic_highpass, baffle_lowshelf_cut, output_limiter]\n",
  "safety_note": "Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume."
}
exit 0
```

Only the CamillaDSP configuration. Both device names are placeholders:

```sh
python3 -m garage_audio.baffle_step_boundary_engine --preset full_bsc_bookshelf_garage_corner_lowshelf_cut --emit-yaml; echo "exit $?"
```

```text
# Offline proposal: replace both device placeholders, and check the channel order with the amplifiers off.
title: "Baffle step and boundary shelf, cut-only"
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
      freq: 36.0
      order: 4
  baffle_lowshelf_cut:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 571.667
      q: 0.7071
      gain: -9.0
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, baffle_lowshelf_cut, output_limiter]
exit 0
```

Two unsafe requests:

```sh
python3 -m garage_audio.baffle_step_boundary_engine --preset unsafe_boost_baffle_step_bass; echo "exit $?"
```

```text
error: boost_baffle_step_bass: is refused; 6 dB more bass takes four times the amplifier power and twice the cone excursion. The high shelf cut gives the same balance.
exit 2
```

```sh
python3 -m garage_audio.baffle_step_boundary_engine --preset unsafe_shelf_q_1_1; echo "exit $?"
```

```text
error: shelf_q: is refused; it must be above 0.1 and at most 0.7071, as a steeper shelf overshoots
exit 2
```

### Flags

| Flag | Meaning |
|---|---|
| `BAFFLE_AND_BOUNDARY_BALANCED` | within 1 dB, no shelf |
| `BOUNDARY_BASS_BLOAT_LOWSHELF_CUT` | too much bass, Lowshelf cut |
| `BAFFLE_STEP_LOSS_HIGHSHELF_CUT` | too little bass, Highshelf cut |
| `CORNER_LOADING_HEAVY_TRIM_WARN` | in a corner and +6 dB or more: move the speaker first |
| `NO_POSITIVE_BAFFLE_STEP_BOOST_VERIFIED` | no gain is above 0 dB and the DSP linter has no finding; in every report |

### Bounds of the shelf mode

Unlike `analyze`, this mode gives no FAIL report: anything outside these bounds ends with status **2** and without a configuration. In
Python, `analyze_shelf` raises `BaffleStepSafetyError`.

| Value | Option | Allowed |
|---|---|---|
| Bass boost | `--boost-baffle-step-bass` | never |
| Cabinet width | `--baffle-width-m` | 0.08 to 1.0 m |
| Built-in BSC | `--passive-bsc-db` | 0 to 6 dB |
| Distance to the wall | `--wall-distance-m` | 0 to 5 m |
| Shelf Q | `--shelf-q` | above 0.1, at most 0.7071, the default; a higher Q overshoots |
| Limiter | `--limiter-db` | -12.0 to -0.1 dBFS, default -1 |
| Port tuning, required for `--enclosure-type ported` | `--fb-hz` | 10 to 120 Hz |
| Subsonic high-pass | `--sub-hpf-hz` | 10 to 120 Hz; ported: at least 18 Hz and at least 0.75 of the port tuning, which is also the default |

A sealed speaker gets a high-pass at 18 Hz unless you choose another one.

This is a rule of thumb, and coarser than `analyze`: one distance stands for all walls, and there are no nulls and no peaks. Its
boundary gains are somewhat higher than the practical ones above (4.5, 7 and 9.5 dB instead of 3, 6 and 9 dB), so the two modes can
suggest different cuts for the same place. Use one or the other, never both cuts together, and measure.

## Related pages

- [SBIR and reflection advisor](sbir-reflection-advisor.md): higher nulls, stacked nulls and the comb filter of a workbench
- [Placement advisor](placement-advisor.md): a whole room with the stereo triangle
- [DSP linter](dsp-linter.md): the check that every configuration from here has passed
- [Limiter advisor](limiter-advisor.md) and [crossover advisor](crossover-advisor.md): the values for your amplifier and drivers
- [Measurement workflow](measurement-workflow.md): how to check the estimate

A wrong number or a garage that does not fit? Open an [issue](https://github.com/blankenshipz/garage-audio/issues) or a
[pull request](https://github.com/blankenshipz/garage-audio/pulls).
