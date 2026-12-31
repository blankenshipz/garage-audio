# Floor and ceiling bounce engine guide

A speaker in a garage stands between two mirrors: a concrete floor and a ceiling. This engine calculates where their
reflections cancel and add up at your ears, where a rug has to lie, which woofer height is better, and one careful cut
for CamillaDSP. It **never boosts a null**.

The code is `garage_audio/floor_ceiling_bounce_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens
no audio device, plays nothing and changes no setting. It calculates from the values you type in and measures nothing.

## Quick start

Measure four lengths with a tape, in meters: floor to the center of the midwoofer, floor to your ears, floor to ceiling,
and speaker to listener along the floor. Run this from the top folder of the repository:

<!-- exit 0 -->
```sh
python3 -m garage_audio.floor_ceiling_bounce_engine --woofer-height-m 1.0 --ear-height-m 1.65 --horizontal-distance-m 2.5 --ceiling-height-m 2.7
```

```text
Floor and ceiling bounce: WARN
  woofer 1.00 m, ears 1.65 m, distance 2.50 m, ceiling 2.70 m, direct path 2.583 m
               path     delay   1st null     depth   1st peak    height  bounce at
  floor     3.643 m  3.090 ms   161.8 Hz  -10.1 dB   323.6 Hz   +4.5 dB     0.94 m
  ceiling   3.717 m  3.304 ms   151.3 Hz   -8.5 dB   302.6 Hz   +4.2 dB     1.55 m
  null separation 6.9%
  peak trim: -2.27 dB at 323.6 Hz, Q 1
  subsonic high-pass 20 Hz (sealed), limiter -1 dBFS
Flags:
  COINCIDENT_FLOOR_CEILING_NULL_WARN
  DEEP_CONCRETE_FLOOR_NULL_WARN
  CONSTRUCTIVE_BOUNCE_PEAK_TRIMMED
  NO_POSITIVE_NULL_FILL_BOOST_VERIFIED
Warnings:
  The first nulls at 162 Hz (floor) and 151 Hz (ceiling) are only 7% apart and add up to one deep hole.
  The bare floor cancels 10.1 dB at 162 Hz.
Notes:
  Move the woofer to 0.80 m: the nulls are then 43% apart.
  Floor treatment belongs 0.94 m from the speaker toward the listener, centered there. Ceiling treatment belongs at 1.55 m.
  The reflection factors are broadband estimates. Thin rugs and mats do little below a few hundred Hz, so measure.
  Set the device names and check with camilladsp --check before use.
Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn the volume down before you load a configuration, and raise it slowly.
```

| Option | Meaning | Accepted | Default |
|---|---|---|---|
| `--preset` | A ready-made position. Other options replace its values | see below | none |
| `--woofer-height-m` | Acoustic center of the midwoofer above the floor | above 0.1, below ceiling - 0.1 | required |
| `--ear-height-m` | Ears above the floor: about 1.65 standing, 1.05 seated | above 0.3, below ceiling - 0.1 | required |
| `--horizontal-distance-m` | Speaker to listener along the floor | above 0.3, up to 20 | required |
| `--ceiling-height-m` | Ceiling above the floor | 1.8 to 10 | required |
| `--floor-surface` | See [surfaces](#surfaces) | | `bare_concrete` |
| `--ceiling-surface` | See [surfaces](#surfaces) | | `painted_drywall` |
| `--speed-of-sound-mps` | About 331 at 0 C and 343 at 20 C | 300 to 400 | 343 |
| `--limiter-db` | Limiter at the end of the chain, dBFS | -12 to -0.1 | -1 |
| `--enclosure-type` | `sealed` or `ported` | | `sealed` |
| `--fb-hz` | Port tuning. Required for `ported`, refused for `sealed` | 10 to 120 | none |
| `--sub-hpf-hz` | Subsonic high-pass | 5 to 200 | 20 sealed, max(18, 0.75 * Fb) ported |

`--json` prints everything as JSON, also errors. `--emit-yaml` prints only the CamillaDSP configuration.
`--list-presets` prints the presets.

Exit status: `0` for a safe result, also with warnings, and `2` for invalid or unsafe values and wrong arguments.

## Comb filtering from the floor and ceiling

The reflection behaves as if it came from a mirrored speaker below the floor or above the ceiling. With the woofer at
height w, the ears at height e, the distance d and the ceiling at height h:

```text
direct       = sqrt(d^2 + (e - w)^2)
over floor   = sqrt(d^2 + (e + w)^2)
over ceiling = sqrt(d^2 + (2h - w - e)^2)
delta        = reflected - direct
```

The reflection arrives later by delta / c. Where this is half a period, at `c / (2 * delta)`, it cancels the direct sound:
the first null. Where it is a whole period, at `c / delta`, both add up: the first peak. The pattern repeats all the way
up, like the teeth of a comb. Roy Allison described how nearby boundaries put such dips into the bass and lower midrange
of loudspeakers, so it is often called the Allison effect.

How strong it is depends on the surface and on the longer way:

```text
r_eff = R * direct / reflected
peak  = 20 * log10(1 + r_eff)
null  = 20 * log10(max(0.001, 1 - r_eff))
```

The bounce is strongest when you stand far away, as both ways are then almost equally long.

### Surfaces

| Floor | R | Ceiling | R |
|---|---|---|---|
| `bare_concrete` | 0.97 | `painted_drywall` | 0.90 |
| `epoxy_concrete` | 0.95 | `open_rafters_insulation` | 0.55 |
| `rubber_anti_fatigue_mat` | 0.78 | `acoustic_cloud` | 0.35 |
| `heavy_shop_rug` | 0.65 | | |

R is one estimate for all frequencies. Real materials are not that simple: a thin rug or mat absorbs treble well and does
**little below a few hundred Hz**. The engine is therefore too kind to rugs where the first null is low.

## Why the middle of the wall is a bad height

If woofer and ears are together as far from the ceiling as from the floor, so that w + e = h, both reflections travel
equally far. Their first nulls then fall on the same frequency and make one deep hole instead of two mild dips. For
standing ears at 1.65 m below a 2.9 m ceiling this is a woofer at 1.25 m, just where a wall bracket is convenient.

<!-- exit 0 -->
```sh
python3 -m garage_audio.floor_ceiling_bounce_engine --preset mid_height_wall_mount_coincident_double_null_warn
```

```text
Floor and ceiling bounce: WARN
  woofer 1.35 m, ears 1.65 m, distance 3.00 m, ceiling 2.90 m, direct path 3.015 m
               path     delay   1st null     depth   1st peak    height  bounce at
  floor     4.243 m  3.579 ms   139.7 Hz  -10.2 dB   279.4 Hz   +4.6 dB     1.35 m
  ceiling   4.104 m  3.174 ms   157.5 Hz   -9.4 dB   315.1 Hz   +4.4 dB     1.66 m
  null separation 12.8%
  peak trim: -2.28 dB at 279.4 Hz, Q 1
  subsonic high-pass 20 Hz (sealed), limiter -1 dBFS
