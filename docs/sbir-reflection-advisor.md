# SBIR and reflection advisor

Sound that bounces off a wall, the floor or a workbench arrives a little later than the direct sound and cancels part of it. Behind a speaker
this digs a hole into the mid-bass, called speaker-boundary interference (SBIR). On a bare bench it turns the midrange into a comb. This
advisor calculates both for one speaker position and says what to move. The code is in `garage_audio/sbir_reflection_advisor.py` (standard
library only) and is used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it opens no file or device, does not use the network, plays nothing, writes nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

**It is an estimate from the distances you type in, not a measurement.** Read the [model limits](#model-limits--scope) too, above all for
side walls, floor and ceiling.

## What it solves

| Where | What you hear | What the advisor does |
|---|---|---|
| Speakers 0.4 to 1.4 m in front of a garage wall | Kick drums and bass lines without punch, whatever the EQ does | Finds the null and names the distances that avoid it |
| Speakers equally far from wall, side wall and floor | One deep hole instead of three shallow ones | Fails [coincident distances](#coincident-boundaries) |
| Monitors on a workbench, tool chest or desk | Hollow, phasey voices that change when you move your head | Calculates the [comb filter](#workbench-and-desk) of the surface |
| A garage that is cold in winter and hot in summer | A placement that was right in July and is not in January | Moves every null with the [air temperature](#speed-of-sound) |

Other pages look at the same reflections from another side:

- The [placement advisor](placement-advisor.md) takes the coordinates of a whole room and scores the stereo triangle too.
- [Room acoustics](room-acoustics.md) covers room modes and names the probable cause of a measured dip. It calls distances coincident within
  5 %; this advisor and the placement advisor use 15 %.
- The [treatment planner](treatment-planner.md) calculates absorbers, and the [crossover advisor](crossover-advisor.md) the way to a subwoofer.

## Quickstart

Run every command from the root of the checkout. This is the preset for speakers close to the wall, with a subwoofer:

```sh
python3 -m garage_audio.sbir_reflection_advisor --preset flush-wall-with-sub-pass; echo "exit $?"
```

```text
Boundary and bench reflections: PASS
  Speed of sound     343.2 m/s at 20 C
  Front wall         0.2 m, nulls 429, 1287, 2145 Hz, peak 858 Hz, flush
  Side wall          2.6 m, nulls 33, 99, 165 Hz, peak 66 Hz, pulled out
  Floor              1.5 m, nulls 57, 172, 286 Hz, peak 114 Hz, pulled out
  Ceiling            2 m, nulls 43, 129, 215 Hz, peak 86 Hz, pulled out
  Possible cut       Lowshelf 214.5 Hz, Q 0.7, -3 dB
  Possible cut       Peaking 85.8 Hz, Q 2, -3 dB
  Possible cut       Peaking 114.4 Hz, Q 2, -3 dB
  Limiter            -1 dBFS
Checks:
  [PASS] FLUSH_PLACEMENT: The front wall at 0.2 m has its first null at 429 Hz. At 0.30 m or less that is at the top of the mid-bass or higher.
  [PASS] NULL_BELOW_BAND: The side wall at 2.6 m has its first null at 33 Hz, below the critical band from 80 Hz. The next, narrower one is at 99 Hz. At a seat that is not straight away from the side wall the real null is higher, so measure it.
  [PASS] NULL_BELOW_BAND: The floor at 1.5 m has its first null at 57 Hz, below the critical band from 80 Hz. The next, narrower one is at 172 Hz. At a seat that is not straight away from the floor the real null is higher, so measure it.
  [PASS] NULL_BELOW_BAND: The ceiling at 2 m has its first null at 43 Hz, below the critical band from 80 Hz. The next, narrower one is at 129 Hz. At a seat that is not straight away from the ceiling the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.
Not judged:
  - workbench: no bench or desk is given.
Equalizer:
  - Never boost a quarter-wave null with an equalizer. The reflection gets the same boost as the direct sound, so they still cancel.
  - A boost only wastes amplifier headroom and adds cone excursion and distortion. Move the speaker, change the crossover or absorb the reflection.
  - Use a suggested cut only where a measurement at the seat shows too much level, and leave the limiter in place.
Assumptions:
  - Every surface is large, flat and rigid, and the listener is straight away from it. For side walls, floor and ceiling the real null is higher, so one that is judged to be below the band can still be in it.
  - Distances are from the acoustic center of the woofer, which is near the front of the cabinet.
  - Only the first null of a surface is judged; the higher ones are narrower and weaker.
  - Room modes, the baffle step and the directivity of the speaker are not counted.
  - The surface losses are typical midrange values, not measurements.
Read-only: nothing was changed. This is an estimate from stated values and does not replace a measurement. Turn the amplifiers off before you move a speaker, secure stands and wall mounts against falling, and start again at a low volume.
exit 0
```

From here on, the sections `Equalizer` and `Assumptions` and the safety note at the end of the output are left out. They are the same each
time.

For your own garage, measure from the **acoustic center of the woofer**, which is near the front of the cabinet, and not from its back. A
cabinet that is 0.25 m deep and touches the wall is therefore at about 0.25 m.

## Presets

| Preset | Setup | Status |
|---|---|---|
| `flush-wall-with-sub-pass` | 0.20 m from the front wall, 80 Hz crossover | `PASS` |
| `mid-bass-wall-null-warn` | On stands 0.85 m in front of the wall | `WARN` |
| `coincident-corner-null-fail` | 0.95, 1.00 and 0.98 m from front wall, side wall and floor | `FAIL` |
| `bare-steel-workbench-comb-fail` | Monitors directly on a bare steel bench | `FAIL` |
| `angled-stands-front-edge-pass` | Tilted stands at the front edge, with an angled absorber | `PASS` |
| `cold-garage-front-wall-warn` | 0.84 m from the wall at 0 C | `WARN` |

`--list-presets` prints them, and with `--json` also their values. Every other option replaces a value of the preset. `--path-diff-m`
replaces the whole bench geometry of a preset. A value of a preset cannot be taken away, only replaced.

### A null in the mid-bass

```sh
python3 -m garage_audio.sbir_reflection_advisor --preset mid-bass-wall-null-warn; echo "exit $?"
```

```text
Boundary and bench reflections: WARN
  Speed of sound     343.2 m/s at 20 C
  Front wall         0.85 m, nulls 101, 303, 505 Hz, peak 202 Hz, mid bass
  Side wall          1.6 m, nulls 54, 161, 268 Hz, peak 107 Hz, pulled out
  Possible cut       Peaking 201.9 Hz, Q 2, -3 dB
  Limiter            -1 dBFS
Checks:
  [WARN] NULL_IN_MID_BASS: The front wall at 0.85 m has its first null at 101 Hz, in the critical band from 80 to 300 Hz.
  [PASS] NULL_BELOW_BAND: The side wall at 1.6 m has its first null at 54 Hz, below the critical band from 80 Hz. The next, narrower one is at 161 Hz. At a seat that is not straight away from the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.
Not judged:
  - floor: the distance is not given.
  - ceiling: the distance is not given.
  - workbench: no bench or desk is given.
Recommendations:
  - Move the speaker to 0.30 m or less from the front wall, or to 1.44 m or more. Absorption is not practical below 120 Hz: it would have to be 0.85 m deep, and thin foam does nothing. Never boost the null.
exit 0
```

The same speakers moved back to the wall pass:

```sh
python3 -m garage_audio.sbir_reflection_advisor --preset mid-bass-wall-null-warn --front-wall-m 0.2; echo "exit $?"
```

```text
Boundary and bench reflections: PASS
  Speed of sound     343.2 m/s at 20 C
  Front wall         0.2 m, nulls 429, 1287, 2145 Hz, peak 858 Hz, flush
  Side wall          1.6 m, nulls 54, 161, 268 Hz, peak 107 Hz, pulled out
  Possible cut       Lowshelf 214.5 Hz, Q 0.7, -3 dB
  Possible cut       Peaking 107.3 Hz, Q 2, -3 dB
  Limiter            -1 dBFS
Checks:
  [PASS] FLUSH_PLACEMENT: The front wall at 0.2 m has its first null at 429 Hz. At 0.30 m or less that is at the top of the mid-bass or higher.
  [PASS] NULL_BELOW_BAND: The side wall at 1.6 m has its first null at 54 Hz, below the critical band from 80 Hz. The next, narrower one is at 161 Hz. At a seat that is not straight away from the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.
Not judged:
  - floor: the distance is not given.
  - ceiling: the distance is not given.
  - workbench: no bench or desk is given.
exit 0
```

### Three nulls on top of each other

```sh
python3 -m garage_audio.sbir_reflection_advisor --preset coincident-corner-null-fail; echo "exit $?"
```

```text
Boundary and bench reflections: FAIL
  Speed of sound     343.2 m/s at 20 C
  Front wall         0.95 m, nulls 90, 271, 452 Hz, peak 181 Hz, crossover overlap
  Side wall          1 m, nulls 86, 257, 429 Hz, peak 172 Hz, crossover overlap
  Floor              0.98 m, nulls 88, 263, 438 Hz, peak 175 Hz, crossover overlap
  Possible cut       Peaking 175.7 Hz, Q 2, -6 dB
  Limiter            -1 dBFS
Checks:
  [WARN] NULL_AT_CROSSOVER: The front wall at 0.95 m has its first null at 90 Hz, within 25 % of the crossover at 80 Hz.
  [WARN] NULL_AT_CROSSOVER: The side wall at 1 m has its first null at 86 Hz, within 25 % of the crossover at 80 Hz.
  [WARN] NULL_AT_CROSSOVER: The floor at 0.98 m has its first null at 88 Hz, within 25 % of the crossover at 80 Hz.
  [FAIL] COINCIDENT_MID_BASS_NULLS: Front wall, floor and side wall are within 5.0 % of the same distance, so 3 nulls stack up at 86 to 90 Hz, in the band that matters most.
Not judged:
  - ceiling: the distance is not given.
  - workbench: no bench or desk is given.
Recommendations:
  - Place the speaker asymmetrically: make each distance to front wall, floor and side wall at least 1.3 times the next shorter one, and take at least one of them out of the mid-bass.
  - Move the speaker to 0.30 m or less from the front wall, or to 1.44 m or more. Absorption is not practical below 120 Hz: it would have to be 0.95 m deep, and thin foam does nothing. Never boost the null.
  - Move the speaker to 0.30 m or less from the side wall, or to 1.44 m or more. At a seat that is not straight away from the side wall the real null is higher, so measure it. Or raise the crossover to 115 Hz or more, then judge again. Absorption is not practical below 120 Hz: it would have to be 1.00 m deep, and thin foam does nothing. Never boost the null.
  - Change the height of the speaker to 0.30 m or less from the floor, or to 1.44 m or more. At a seat that is not straight away from the floor the real null is higher, so measure it. Or raise the crossover to 117 Hz or more, then judge again. Absorption is not practical below 120 Hz: it would have to be 0.98 m deep, and thin foam does nothing. Never boost the null.
exit 1
```

### A bare steel workbench

```sh
python3 -m garage_audio.sbir_reflection_advisor --preset bare-steel-workbench-comb-fail; echo "exit $?"
```

```text
Boundary and bench reflections: FAIL
  Speed of sound     343.2 m/s at 20 C
  Front wall         0.25 m, nulls 343, 1030, 1716 Hz, peak 686 Hz, flush
  Side wall          1.6 m, nulls 54, 161, 268 Hz, peak 107 Hz, pulled out
  Bench              bare_steel, 0.32 ms late, -1.6 dB
  Comb notches       1549, 4647, 7744, 10842, 13940 Hz
  Possible cut       Lowshelf 171.6 Hz, Q 0.7, -3 dB
  Possible cut       Peaking 107.3 Hz, Q 2, -3 dB
  Limiter            -1 dBFS
Checks:
  [PASS] FLUSH_PLACEMENT: The front wall at 0.25 m has its first null at 343 Hz. At 0.30 m or less that is at the top of the mid-bass or higher.
  [PASS] NULL_BELOW_BAND: The side wall at 1.6 m has its first null at 54 Hz, below the critical band from 80 Hz. The next, narrower one is at 161 Hz. At a seat that is not straight away from the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.
  [FAIL] STRONG_BENCH_REFLECTION: The bench reflection (bare_steel) arrives 0.32 ms late at -1.6 dB, with comb notches from 1549 Hz, every 3098 Hz. This smears voices and the stereo image.
Not judged:
  - floor: the distance is not given.
  - ceiling: the distance is not given.
Recommendations:
  - Raise the speaker on an isolation stand and tilt it toward the ears. Pull it to the front edge of the bench: the reflection falls off if the bench ends less than 0.18 m in front of the speaker. Or cover the reflection point. Enough at this geometry: angled absorber. An equalizer cannot remove a comb filter.
exit 1
```

### Angled stands at the front edge

```sh
python3 -m garage_audio.sbir_reflection_advisor --preset angled-stands-front-edge-pass; echo "exit $?"
```

```text
Boundary and bench reflections: PASS
  Speed of sound     343.2 m/s at 20 C
  Front wall         0.25 m, nulls 343, 1030, 1716 Hz, peak 686 Hz, flush
  Side wall          1.7 m, nulls 50, 151, 252 Hz, peak 101 Hz, pulled out
  Bench              angled_absorber, 0.87 ms late, -14.5 dB
  Comb notches       575, 1724, 2873, 4023, 5172 Hz
  Possible cut       Lowshelf 171.6 Hz, Q 0.7, -3 dB
  Possible cut       Peaking 100.9 Hz, Q 2, -3 dB
  Limiter            -1 dBFS
Checks:
  [PASS] FLUSH_PLACEMENT: The front wall at 0.25 m has its first null at 343 Hz. At 0.30 m or less that is at the top of the mid-bass or higher.
  [PASS] NULL_BELOW_BAND: The side wall at 1.7 m has its first null at 50 Hz, below the critical band from 80 Hz. The next, narrower one is at 151 Hz. At a seat that is not straight away from the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.
  [PASS] BENCH_REFLECTION_WEAK: The bench reflection (angled_absorber) arrives 0.87 ms late at -14.5 dB, too weak for a clear comb filter.
Not judged:
  - floor: the distance is not given.
  - ceiling: the distance is not given.
exit 0
```

The path difference is larger than before, so the first notch is lower. What makes it pass is the level: the angled absorber takes away
12 dB, and a reflection that is 14.5 dB down can hardly cancel anything.

### A cold garage

```sh
python3 -m garage_audio.sbir_reflection_advisor --preset cold-garage-front-wall-warn; echo "exit $?"
```

```text
Boundary and bench reflections: WARN
  Speed of sound     331.3 m/s at 0 C
  Front wall         0.84 m, nulls 99, 296, 493 Hz, peak 197 Hz, crossover overlap
  Side wall          1.6 m, nulls 52, 155, 259 Hz, peak 104 Hz, pulled out
  Possible cut       Peaking 197.2 Hz, Q 2, -3 dB
  Limiter            -1 dBFS
Checks:
  [WARN] NULL_AT_CROSSOVER: The front wall at 0.84 m has its first null at 99 Hz (102 Hz at 20 C), within 25 % of the crossover at 80 Hz.
  [PASS] NULL_BELOW_BAND: The side wall at 1.6 m has its first null at 52 Hz (54 Hz at 20 C), below the critical band from 80 Hz. The next, narrower one is at 155 Hz. At a seat that is not straight away from the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.
Not judged:
  - floor: the distance is not given.
  - ceiling: the distance is not given.
  - workbench: no bench or desk is given.
Recommendations:
  - Move the speaker to 0.30 m or less from the front wall, or to 1.39 m or more. Absorption is not practical below 120 Hz: it would have to be 0.84 m deep, and thin foam does nothing. Never boost the null.
exit 0
```

At 20 C the same distance gives 102 Hz, just outside the crossover region, which ends at 100 Hz. Both are warnings, but the advice differs:
the colder the air, the shorter the distance that counts as pulled out.

### JSON

`--json` prints the whole [report](#report). This shows its equalizer part:

```sh
python3 -m garage_audio.sbir_reflection_advisor --preset mid-bass-wall-null-warn --json | python3 -c 'import json, sys; report = json.load(sys.stdin); print(json.dumps({"status": report["status"], "suggestions": report["eq"]["suggestions"], "skipped": report["eq"]["skipped"], "camilladsp_filters": report["eq"]["camilladsp_filters"]}, indent=2))'
```

```json
{
  "status": "WARN",
  "suggestions": [
    {
      "type": "Peaking",
      "freq_hz": 201.9,
      "q": 2.0,
      "gain_db": -3.0,
      "boundaries": [
        "front_wall"
      ]
    }
  ],
  "skipped": [
    "side wall: the peak at 107 Hz is next to a null of the front wall, where a cut would make the dip deeper."
  ],
  "camilladsp_filters": {
    "sbir_cut_1": {
      "type": "Biquad",
      "parameters": {
        "type": "Peaking",
        "freq": 201.9,
        "q": 2.0,
        "gain": -3.0
      }
    },
    "sbir_limiter": {
      "type": "Limiter",
      "parameters": {
        "clip_limit": -1.0,
        "soft_clip": false
      }
    }
  }
}
```

`camilladsp_filters` is a proposal and is never applied.

### A refused value

```sh
python3 -m garage_audio.sbir_reflection_advisor --front-wall-m 1 --limiter-dbfs 0; echo "exit $?"
```

```text
error: limiter_dbfs: must be a finite number from -12 to -0.1 dBFS
exit 2
```

### From Python

```python
from garage_audio.sbir_reflection_advisor import audit_reflections

report = audit_reflections(front_wall_m=0.85, side_wall_m=1.6, sub_crossover_hz=80)
print(report.status, round(report.boundaries[0].first_null_hz, 1), report.boundaries[0].pullout_distance_m)
```

```text
WARN 100.9 1.44
```

An invalid value raises `SbirReflectionAdvisorError`, a `ValueError` with `code` and `message`. `report.to_dict()` is the JSON report.

## Options

At least one boundary distance or a bench is required. The Python names are the same with underscores, for example `front_wall_m`.

| Option | Range | Meaning |
|---|---|---|
| `--preset` | [see above](#presets) | Start from these values |
| `--front-wall-m`, `--side-wall-m`, `--floor-m`, `--ceiling-m` | 0.02 to 30 m | Acoustic center of the woofer to the wall behind it, the nearer side wall, the floor and the ceiling |
| `--temperature-c` | -40 to 60 C, default 20 | Air temperature |
| `--sub-crossover-hz` | 40 to 200 Hz | Crossover to a subwoofer. Without it the speaker plays the bass alone |
| `--speaker-height-m`, `--ear-height-m` | 0.01 to 3 m | Heights **above the bench**. Only together with the distance below |
| `--horizontal-distance-m` | 0.1 to 10 m | Speaker to ears along the bench |
| `--path-diff-m` | 0.00001 to 15 m | How much longer the reflected path is, **instead of** the three values above |
| `--direct-distance-m` | 0.1 to 15 m | Speaker to ears. Only with `--path-diff-m` |
| `--surface` | [see below](#surfaces) | Default `bare_steel`, the strongest reflection. Only with a bench |
| `--limiter-dbfs` | -12.0 to -0.1 dBFS, default -1 | Limiter ceiling of the proposal |
| `--json` | | Print JSON |
| `--list-presets` | | Print the presets and exit |

A height of 0 is refused, because a speaker has no acoustic center in the bench itself. Type in the height of the woofer or tweeter.

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL` |
| 2 | Invalid value or wrong option, with one `error:` line on stderr |

## Formulas

### Speed of sound

```text
c(T) = 331.3 * sqrt(1 + T / 273.15)          in m/s, with T in C
```

Cold air is slower, so every null moves down. For a wall at 0.84 m and a crossover at 80 Hz:

| Air | `c` | First null | Pulled out from |
|---|---|---|---|
| -20 C | 318.9 m/s | 94.9 Hz | 1.33 m |
| -10 C | 325.2 m/s | 96.8 Hz | 1.36 m |
| 0 C | 331.3 m/s | 98.6 Hz | 1.39 m |
| 20 C | 343.2 m/s | 102.1 Hz | 1.44 m |
| 35 C | 351.9 m/s | 104.7 Hz | 1.47 m |

That is about 0.2 % per degree: enough to push a borderline placement over a limit, but no reason to move speakers twice a year. Place them
for the hottest day, because the pull-out distance is longest then. The [environment advisor](environment-advisor.md) has more on heat and
cold.

### Quarter-wave nulls and half-wave peaks

For a speaker at the distance `d` from a surface, the reflection travels `2 d` further:

```text
nulls = (2 k + 1) * c / (4 d)                k = 0, 1, 2: the first null and its 3rd and 5th multiple
peaks = k * c / (2 d)                        k = 1, 2, 3
```

At a quarter wavelength the reflection is half a period late and cancels. At half a wavelength it is a whole period late and adds up to 6 dB.
At 20 C, with a crossover at 80 Hz:

| Distance | Nulls | First peak | Zone |
|---|---|---|---|
| 0.20 m | 429, 1287, 2145 Hz | 858 Hz | `flush` |
| 0.30 m | 286, 858, 1430 Hz | 572 Hz | `flush` |
| 0.50 m | 172, 515, 858 Hz | 343 Hz | `mid_bass` |
| 0.85 m | 101, 303, 505 Hz | 202 Hz | `mid_bass` |
| 1.00 m | 86, 257, 429 Hz | 172 Hz | `crossover_overlap` |
| 1.44 m | 60, 179, 298 Hz | 119 Hz | `pulled_out` |
| 2.00 m | 43, 129, 215 Hz | 86 Hz | `pulled_out` |

Only the first null decides the zone:

| Zone | Rule | Status |
|---|---|---|
| `flush` | At most 0.30 m | `PASS` |
| `crossover_overlap` | Null within 25 % of the crossover, where speaker and subwoofer both play | `WARN` |
| `mid_bass` | Null in the critical band: 60 to 300 Hz, or from the crossover to 300 Hz if that is higher than 60 Hz | `WARN` |
| `pulled_out` | Null below these ranges | `PASS` |
| `above_mid_bass` | Null above 300 Hz, although it is more than 0.30 m away. Only in hot air | `PASS` |

**`pulled_out` without a subwoofer is not free of trouble.** A null below 60 Hz passes, but a full-range speaker still has the hole there.

### Coincident boundaries

```text
coincident if |d1 - d2| / max(d1, d2) <= 0.15
```

Each surface alone makes one dip. At nearly the same distance the dips fall on the same frequency and become one deep hole. A group holds only
surfaces that are all this close to each other, so three distances in a chain can form two groups.

| Group | Status |
|---|---|
| Two or more nulls in the critical band or at the crossover | `FAIL` |
| Fewer than two of them | `WARN` |
| All nulls below the crossover region of a subwoofer | `PASS` |

A flush or pulled-out surface next to one critical null therefore warns, but cannot make it fail. Two surfaces are judged as strictly as three;
the message says how many nulls stack up.

### Workbench and desk

For the heights `hs` of the speaker and `he` of the ears above the bench and the horizontal distance `h`:

```text
direct    = sqrt(h^2 + (he - hs)^2)
reflected = sqrt(h^2 + (he + hs)^2)          the path from a mirror image of the speaker below the bench
delta     = reflected - direct
delay     = delta / c
notches   = (2 k + 1) * c / (2 delta)        spaced c / delta apart
point     = h * hs / (hs + he)               where the bench reflects, in front of the speaker
level     = -20 log10(reflected / direct) + surface loss
```

With 0.12 m, 0.42 m and 0.80 m, `direct` is 0.854 m, `reflected` 0.965 m and `delta` 0.111 m. The first notch is at 1549 Hz, in the middle of
the voice range, and the next ones follow every 3098 Hz.

| Reflection within 10 ms | Status |
|---|---|
| -6 dB or more | `FAIL` |
| -10 dB or more | `WARN` |
| Below -10 dB | `PASS` |

A first notch above 20 kHz passes. So does a reflection that is later than 10 ms: it is not judged here, but it can still be heard as an echo
or as part of the [room decay](room-decay.md).

### Surfaces

The loss is a **typical value for the midrange, not a measurement**. A thin mat does less at 500 Hz than at 5 kHz. For the geometry of the
bench preset, this is what each surface gives, with notches and peaks relative to the direct sound:

| `--surface` | Loss | Reflection | Notches | Peaks | Status |
|---|---|---|---|---|---|
| `bare_steel`, `concrete` | 0.5 dB | -1.6 dB | -15.7 dB | +5.3 dB | `FAIL` |
| `laminate`, `hardwood` | 1.0 dB | -2.1 dB | -13.5 dB | +5.1 dB | `FAIL` |
| `plywood` | 1.5 dB | -2.6 dB | -11.9 dB | +4.8 dB | `FAIL` |
| `rubber_mat` | 4.5 dB | -5.6 dB | -6.5 dB | +3.7 dB | `FAIL` |
| `padded_felt` | 8.0 dB | -9.1 dB | -3.8 dB | +2.6 dB | `WARN` |
| `angled_absorber` | 12.0 dB | -13.1 dB | -2.2 dB | +1.7 dB | `PASS` |

### Absorber thickness

A porous absorber works where the air moves, and at a rigid wall it does not. The air moves most a quarter wavelength in front of it:

```text
flat on the wall = lambda / 4 = c / (4 f)
spaced panel     = lambda / 8 of material + lambda / 8 of air behind it
```

| Null | Flat on the wall | Panel + air gap | Practical |
|---|---|---|---|
| 300 Hz | 0.29 m | 0.14 m + 0.14 m | Yes |
| 200 Hz | 0.43 m | 0.21 m + 0.21 m | Yes |
| 120 Hz | 0.72 m | 0.36 m + 0.36 m | Just |
| 100 Hz | 0.86 m | 0.43 m + 0.43 m | No |

**Below 120 Hz the advisor calls it impractical.** At its null, `lambda / 4` is the distance to the wall itself, so the absorber would fill all the
space behind the speaker. These are depths for full effect; a thinner panel does less, and thin foam does nothing in the bass.

## Why only cuts

**Never boost a quarter-wave null.** It is a cancellation, not a lack of output: the reflection gets the same boost as the direct sound, and
they cancel just as before. A boost of 6 dB takes four times the amplifier power, adds cone excursion and distortion, and can drive the system
into its limiter, while the hole stays.

Repair a null in this order:

1. **Placement.** Closer than 0.30 m, or far enough away. It costs nothing.
2. **Crossover.** Let a subwoofer play the range of the null from another place.
3. **Absorption.** Only from about 120 Hz up.

What an equalizer can do is to take away *too much* level. The advisor suggests only these, and only for use where a measurement at the seat
shows the excess:

| Filter | For | Frequency | Q |
|---|---|---|---|
| `Lowshelf` | Gain of surfaces at 0.30 m or less | `c / (8 d)`, at most 500 Hz | 0.7 |
| `Peaking` | First half-wave peak of another surface, up to 500 Hz | `c / (2 d)` | 2 |

- Both take 3 dB for one surface, 4.5 dB for two and 6 dB for more.
- Nothing is suggested below the crossover, or within 10 % of one of the three reported nulls of another surface: a cut there would make the
  dip deeper. `eq.skipped` in the JSON report gives the reason.
- **Every suggestion passes `assert_cut_only()`**, which refuses any gain above 0 dB, a value that is not finite, an unsafe Q or frequency, and
  a limiter outside -12.0 to -0.1 dBFS. The limiter is always part of the proposal.

This is the cut-only rule of the whole project: see [safety invariants](guides/safety-invariants.md) and
[what to do instead of a boost](guides/rew-and-autoeq-interop.md#what-to-do-instead-of-a-boost).

## Playbook

**Turn the amplifiers off before you move a speaker, and secure stands and wall mounts against falling.** See the
[mounting advisor](mounting-advisor.md). Keep speakers and cables clear of the garage door and its tracks.

### Speakers and walls

1. **Choose flush or pulled out, and avoid the middle.** Flush is 0.30 m or less. Pulled out depends on the crossover, at 20 C:

   | Crossover | Pulled out from |
   |---|---|
   | None | 1.44 m |
   | 60 Hz | 1.91 m |
   | 80 Hz | 1.44 m |
   | 100 Hz | 1.15 m |
   | 120 Hz | 0.96 m |

2. **In most garages flush is the practical choice**, because 1.44 m behind a speaker takes a lot of floor. Expect more bass from the wall, and cut it if a
   measurement shows it. Leave a rear port the free space that its maker asks for.
3. **Make the distances unequal.** Each should be at least 1.3 times the next shorter one, for example 0.20 m to the front wall, 0.90 m to the
   side wall and 1.20 m to the floor. This staggers the nulls but does not remove them: with an 80 Hz crossover, the side wall and the floor
   of this example still warn. Two shallow dips are easier to live with than one deep hole.
4. **Raise the crossover if the null is only just above it**, but not above 120 Hz, where you begin to hear where the subwoofer stands. Check
   that with the [crossover advisor](crossover-advisor.md).
5. **Absorb what is left above 120 Hz.** See [how to build panels](guides/diy-acoustic-panels.md).

### Speakers on a bench or desk

1. **Pull the speaker to the front edge.** The reflection point is `h * hs / (hs + he)` in front of the speaker, 0.18 m in the bench preset. If
   the bench ends before that, this reflection is gone. The advisor assumes a bench without an end, so then leave the bench out.
2. **Raise it on a stand or riser and tilt it to the ears.** This moves the reflection point further forward, which makes step 1 easier, and
   aims less treble at the bench. Height alone does not make the reflection much weaker.
3. **Isolate it.** Soft feet or a separate stand keep the bench and the tools on it from rattling. That is another problem than the comb, and
   the [vibration advisor](vibration-advisor.md) covers it.
4. **Cover the reflection point** with thick felt or an angled absorber. A thin rubber mat is not enough in the bench preset. Keep absorbers
   away from welding, grinding sparks and heaters.
5. **Do not equalize a comb filter.** Its notches move with every movement of your head.

### Check it

Measure at the seat before and after, with a calibrated microphone such as a UMIK-1 and REW, one speaker at a time and at a moderate level:

1. Look for the first null near the calculated frequency.
2. Move the speaker by 0.1 to 0.2 m and measure again. A boundary null moves with the speaker. A room mode stays where it is.
3. For the bench, cover it with a thick blanket and compare. What changes comes from the bench.
4. Only then think about cuts. [Measure, improve, verify](guides/measure-improve-verify.md) shows the way through Garage Audio.

## Report

| Field | Content |
|---|---|
| `status`, `ok` | The worst finding; `ok` is false only for `FAIL` |
| `inputs`, `preset` | The values used. Given again, `inputs` lead to the same judgement |
| `speed_of_sound_mps`, `critical_band_hz`, `crossover_overlap_hz` | The basis of the judgement |
| `boundaries` | Per surface: `nulls_hz`, `peaks_hz`, `first_null_at_20c_hz`, `zone`, `critical`, `pullout_distance_m`, `absorber` |
| `coincident_groups` | Surfaces at nearly the same distance, their nulls, `spread` and `severity` |
| `bench` | Distances, delay, notches, level and `reflection_point_m`; `null` without a bench |
| `eq` | `suggestions`, `skipped`, `limiter_dbfs`, `camilladsp_filters` and `warnings` |
| `findings` | `code`, `category`, `severity`, `message` and `recommendation` of each check |
| `recommendations`, `warnings`, `violations` | The same as lists of texts, the failures first in `recommendations` |
| `not_judged` | What was not given. **It never counts as passed** |
| `assumptions`, `safety_note` | What the model takes for granted |

## Model Limits & Scope

**Free field and one bounce.** Every surface is treated as an infinite mirror, and each reflection as one image of the speaker behind it. Real
surfaces end, have doors and shelves, and scatter. A bench reflects the bass less than calculated because it is small against the wavelength.

**The listener is straight away from the surface.** That is right for the wall behind the speaker. For side walls, floor and ceiling the
reflected path is less than `2 d` longer, and the real null is **higher**. With the speaker 1.5 m above the floor, ears at 1.2 m and 3 m
between them, the formula says 57 Hz, but the path difference is 1.02 m and the null is at 168 Hz, in the mid-bass. So `pulled_out` for these
surfaces is no proof, and the finding says so. You can calculate the real path with the bench options, with both heights above the floor:

```sh
python3 -m garage_audio.sbir_reflection_advisor --speaker-height-m 1.5 --ear-height-m 1.2 --horizontal-distance-m 3 --surface concrete; echo "exit $?"
```

```text
Boundary and bench reflections: FAIL
  Speed of sound     343.2 m/s at 20 C
  Bench              concrete, 2.98 ms late, -3.0 dB
  Comb notches       168, 504, 840, 1176, 1513 Hz
  Limiter            -1 dBFS
Checks:
  [FAIL] STRONG_BENCH_REFLECTION: The bench reflection (concrete) arrives 2.98 ms late at -3.0 dB, with comb notches from 168 Hz, every 336 Hz. This smears voices and the stereo image.
Not judged:
  - front_wall: the distance is not given.
  - side_wall: the distance is not given.
  - floor: the distance is not given.
  - ceiling: the distance is not given.
Recommendations:
  - Raise the speaker on an isolation stand and tilt it toward the ears. Pull it to the front edge of the bench: the reflection falls off if the bench ends less than 1.67 m in front of the speaker. Or cover the reflection point. Enough at this geometry: padded felt, angled absorber. An equalizer cannot remove a comb filter.
exit 1
```

The limits of the bench are made for the midrange, so read only the notches here and not the status.

**Rigid walls.** All of the sound comes back in phase. Thin drywall, a metal garage door and a stud wall give way in the bass, absorb a part and
shift the phase, so the real null is less deep and a little elsewhere. A large open door reflects hardly anything.

**The speaker radiates evenly in all directions.** That is nearly true in the bass. Higher up a cabinet beams forward, from about where the
baffle is half a wavelength wide, and the wall behind gets less. This is why flush placement passes, and why wide baffles, dipoles and
cardioid speakers behave differently. The baffle step, the loss of support from the baffle toward the bass, is not calculated; wall gain
often makes up for a part of it.

**Only the first null of each surface is judged.** The 3rd and 5th are reported. A pulled-out speaker still has its 3rd in the mid-bass, and
stacked distances stack these too.

**Room modes are something else.** They are standing waves between opposite walls. They depend on the room and the seat and stay at their
frequency when the speaker moves. See [room acoustics](room-acoustics.md).

**So is flutter echo.** It is sound that bounces many times between two hard parallel surfaces and is heard as a rattle after a clap. This model
counts one bounce. See [room decay](room-decay.md).

**One speaker at a time.** Audit left and right on their own: in a garage they rarely have the same side wall. The subwoofer is not judged.

**A measurement decides.** All of these effects add up at the seat, and only a microphone sees the sum. Use the advisor to choose where to
start, and [measure](#check-it) before you drill, buy or build.
