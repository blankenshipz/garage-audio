# Speaker mount isolation engine

Will the bracket hold the speaker, and will the pads under it stop the rattle or make it worse? This engine answers both from
a few numbers, and offers a CamillaDSP configuration that **only cuts**. The code is in
[`garage_audio/speaker_mount_isolation_engine.py`](../garage_audio/speaker_mount_isolation_engine.py) (standard library only).

It is read-only: it plays nothing, applies nothing and writes no file.

> **Rigging guidance here is advisory.** The engine compares the rated load you type in with the mass of the speaker. It knows
> nothing about your studs, joists, screws or anchors. Follow the ratings of the manufacturer and your local codes, and ask a
> qualified rigger if a speaker hangs over people.

## Load safety: wall and ceiling

`safety factor = bracket_rated_load_kg / speaker_mass_kg`

| Mount type | Smallest safety factor | Secondary safety cable |
|---|---|---|
| `concrete_floor_pad`, `metal_storage_rack` | none; reported if you give a rating | not needed |
| `wood_stud_wall_bracket` | **3** | not checked |
| `ceiling_joist_overhead` | **5** | **mandatory** |

- An 18 kg speaker needs a wall bracket rated for 54 kg, or a ceiling mount rated for 90 kg plus the cable.
- The margin covers what a static rating leaves out: vibration, bumps, a bracket arm that acts as a lever, and aging.
- The rating of the bracket counts only if its fasteners hold as much. Screw into the stud or joist, never into drywall alone.
- Fix the safety cable to a different structural point than the bracket, with as little slack as possible. If it shared the
  bracket's screws, it would fall with them.
- Without a rated load, a floor or rack mount does not get the flag `STRUCTURAL_LOAD_SAFETY_VERIFIED`. A rack loaded above
  its rating gives the status WARN.

## Why thin, hard pads make the rattle worse

A speaker on a pad is a mass on a spring, and it has a resonance `f_n`. Three things happen, depending on the frequency:

- **Far below `f_n`** the pad does nothing: the full vibration goes into the structure.
- **Around `f_n`** the mount amplifies. With a damping ratio of 0.15 the peak is 10.8 dB, with 0.05 it is 20.0 dB.
- **Above `1.41 x f_n`** the pad begins to isolate, and gets better as the frequency rises.

A thin rubber foot that gives only 0.2 mm has its resonance at 35 Hz, right in the bass. So it *adds* vibration there, and the
sheet metal of a rack or a drywall panel between studs turns that into an audible buzz. A pad that gives 3.5 mm moves the
resonance to 8.4 Hz, below the music.

What counts is the **static deflection**: how far the pad sinks under the weight of the speaker, not how thick it is. Measure
the height of the pad without and with the speaker. Stay within the load range of the pad: one that is crushed flat is rigid again.

| Static deflection | Typical mount | `f_n` | Isolates above | At 40 Hz, damping 0.15 |
|---|---|---|---|---|
| 0.2 mm | Rigid steel mount, thin hard pad | 35.2 Hz | 49.8 Hz | +7.5 dB |
| 1 mm | Thin rubber pad | 15.8 Hz | 22.3 Hz | -12.8 dB |
| 3.5 mm | Thick neoprene or Sorbothane pad | 8.4 Hz | 11.9 Hz | -21.9 dB |
| 6 mm | Thick, soft Sorbothane pad | 6.4 Hz | 9.1 Hz | -25.0 dB |
| 10 mm | Soft pad stack or spring mount | 5.0 Hz | 7.0 Hz | -27.7 dB |

Recommended deflection, which puts `f_n` at the lowest woofer frequency / 2.5:

| Lowest woofer frequency | Target `f_n` | Static deflection |
|---|---|---|
| 25 Hz | 10 Hz | 2.48 mm |
| 30 Hz | 12 Hz | 1.73 mm |
| 40 Hz | 16 Hz | 0.97 mm |
| 50 Hz | 20 Hz | 0.62 mm |
| 60 Hz | 24 Hz | 0.43 mm |
| 80 Hz | 32 Hz | 0.24 mm |

## Formulas

With g = 9.80665 m/s², the static deflection `d` in mm and the damping ratio `z`:

```text
f_n              = sqrt(g / (d / 1000)) / (2 pi)                 about 15.76 / sqrt(d) Hz
isolation onset  = sqrt(2) * f_n
r                = woofer_f_low_hz / f_n
T                = sqrt((1 + (2 z r)^2) / ((1 - r^2)^2 + (2 z r)^2))
transmissibility = 20 log10(T) dB
level at f_n     = 20 log10(sqrt(1 + 4 z^2) / (2 z)) dB
recommended d    = 1000 g / (2 pi * woofer_f_low_hz / 2.5)^2 mm
```

The mass is already in the deflection, so it does not appear in `f_n`. The model has one vertical degree of freedom and a rigid
structure below. A real stud wall or rack has resonances of its own, and a bracket also rocks, so listen for the result.

## Command line

Run every command from the root of the checkout. Without a preset or an input, all safe presets are evaluated.

```sh
python3 -m garage_audio.speaker_mount_isolation_engine --preset metal_rack_bookshelf_buzz_notched
```