Flags:
  COINCIDENT_FLOOR_CEILING_NULL_WARN
  DEEP_CONCRETE_FLOOR_NULL_WARN
  CONSTRUCTIVE_BOUNCE_PEAK_TRIMMED
  NO_POSITIVE_NULL_FILL_BOOST_VERIFIED
Warnings:
  The first nulls at 140 Hz (floor) and 158 Hz (ceiling) are only 13% apart and add up to one deep hole.
  The bare floor cancels 10.2 dB at 140 Hz.
Notes:
  Move the woofer to 1.55 m: the nulls are then 43% apart.
  Floor treatment belongs 1.35 m from the speaker toward the listener, centered there. Ceiling treatment belongs at 1.66 m.
  The reflection factors are broadband estimates. Thin rugs and mats do little below a few hundred Hz, so measure.
  Set the device names and check with camilladsp --check before use.
Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn the volume down before you load a configuration, and raise it slowly.
```

First nulls within 15 % of each other give `COINCIDENT_FLOOR_CEILING_NULL_WARN`. The engine then tries every woofer height
from 0.3 m above the floor to 0.3 m below the ceiling in steps of 5 cm, with the same ears and distance, and recommends the
nearest one with nulls at least 35 % apart. If there is none, it says so: change the distance or the ear height.

The recommendation is about these two nulls alone. Check that the tweeter still points at your ears.

## Where to put the rug or mat

Only the spot where the sound hits the floor matters. It is not always halfway:

```text
floor bounce   = d * w / (w + e)
ceiling bounce = d * (h - w) / ((h - w) + (h - e))
```

Both are measured along the floor from the point below the woofer toward the listener. For the first example this is
0.94 m of 2.5 m. To place it:

1. Run a tape from below the woofer straight toward the place where you stand.
2. Mark the value under `bounce at`, and center the rug or anti-fatigue mat there.
3. Do it again for the other speaker. For the ceiling, mark the floor and go straight up for the panel.
4. Check with a mirror flat on the floor: from your ear position you see the woofer in it.

Use the thickest and largest piece that is safe to walk on, as thickness decides how low it works. Keep rugs away from
welding, grinding and hot parts, and do not make a trip hazard in front of the bench.

## Why Garage Audio never boosts a geometric null

- **It does not work.** The reflection gets the same boost as the direct sound, so they still cancel.
- **It costs a lot.** 10 dB more is ten times the amplifier power, and more cone excursion and distortion.
- **It hurts everywhere else.** The null exists at one spot. A step away the boost is simply too loud.

So the request itself is refused:

<!-- exit 2 -->
```sh
python3 -m garage_audio.floor_ceiling_bounce_engine --preset standing_workbench_concrete_floor_stand_mounted --boost-floor-bounce-null
```

```text
error: boost_floor_bounce_null: must be false. A boost cannot fill a geometric null, it only costs headroom and cone excursion
```

A peak is different, as a cut costs no headroom. The stronger of the first floor and ceiling peaks is lowered by half its
height, never by more than 3.5 dB, with a broad filter of Q 1. This happens only if the peak is above 2.5 dB and from 80
to 1200 Hz. It is half on purpose: the peak also moves when you do. Measure at your place and leave the trim out if it does
not help.

## Presets

<!-- exit 0 -->
```sh
python3 -m garage_audio.floor_ceiling_bounce_engine --list-presets
```

```text
Presets:
  standing_workbench_concrete_floor_stand_mounted    Stand-mounted speaker on bare concrete, heard standing at the workbench.
  mid_height_wall_mount_coincident_double_null_warn  Speaker halfway up the wall: floor and ceiling cancel at nearly the same frequency.
  high_wall_bracket_open_rafters_staggered           Speaker on a high bracket below open, insulated rafters.
  seated_shop_rug_damped_moderate                    Ported speaker, heard seated, with a heavy rug at the floor bounce and a cloud above.
  unsafe_boost_floor_bounce_null                     UNSAFE, always refused: asks to fill the floor null with a boost.
  unsafe_woofer_above_ceiling                        UNSAFE, refused: the woofer is above the ceiling.
