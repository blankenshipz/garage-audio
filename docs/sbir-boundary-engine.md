# SBIR boundary engine: where to put a speaker in a garage

`garage_audio.sbir_boundary_engine` takes four distances from the acoustic center of a woofer (front wall, sidewall,
floor, ceiling), shows where each boundary cancels and reinforces, says which way to move, and writes an optional
cut-only CamillaDSP trim with a limiter. It is read-only: it opens no device and applies nothing.

SBIR (speaker boundary interference response) is what you hear when the sound that bounces off a nearby surface meets
the direct sound.

```mermaid
flowchart TD
    F[Front wall: concrete] --> W[Quarter-wave nulls c/4d<br/>half-wave peaks c/2d]
    S[Sidewall: concrete] --> W
    B[Floor: concrete slab] --> W
    C[Ceiling: concrete deck] --> W
    W --> P{First null inside crossover to 250 Hz?}
    P -->|move close| N[Flush: null above 250 Hz<br/>at the walls, 4 in mineral wool helps]
    P -->|move away| R[Crossover-cleared: null below the sub crossover]
    N --> T[Cut-only trim of half-wave peaks]
    R --> T
    P -->|no| T
    T --> L[Limiter, always last]
```

## Equations

With the woofer at distance `d` from a boundary and the temperature `T` in C:

| Quantity | Equation |
| --- | --- |
| Speed of sound | `c = 331.3 + 0.606 * T` m/s |
| First quarter-wave null | `f = c / (4 d)` |
| Third quarter-wave null | `f = 3 c / (4 d)` |
| First half-wave peak | `f = c / (2 d)` |
| Flush target (null above 250 Hz) | `d < c / 1000` |
| Far target (null below the crossover) | `d > c / (4 * crossover)` |

At 20 C, `c` is 343.4 m/s:

| Distance | First null | What it means at an 80 Hz crossover |
| --- | --- | --- |
| 0.25 m | 343 Hz | cleared |
| 0.35 m | 245 Hz | still a hazard |
| 0.80 m | 107 Hz | hazard: a midbass hole |
| 1.60 m | 54 Hz | cleared (below the crossover) |

The flush target has to clear 250 Hz itself, so it is below `c / 1000`, about 0.343 m at 20 C. A rule of thumb of
"0.35 m or less" is not quite enough: the limit is 0.34 m at 20 C. The far limit at 80 Hz is 1.08 m. Both are limits for
one boundary alone, not a finished placement.

## Checked recommendations

A move that clears one null can make another, or make two distances coincide. So every distance the report tells you to
move to belongs to a whole layout that was judged again: no first-null hazard and no coincidence, with the 25 % stagger
where one of the tried layouts has it. Front wall and sidewall move freely (the engine does not know the room's width or
depth, so check that it fits). Floor height plus ceiling clearance is the room height and stays fixed, so raising the
speaker brings it closer to the ceiling.

A recommended layout keeps the woofer's acoustic center at least 0.25 m from the floor and from the ceiling, also when
the speaker is closer now: less leaves no room for a real cabinet, stand or bracket. It is a minimum for the advice and
not a promise that your cabinet fits, so check its size. Your own distances may be smaller and are judged as stated.
Where none of the distances tried passes, the report says that no verified target exists.

When a report has more than one layout, each starts with "Choose one layout". They are alternatives, not steps: make all
the moves of one layout and none of the others, because a mix of two layouts was not checked.

## Why EQ can never fix an SBIR null

The reflection is a delayed copy of the direct sound, half a wavelength late at the null. Turning the speaker up turns
up the reflection by the same amount, so the two still cancel. A boost only costs headroom, drives the cone harder,
heats the voice coil, and makes other seats and frequencies too loud. Change the geometry instead. The engine refuses
every request to boost.

## What the findings mean

| Code | Severity | Meaning |
| --- | --- | --- |
| `MIDBASS_SBIR_NULL_HAZARD` | WARN | a first quarter-wave null lies from the crossover to 250 Hz |
| `COINCIDENT_BOUNDARY_DEEP_NULL` | WARN | two distances are within 15 % of each other, so their nulls stack |
| `STAGGER_BOUNDARIES` | INFO | some of front wall, sidewall and floor are less than 25 % apart, hazard or not |
| `THIRD_QUARTER_NULL_IN_BAND` | INFO | a third quarter-wave null lies from the crossover to 250 Hz |
| `FIRST_NULLS_CLEARED` | PASS | no hazard and no coincidence |