```text
WARN  metal_rack_bookshelf_buzz_notched
  mount             metal_storage_rack, 8 kg
  safety factor     no rated load given
  mount resonance   35.24 Hz, +20.0 dB at resonance
  isolates above    49.84 Hz
  transmissibility  +3.9 dB at 45 Hz
  pad deflection    0.2 mm, recommended 0.77 mm
  subsonic filter   18 Hz
  buzz notch        -6 dB at 35.242 Hz, Q 4
  limiter           -3 dBFS
  [MOUNT_RESONANCE_AMPLIFICATION_WARN]
  [STRUCTURAL_BUZZ_NOTCH_APPLIED]
  [CUT_ONLY_NO_BOOST_VERIFIED]
  - The mount amplifies vibration at 45 Hz. Fix it with softer pads: 0.767 mm of static deflection under this speaker.
  - The notch lowers the drive at the resonance. It does not improve the isolation.
  - The load safety was not verified: no rated load was given.

Read-only: nothing was changed and no sound was played. Rigging guidance is advisory: follow the ratings of the manufacturer and the local codes.
```

The CamillaDSP configuration of the same mount. Replace both device placeholders before you use it:

```sh
python3 -m garage_audio.speaker_mount_isolation_engine --preset metal_rack_bookshelf_buzz_notched --emit-yaml
```

```yaml
# Offline proposal: replace both device placeholders before you use it.
title: "Speaker mount isolation, cut-only"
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
      freq: 18.0
      order: 2
  structural_buzz_notch:
    type: Biquad
    parameters:
      type: Peaking
      freq: 35.242
      q: 4.0
      gain: -6.0
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -3.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, structural_buzz_notch, output_limiter]
```

An unsafe mount is refused with exit status 2, and no configuration is given out:

```sh
python3 -m garage_audio.speaker_mount_isolation_engine --preset unsafe_overloaded_wall_bracket
```

```text
refused: bracket_rated_load_kg: the safety factor 1.66667 is below 3 for wood_stud_wall_bracket; 18 kg needs a rating of 54 kg or more
```

Your own speaker. Options also replace single values of a `--preset`:

```sh
python3 -m garage_audio.speaker_mount_isolation_engine --speaker-mass-kg 12 --mount-type wood_stud_wall_bracket \
  --bracket-rated-load-kg 40 --pad-static-deflection-mm 3 --woofer-f-low-hz 55 --enclosure-type ported --fb-hz 52 --json
```

| Exit status | Meaning |
|---|---|
| 0 | The mount is not refused. The status can still be WARN, so read the notes |
| 2 | Refused, invalid values or wrong arguments: a message on stderr, and with `--json` a refusal is also an object on stdout |

## Presets

```sh
python3 -m garage_audio.speaker_mount_isolation_engine --list-presets
```

```text
concrete_sub_sorbothane_isolated     Ported subwoofer on a concrete floor, thick Sorbothane pads
metal_rack_bookshelf_buzz_notched    Bookshelf speaker on a metal rack with thin, almost rigid pads
wood_stud_wall_12in_pa_safe          12 inch PA speaker on a wall bracket rated for more than 3 times its mass
ceiling_joist_overhead_cabled_safe   Overhead speaker with a rating of 6 times its mass and a secondary safety cable
unsafe_overloaded_wall_bracket       REFUSED: wall bracket rated for only 1.67 times the mass
unsafe_overhead_no_safety_cable      REFUSED: overhead speaker without a secondary safety cable
unsafe_ported_subsonic_too_low       REFUSED: high-pass at 20 Hz for a port tuned to 40 Hz, which needs 30 Hz
```

| Preset | `f_n` | Transmissibility | Safety factor | Notch | Result |
|---|---|---|---|---|---|
| `concrete_sub_sorbothane_isolated` | 6.43 Hz | -19.3 dB | not given | none | PASS, exit 0 |
| `metal_rack_bookshelf_buzz_notched` | 35.24 Hz | +3.9 dB | not given | -6 dB at 35.2 Hz | WARN, exit 0 |
| `wood_stud_wall_12in_pa_safe` | 8.42 Hz | -24.5 dB | 3.33 | none | PASS, exit 0 |
| `ceiling_joist_overhead_cabled_safe` | 8.42 Hz | -26.5 dB | 6.00 | none | PASS, exit 0 |
| `unsafe_overloaded_wall_bracket` | | | | | refused, exit 2 |
| `unsafe_overhead_no_safety_cable` | | | | | refused, exit 2 |
| `unsafe_ported_subsonic_too_low` | | | | | refused, exit 2 |

## Flags

| Flag | Meaning |
|---|---|
| `VIBRATION_ISOLATION_EFFECTIVE` | Transmissibility of -6 dB or less at the lowest woofer frequency |
| `MOUNT_RESONANCE_AMPLIFICATION_WARN` | Transmissibility above 0 dB: the mount makes it worse |
| `STRUCTURAL_BUZZ_NOTCH_APPLIED` | The configuration has a cut at `f_n` |
| `STRUCTURAL_LOAD_SAFETY_VERIFIED` | The rated load you gave is enough for this mount type |
| `OVERHEAD_SAFETY_CABLE_VERIFIED` | You stated that an overhead speaker has its safety cable |
| `CUT_ONLY_NO_BOOST_VERIFIED` | No filter boosts, and the DSP linter has no finding |

## Safety bounds

- **Cut-only EQ.** The notch is -6 dB with a Q of 4 at `f_n`. It is used only if the mount amplifies and `f_n` is from 25 to
  200 Hz. It lowers the drive at the resonance and also takes some bass out of the music; softer pads are the real fix.
- **Limiter** always last, from -12.0 to -0.1 dBFS.
- **Subsonic high-pass** always on. A ported box needs `max(18.0, 0.75 x Fb)` Hz or more, because its cone is not held back
  below the port tuning `Fb`. The default is that floor, and 18 Hz for a sealed box.
- `--allow-overloaded-mount`, `--allow-missing-safety-cable` and `--allow-positive-eq-boost` exist only to be refused.
- Values outside their limits are refused, never adjusted. `--help` lists the limits.

## Tests

```sh
python3 -m unittest tests/speaker_mount_isolation_engine.py
```
