# SBIR front wall engine

Put a speaker 80 cm in front of a concrete wall and a part of the mid-bass disappears. The wall is not absorbing it: the sound that goes
backwards returns half a wavelength late and cancels the sound that goes forwards. This is **speaker-boundary interference response** (SBIR).
The engine calculates it for front wall, side wall and floor together, says where to put the speaker, and suggests a peak trim that only cuts.
The code is in `garage_audio/sbir_front_wall_engine.py` (standard library only).

It is read-only: it opens no device, uses no network, writes no file and applies nothing. **It is a calculation from the values you type in,
not a measurement.** Read the [limits of the model](#limits-of-the-model) too.

The [SBIR reflection advisor](sbir-reflection-advisor.md) judges distances alone, and also covers ceilings and workbenches. Use this engine for the
combined depth of three boundaries and for the trim.

## The physics

For the distance `d` from the acoustic center of the speaker to a surface, the reflection travels `2 d` further:

| | Formula | At 0.80 m |
|---|---|---|
| First null (quarter wave) | `c / (4 d)` | 107.2 Hz |
| First reinforcement peak (half wave) | `c / (2 d)` | 214.4 Hz |

The engine adds all three reflections to the direct sound with their phase, from 30 to 500 Hz:

```text
H(f) = 1 + sum( R / (1 + 2 d / d_ref) * exp(-j 2 pi f 2 d / c) )
```

`R` is the reflection coefficient. Typical values are 0.95 for bare concrete, 0.75 for drywall and 0.45 for 4-inch rockwool. `d_ref` is the
listening distance: the further away you sit, the closer the reflection comes to the level of the direct sound, and the deeper the null.

Concrete garages are hard on speakers because almost nothing is lost in the reflection. If two distances are similar, their nulls fall on the
same frequency and add up. The engine warns if two first nulls are within 15 % of each other.

## Closer to the wall is often better

The usual advice is to pull speakers out into the room. That does not remove the null, it moves it *down*:

| Acoustic center to front wall | First null | Where that is |
|---|---|---|
| 0.10 m | 857.5 Hz | Above the mid-bass: the speaker beams, and absorption works |
| 0.15 m | 571.7 Hz | The same; this is the limit for "flush" here |
| 0.50 m | 171.5 Hz | In the middle of the mid-bass |
| 0.80 m | 107.2 Hz | In the kick drum |
| 1.00 m | 85.8 Hz | Just above an 80 Hz crossover |
| 1.10 m | 78.0 Hz | Just below an 80 Hz crossover, where the subwoofer takes over |

Pulling out works only with more than 1.07 m for an 80 Hz crossover, in practice well more, as the null is broad and the crossover is not a wall.
Few garages have that space. At 0.15 m or less the null leaves the mid-bass at the top. Two things come with it:

- The walls lift the low end. The report shows this as "low-end lift" and does not trim it, since it is no interference peak. Match the levels
  of speaker and subwoofer by measurement.
- The distance counts from the acoustic center, roughly the front baffle for low frequencies. A deep cabinet cannot get to 0.15 m unless it is
  built into the wall. A port at the back needs room to breathe.

If the speaker cannot move, raise the crossover above the null, or absorb behind the speaker. Absorption makes the null shallower and leaves it
where it is. A 4-inch panel does little below about 200 Hz, so R 0.45 is optimistic for a null at 107 Hz.

## Never boost a null

The null is a cancellation, not a missing level. An equalizer feeds the direct sound and the reflection alike: with +6 dB both get 6 dB louder and
still cancel. What is left is four times the amplifier power and twice the cone excursion at that frequency, which can damage the woofer, and
a boost that is heard everywhere except at the null. So `allow_null_boost_eq` is refused, always.

A reinforcement peak is different: there the sum is too loud, and a cut lowers it. The engine cuts only local maxima above +2 dB, by the height of the
peak but not more than `max_peak_cut_db`, with a Q from 2 to 8, and at most the 8 highest. The filters overlap a little, so the sum can cut slightly more
than each alone.

## Examples

Run every command from the root of the checkout. The outputs are complete and unchanged.

### The classic 80 cm

This is the default preset:

```sh
python3 -m garage_audio.sbir_front_wall_engine
```

```text
SBIR front wall engine: classic_80cm_front_wall_107hz_null
  Boundary  distance     R   null Hz   peak Hz  null dB  peak dB
  front       0.80 m  0.95     107.2     214.4     -4.0     +2.7
  side        1.20 m  0.75      71.5     142.9     -2.2     +1.7
  floor       0.60 m  0.95     142.9     285.8     -4.9     +3.1
Combined, 30 to 500 Hz:
  Deepest null    -9.4 dB at 108.0 Hz
  Strongest peak  +3.8 dB at 268.5 Hz
  Low-end lift    +5.1 dB at 30 Hz
Flags:
  FRONT_WALL_SBIR_NULL_IN_PASSBAND
  NEVER_BOOST_SBIR_NULL
  BOUNDARY_PEAK_CUT_APPLIED
Recommendations:
  - Front wall: the null at 107.2 Hz is in the passband. Move the speaker flush, with d_front_m at most 0.15 m: the null goes above 571 Hz, where the speaker beams and absorption works.
  - Or raise sub_crossover_hz above 107.2 Hz, if the subwoofer plays that high without being heard as a separate source, or put 4-inch porous absorption directly behind the speaker. Absorption makes the null shallower and does not move it, and 4 inches do little below about 200 Hz: measure it.
  - Never boost the null at 108.0 Hz (-9.4 dB). A boost feeds direct sound and reflection alike, so the null stays; it wastes amplifier power and risks the woofer.
  - 1 cut-only peak trim(s) are suggested. Use them only where a measurement at the listening position shows the peak.
  - The walls lift the low end broadly, by +5.1 dB at 30 Hz. That is no interference peak and is not trimmed here: match the levels of speaker and subwoofer by measurement.
Cut-only peak trim:
  268.5 Hz  -3.84 dB  Q 2.87
Limiter: -1 dBFS
DSP linter: 0 violations, 0 warnings
Read-only: nothing was changed and no sound was played.
```

### The same speaker, flush

```sh
python3 -m garage_audio.sbir_front_wall_engine --preset flush_wall_mounted_optimal
```

```text
SBIR front wall engine: flush_wall_mounted_optimal
  Boundary  distance     R   null Hz   peak Hz  null dB  peak dB
  front       0.10 m  0.75     857.5    1715.0     -8.5     +4.2
  side        0.60 m  0.75     142.9     285.8     -3.6     +2.5
  floor       0.35 m  0.95     245.0     490.0     -7.1     +3.9
Combined, 30 to 500 Hz:
  Deepest null    -0.2 dB at 206.0 Hz
  Strongest peak  +1.8 dB at 312.0 Hz
  Low-end lift    +7.8 dB at 30 Hz
Flags:
  FLUSH_WALL_PLACEMENT_OPTIMAL
  SBIR_PASSBAND_CLEAN
Recommendations:
  - The front wall distance is at most 0.15 m: keep it. Leave a rear port room to breathe.
  - No null or peak of these three boundaries needs a correction.
  - The walls lift the low end broadly, by +7.8 dB at 30 Hz. That is no interference peak and is not trimmed here: match the levels of speaker and subwoofer by measurement.
Cut-only peak trim: none
Limiter: -1 dBFS
DSP linter: 0 violations, 0 warnings
Read-only: nothing was changed and no sound was played.
```

Here the woofer is 0.35 m above the bare floor. The position of the floor counts too: with `--d-floor-m 1.0` the same speaker is still flush, but no
longer clean.

### Three nulls on one frequency

```sh
python3 -m garage_audio.sbir_front_wall_engine --preset cubic_stacked_coincident_nulls_1m
```

```text
SBIR front wall engine: cubic_stacked_coincident_nulls_1m
  Boundary  distance     R   null Hz   peak Hz  null dB  peak dB
  front       1.00 m  0.95      85.8     171.5     -3.3     +2.4
  side        1.00 m  0.75      85.8     171.5     -2.5     +1.9
  floor       1.00 m  0.95      85.8     171.5     -3.3     +2.4
Combined, 30 to 500 Hz:
  Deepest null    -18.6 dB at 85.5 Hz
  Strongest peak  +5.5 dB at 171.5 Hz
  Low-end lift    +4.1 dB at 30 Hz
Flags:
  FRONT_WALL_SBIR_NULL_IN_PASSBAND
  COINCIDENT_BOUNDARY_NULLS_WARN
  NEVER_BOOST_SBIR_NULL
  BOUNDARY_PEAK_CUT_APPLIED
Recommendations:
  - Front wall: the null at 85.8 Hz is in the passband. Move the speaker flush, with d_front_m at most 0.15 m: the null goes above 571 Hz, where the speaker beams and absorption works.
  - Or raise sub_crossover_hz above 85.8 Hz, if the subwoofer plays that high without being heard as a separate source, or put 4-inch porous absorption directly behind the speaker. Absorption makes the null shallower and does not move it, and 4 inches do little below about 200 Hz: measure it.
  - Nulls are stacked: front and side, front and floor, side and floor. Make the distances differ, so that the nulls are more than 15 % apart.
  - Never boost the null at 85.5 Hz (-18.6 dB). A boost feeds direct sound and reflection alike, so the null stays; it wastes amplifier power and risks the woofer.
  - 2 cut-only peak trim(s) are suggested. Use them only where a measurement at the listening position shows the peak.
  - The walls lift the low end broadly, by +4.1 dB at 30 Hz. That is no interference peak and is not trimmed here: match the levels of speaker and subwoofer by measurement.
Cut-only peak trim:
  171.5 Hz  -5.50 dB  Q 2.07
  343.0 Hz  -5.50 dB  Q 4.13
Limiter: -1 dBFS
DSP linter: 0 violations, 0 warnings
Read-only: nothing was changed and no sound was played.
```

### Rockwool behind the speaker

```sh
python3 -m garage_audio.sbir_front_wall_engine --preset rockwool_treated_front_wall_damped
```

```text
SBIR front wall engine: rockwool_treated_front_wall_damped
  Boundary  distance     R   null Hz   peak Hz  null dB  peak dB
  front       0.80 m  0.45     107.2     214.4     -1.6     +1.4
  side        1.20 m  0.75      71.5     142.9     -2.2     +1.7
  floor       0.60 m  0.95     142.9     285.8     -4.9     +3.1
Combined, 30 to 500 Hz:
  Deepest null    -5.5 dB at 105.5 Hz
  Strongest peak  +4.0 dB at 278.5 Hz
  Low-end lift    +4.2 dB at 30 Hz
Flags:
  FRONT_WALL_SBIR_NULL_IN_PASSBAND
  NEVER_BOOST_SBIR_NULL
  BOUNDARY_PEAK_CUT_APPLIED
Recommendations:
  - Front wall: the null at 107.2 Hz is in the passband. Move the speaker flush, with d_front_m at most 0.15 m: the null goes above 571 Hz, where the speaker beams and absorption works.
  - Or raise sub_crossover_hz above 107.2 Hz, if the subwoofer plays that high without being heard as a separate source, or put 4-inch porous absorption directly behind the speaker. Absorption makes the null shallower and does not move it, and 4 inches do little below about 200 Hz: measure it.
  - Never boost the null at 105.5 Hz (-5.6 dB). A boost feeds direct sound and reflection alike, so the null stays; it wastes amplifier power and risks the woofer.
  - 1 cut-only peak trim(s) are suggested. Use them only where a measurement at the listening position shows the peak.
  - The walls lift the low end broadly, by +4.2 dB at 30 Hz. That is no interference peak and is not trimmed here: match the levels of speaker and subwoofer by measurement.
Cut-only peak trim:
  278.5 Hz  -3.99 dB  Q 3.15
Limiter: -1 dBFS
DSP linter: 0 violations, 0 warnings
Read-only: nothing was changed and no sound was played.
```

The null stays in the passband and gets shallower than the one of the classic preset, which has the same distances.

### The CamillaDSP snippet

```sh
python3 -m garage_audio.sbir_front_wall_engine --emit-yaml
```

```yaml
# Cut-only SBIR peak trim. Merge it into a complete CamillaDSP configuration; never boost a null.
filters:
  sbir_peak_cut_1:
    type: Biquad
    parameters:
      type: Peaking
      freq: 268.5
      gain: -3.84
      q: 2.87
  sbir_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names:
      - sbir_peak_cut_1
      - sbir_limiter
```

It has filters and a pipeline for the channels 0 and 1, and no devices: merge it into your own configuration and keep the limiter last. If the left
and the right speaker stand differently, calculate each on its own. Every snippet is checked with the
[DSP linter](dsp-linter.md) before it is printed, and has to pass without violations and warnings.

### Refusals

```sh
python3 -m garage_audio.sbir_front_wall_engine --preset unsafe_boost_sbir_null; echo "exit $?"
```

```text
refused: allow_null_boost_eq: refused. A boost feeds direct sound and reflection alike, so it cannot fill a cancellation null; it wastes amplifier power and risks the woofer
exit 2
```

```sh
python3 -m garage_audio.sbir_front_wall_engine --preset unsafe_limiter_0db; echo "exit $?"
```

```text
refused: limiter_db: 0 is refused, it must be at least -12 and at most -0.1 dBFS
exit 2
```

### Presets

```sh
python3 -m garage_audio.sbir_front_wall_engine --list-presets
```

```text
flush_wall_mounted_optimal
    Flush on a drywall front wall, woofer low over bare concrete: no null or peak that needs work
classic_80cm_front_wall_107hz_null
    Acoustic center 0.80 m in front of bare concrete: a null at 107 Hz
cubic_stacked_coincident_nulls_1m
    Front wall, side wall and floor all 1 m away: three nulls stacked at 86 Hz
rockwool_treated_front_wall_damped
    The classic position with an absorbing front wall, R 0.45: the same null, but shallower
unsafe_boost_sbir_null
    REFUSED: asks for a boost of the null
unsafe_limiter_0db
    REFUSED: a limiter at 0 dBFS
```

Every input has an option that overrides the preset, for example `--d-front-m 0.12 --r-front 0.75 --sub-crossover-hz 100`. `--json` prints the whole
report.

## Flags

| Flag | Meaning |
|---|---|
| `FRONT_WALL_SBIR_NULL_IN_PASSBAND` | The front wall null is between `sub_crossover_hz` and 300 Hz |
| `COINCIDENT_BOUNDARY_NULLS_WARN` | Two first nulls are within 15 % of the lower one |
| `NEVER_BOOST_SBIR_NULL` | The deepest null is -4 dB or lower |
| `BOUNDARY_PEAK_CUT_APPLIED` | The snippet has at least one cut. Nothing was applied to a device |
| `FLUSH_WALL_PLACEMENT_OPTIMAL` | The front wall distance is at most 0.15 m |
| `SBIR_PASSBAND_CLEAN` | None of the first four |

Flush and clean are separate: a flush speaker with a bad floor distance has the first without the second.

## Safety bounds

Anything outside is refused with a message on stderr and exit code 2. In Python it raises `SbirFrontWallError`.

| Input | Allowed |
|---|---|
| `allow_null_boost_eq` | Only false |
| `d_front_m`, `d_side_m`, `d_floor_m` | Above 0, at most 20 m |
| `d_ref_m` | Above 0 m |
| `r_front`, `r_side`, `r_floor` | 0.0 to 1.0 |
| `speed_of_sound_m_s` | 300 to 380 m/s |
| `sub_crossover_hz` | Above 0, at most 500 Hz |
| `max_peak_cut_db` | 0 dB or lower |
| `limiter_db` | -12.0 to -0.1 dBFS |

NaN, infinities and unknown presets are refused too.

## From Python

```python
from garage_audio.sbir_front_wall_engine import analyze_sbir

report = analyze_sbir(d_front_m=0.12, d_side_m=0.6, d_floor_m=0.35, r_front=0.75)
print(report['flags'], report['deepest_null_hz'], report['deepest_null_db'])
```

## Limits of the model

- The listener is taken to be straight away from each surface. For a side wall or the floor the real path difference is smaller, so that null is higher
  than calculated.
- `R` is the same for all frequencies, and the speaker radiates equally in all directions. Real absorbers do less at low frequencies, and real
  speakers send less treble backwards.
- The ceiling, the wall behind the listener, room modes and furniture are left out.
- A null deeper than calculated can be just outside 30 to 500 Hz. The report says so if the lowest level is at an end of the band.

Measure at the listening position before you build anything or load a filter.