**"Cleared" is about the first nulls only.** A speaker 1.6 m out still has a third quarter-wave null near 160 Hz, and a
sidewall at 1.1 m has one near 234 Hz. They are usually shallower, and the engine reports them as information, but they
are there. The coincidence warning applies to any two of the four distances, whether or not their nulls are in the band.

## Placement order

1. Deal with the front wall first: push the speaker close (at 20 C the woofer's acoustic center at most 0.34 m from the
   wall), or pull it well into the bay (farther than `c / (4 * crossover)`). A deep cabinet may not allow the close option.
   Use the layout in the report, not this limit alone.
2. Treat the surface behind and beside a close speaker with 4 inch (100 mm) mineral wool. It helps most at higher
   frequencies and only partly near 250 Hz.
3. Stagger the front wall, sidewall and floor-height distances by at least 25 %, and judge the new layout again.
4. Measure. These are mirror-image estimates and a garage full of tools is not a mirror.

## The cut-only trim

The size of the half-wave peaks is a stated estimate, `boundary_peak_db` (default 3 dB). The engine then:

* adds a `Peaking` cut (Q 2) at each half-wave peak from the crossover to 300 Hz, merging close peaks;
* keeps the automatic cuts, all filters together, within 6 dB at any frequency (the high-pass is not counted), by
  scaling them down;
* with `--gain-db`, sets every cut to that value instead, down to -12 dB each. Overlapping cuts add up and can go well
  past 6 dB, or past 12 dB; the report states the total (`total_cut_db`);
* skips a peak within about a third of an octave of a hazard null, so that the cut does not deepen the hole. Other
  nulls (third quarter wave, or below the crossover) are not guarded, so a cut can fall on one: measure;
* adds a `Lowshelf` cut (200 Hz, Q 0.7071 or less) only for a speaker close to the front wall with no hazard at all;
* adds a 4th order Butterworth high-pass for a ported box (`--fb-hz`), at `max(18 Hz, 0.75 * fb)` or higher;
* ends every chain with a `Limiter`.

The snippet uses output channel 0. Set the channels to the outputs that play this speaker, and lint the whole
configuration with `garage_audio.dsp_linter` before you load it.

## Command line

```sh
python3 -m garage_audio.sbir_boundary_engine --list-presets
python3 -m garage_audio.sbir_boundary_engine --preset midbass_hole_080m_concrete_wall_advisory
python3 -m garage_audio.sbir_boundary_engine --all-presets --json
python3 -m garage_audio.sbir_boundary_engine \
  --front-wall-m 0.25 --sidewall-m 1.1 --floor-height-m 1.35 --ceiling-clearance-m 1.8 \
  --crossover-hz 80 --temp-c 5 --emit-yaml
```

Other options: `--fb-hz`, `--subsonic-hz`, `--boundary-peak-db`, `--gain-db` (0 or less), `--shelf-q`,
`--limiter-dbfs`. Exit status 0 means a report was made, warnings included. Status 2 means the request was refused or
invalid. `--all-presets` returns 0 when every safe preset is judged and every unsafe one is refused.

| Preset | Result |
| --- | --- |
| `flush_front_wall_025m_clean` | clean: front wall null near 343 Hz |
| `midbass_hole_080m_concrete_wall_advisory` | hazard near 107 Hz, cut at the half-wave peak, move advised |
| `coincident_corner_equal_distances_warning` | stacked nulls, stagger advised |
| `freestanding_bay_160m_crossover_cleared` | cleared: front wall null near 54 Hz |
| `unsafe_boost_sbir_null` | refused (exit 2) |
| `unsafe_positive_boundary_eq` | refused (exit 2) |
| `unsafe_limiter_bypass` | refused (exit 2) |

From Python, use `evaluate_sbir(...)`; `render_camilladsp_yaml(...)` applies the same limits.

## Safety invariants

These hold for the command line, presets, the Python API and YAML output:

* no gain above 0 dB and no boost of a quarter-wave null;
* shelf Q at most 0.7071;
* a limiter from -12.0 to -0.1 dBFS, always the last step;
* a ported box never below a `max(18 Hz, 0.75 * fb)` high-pass;
* NaN, infinity, zero or negative distances and out-of-range values are refused (distances 0.05 to 10 m, temperature
  -20 to 50 C, crossover 40 to 200 Hz).

A limiter and a trim do not make a level safe for your ears, speakers or neighbors. Start quietly.
