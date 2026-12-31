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

## Related pages

- [SBIR and reflection advisor](sbir-reflection-advisor.md): higher nulls, stacked nulls and the comb filter of a workbench
- [Placement advisor](placement-advisor.md): a whole room with the stereo triangle
- [DSP linter](dsp-linter.md): the check that every configuration from here has passed
- [Limiter advisor](limiter-advisor.md) and [crossover advisor](crossover-advisor.md): the values for your amplifier and drivers
- [Measurement workflow](measurement-workflow.md): how to check the estimate

A wrong number or a garage that does not fit? Open an [issue](https://github.com/blankenshipz/garage-audio/issues) or a
[pull request](https://github.com/blankenshipz/garage-audio/pulls).