```

The last two show what is refused, both with exit status 2:

<!-- exit 2 -->
```sh
python3 -m garage_audio.floor_ceiling_bounce_engine --preset unsafe_woofer_above_ceiling
```

```text
error: woofer_height_m: must be above 0.1 m and below 2.6 m, which is 0.1 m under the ceiling
```

## The CamillaDSP configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.floor_ceiling_bounce_engine --preset seated_shop_rug_damped_moderate --emit-yaml
```

```text
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:Loopback,1"
    format: S32LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:0"
    format: S32LE
filters:
  subsonic_highpass:
    type: Biquad
    parameters:
      type: Highpass
      freq: 30.0
      q: 0.7071
  bounce_peak_trim:
    type: Biquad
    parameters:
      type: Peaking
      freq: 629.558472
      q: 1.0
      gain: -1.88781
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, bounce_peak_trim, output_limiter]
```

This preset is a ported speaker tuned to 40 Hz, so its high-pass is at 0.75 * 40 = 30 Hz. To use a configuration, set your
device names, check it and turn the volume down before you load it:

```sh
python3 -m garage_audio.floor_ceiling_bounce_engine --preset seated_shop_rug_damped_moderate --emit-yaml > bounce.yml
camilladsp --check bounce.yml
```

It is for plain stereo. With a crossover, put the trim before it and keep a limiter on every output.

## Flags

| Flag | Meaning |
|---|---|
| `COINCIDENT_FLOOR_CEILING_NULL_WARN` | The first nulls are within 15 % |
| `BOUNCE_NULLS_WELL_STAGGERED` | They are further apart than that |
| `DEEP_CONCRETE_FLOOR_NULL_WARN` | The floor null is 10 dB or deeper on bare or epoxy concrete |
| `CONSTRUCTIVE_BOUNCE_PEAK_TRIMMED` | The configuration has the cut |
| `NO_POSITIVE_NULL_FILL_BOOST_VERIFIED` | No filter has a positive gain. In every safe result |

## Safety bounds

These always hold, or there is no configuration:

- The trim is from -3.5 to 0 dB, and there is no other gain.
- A subsonic high-pass comes first. A ported box needs `max(18, 0.75 * Fb)` Hz or higher, as below its tuning the port
  no longer holds the cone. A lower one is refused, and so is a ported box without its tuning.
- There is exactly one limiter. It is the last filter, at -12 to -0.1 dBFS.
- `volume_limit` is 0 dB.
- The [DSP linter](dsp-linter.md) passes with no violation and no warning.

Values out of range, NaN, infinities, texts and booleans in place of numbers, and unknown surfaces or enclosures are
refused.

## Limits of the model

- One woofer, one pair of ears, and two flat, parallel surfaces. Walls and the bench are left out: see the
  [SBIR and reflection advisor](sbir-reflection-advisor.md) and the
  [early-reflection engine](early-reflection-comb-filter-engine.md).
- The speaker is taken to radiate equally in all directions. Real ones send less treble to the floor and ceiling.
- Floor and ceiling are judged one at a time. Only the distance between their first nulls is compared.
- A car on the floor or a raised garage door is another surface. Calculate for the state in which you listen.
