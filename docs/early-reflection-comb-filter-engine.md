# Early reflections and comb filtering

Sound reaches your seat directly, and a few milliseconds later again from the floor, the walls, the ceiling, the
workbench or the garage door. The two copies add at some frequencies and cancel at others: a comb filter. This tool
takes the size of your garage and where the speakers and your head are, and tells you which surfaces do it, where to
put a panel, and what to move.

It only calculates. It opens no audio device or network connection and changes nothing. It needs Python and this
repository, no other packages.

## Quick start

1. Measure the room and the positions in metres (see [coordinates](#coordinates)).
2. Run `analyze`:

   ```bash
   python3 -m garage_audio.early_reflection_comb_filter_engine analyze \
     --room 6 5 2.7 --speaker 0.3 1.6 1.2 --speaker 0.3 3.4 1.2 --listener 2.6 2.5 1.2 \
     --surface floor=concrete --surface rear=steel_door
   ```

3. Fix what it reports: move a speaker or your seat first, then treat the mirror points.
4. Run it again, and measure at the seat before you trust it.

Try the example rooms first:

```console
$ python3 -m garage_audio.early_reflection_comb_filter_engine presets
two-car-treated-symmetric       pass  two-car garage, speakers flush and symmetric, first-reflection points treated
bare-concrete-floor-bounce      fail  treated walls and ceiling, bare concrete floor
front-wall-sbir-dip             warn  speakers 0.9 m in front of the front wall, with a bass dip near 100 Hz
workbench-nearfield-comb-warn   warn  nearfield monitors on stands above a plywood workbench
asymmetric-side-wall-slap       fail  left speaker 0.5 m from bare drywall, right speaker far from its wall
low-ceiling-garage-warn         warn  low drywall ceiling above an otherwise treated spot
steel-door-rear-slap            fail  seat 0.6 m in front of a steel garage door
unsafe-notch-boost-fail         fail  a request to boost a cancellation notch, which is refused
two_car_concrete_bare           fail  bare two-car garage: concrete floor, block side walls, steel door
asymmetric_workbench_bounce     fail  workbench on the left only, stud wall on the left, standing listener
treated_first_reflection_points warn  4 in mineral wool on walls and ceiling, heavy fabric on the floor
nearfield_shop_desk             fail  nearfield speakers on a shop desk, wool behind them, curtain at the door
unsafe_speaker_outside_room     fail  a speaker behind the front wall, which is refused
unsafe_boost_comb_notch         fail  a request for +9 dB on the floor-bounce notch, which is refused
```

`--preset NAME` loads an example room; any other option replaces its value. The names with underscores are whole
garages with frequency-dependent materials. The two that start with `unsafe_` are refused with exit status 2. The
treated garage is still a `WARN`: heavy fabric on the floor weakens the floor bounce but does not remove it.

## A practical order of work

1. Move the speakers and the seat. It costs nothing and it is the only thing that changes where the notches are.
2. Find the mirror points with `mirrors`. To check one by hand, a helper slides a mirror along the wall: where you
   see the speaker from your seat is the point.
3. Treat them in the order of the ranking of `impulse`. Do the same on the left and on the right.
4. Use the equalizer last, only to cut what is too loud.

**Placement beats equalization.** A panel on the mirror point weakens the reflection itself, so the peaks and the
notches both shrink, for more than one seat. An equalizer changes the direct sound and the reflection together: the
ratio between them, which makes the comb, stays the same.

## Coordinates

The origin is the front-left floor corner. All values are in metres.

* `x` runs along the length from the front wall (`x = 0`) to the rear wall.
* `y` runs along the width from the left wall (`y = 0`) to the right wall.
* `z` runs up from the floor (`z = 0`) to the ceiling.

| Option | Meaning |
| --- | --- |
| `--room L W H` | length 1 to 15, width 1 to 15, height 1.5 to 6 |
| `--speaker X Y Z` | acoustic center of the woofer; once, or twice for left then right |
| `--listener X Y Z` | the middle of your head |
| `--aim X Y Z` | where a speaker points, once for each speaker; the default is your head |
| `--bench HEIGHT X0 X1 Y0 Y1` | the flat top of a workbench or tool chest |
| `--vehicle-roof HEIGHT X0 X1 Y0 Y1` | the roof of a parked vehicle, as a flat rectangle |
| `--surface NAME=MATERIAL` | `front`, `rear`, `left`, `right`, `floor`, `ceiling`, `bench`, `vehicle_roof` |
| `--temperature-c C` | air temperature, default 20 |

Materials and the share of the sound they absorb: `concrete` 0.02, `drywall` 0.05, `steel_door` 0.10, `plywood`
(also OSB) 0.10, `acoustic_panel` 0.90, and those of the [table below](#materials-by-frequency). Without `--surface`
and without a preset the floor is concrete, the bench plywood, the vehicle roof `garage_door_steel` and all else
drywall.

`front_wall`, `back_wall`, `left_wall`, `right_wall` and `workbench` are other names for `front`, `rear`, `left`,
`right` and `bench`. `impulse` prints these longer names.

## What it calculates

For every surface: the mirror point where the sound bounces, the extra path length, the delay, and the level of the
reflection against the direct sound. The level is the sum of:

* the longer way (inverse square law),
* what the surface absorbs, `10 log10(1 - absorption)`,
* the directivity of the speaker: `6 dB * (1 - cos(angle off the aim))`, so 6 dB at 90 degrees and 12 dB behind,
  relative to the same for the direct sound. This is a deliberately simple model, for all frequencies alike. A real
  speaker is nearly omnidirectional in the bass and narrower in the treble.

Comb notches are at `(2n - 1) c / (2 dd)` and peaks at `n c / dd` for an extra path `dd`, with the speed of sound `c`
for the air temperature. Frequencies above 20 kHz are left out.

A bounce off the bench or the vehicle roof counts only if its mirror point is on it and both the speaker and your
head are above it.

## How to read the verdict

| Verdict | Exit status | Meaning |
| --- | --- | --- |
| `PASS` | 0 | no finding |
| `WARN` | 1 | one severe criterion, a bass dip from the front wall, or left and right differ |
| `FAIL` | 2 | a reflection meets both severe criteria, or a boost was asked for |

Wrong arguments and refused requests also give exit status 2.

A reflection is **severe** if either of these is true:

* **margin**: it is less than 6 dB below the direct sound;
* **ITDG** (initial time delay gap): it arrives less than 6 ms after the direct sound and counts.

A reflection **counts for the ITDG** if it is no more than 10 dB below the direct sound. This limit is this engine's
own choice. A reflection `L` dB against the direct sound has the amplitude `a = 10^(L/20)`, and the comb ripples
between `20 log10(1 + a)` at the peaks and `20 log10(1 - a)` at the notches:

| Level of the reflection | Peaks | Notches |
| --- | --- | --- |
| -6 dB | +3.5 dB | -6.0 dB |
| -10 dB | +2.4 dB | -3.3 dB |
| -15 dB | +1.4 dB | -1.7 dB |
| -20 dB | +0.8 dB | -0.9 dB |

The ripple shrinks as the reflection gets weaker, and the engine stops counting at -10 dB.

Two more checks:

* **SBIR** (speaker-boundary interference): the first notch of the front wall is between 60 and 300 Hz and the longer
  way alone costs less than 6 dB. Material and directivity are ignored here, as bass goes all round and a thin panel
  does not stop it. Put the speaker close to the wall or much farther from it.
* **asymmetry**: the delays of the left wall (left speaker) and right wall (right speaker) differ by more than 0.5 ms,
  and one of the two counts.

`thresholds` prints all limits, with `--json` for a program.

## Subcommands

| Command | Prints |
| --- | --- |
| `analyze` | everything below |
| `reflections` | mirror point, delay and level of every reflection |
| `comb` | notches and peaks |
| `mirrors` | mirror points, what to treat first and which moves help |
| `impulse` | the summed response, the ranking of the surfaces, the phase of the notches, left against right |
| `compare` | the verdict before and after a change |
| `dsp-config` | a cut-only CamillaDSP configuration |
| `presets`, `thresholds` | the example rooms, the limits |

All of them take `--json`.

### reflections

```console
$ python3 -m garage_audio.early_reflection_comb_filter_engine reflections --preset workbench-nearfield-comb-warn
Verdict: WARN
  [warn] severe_comb: left bench: -8.2 dB, 1.49 ms after the direct sound, severe comb filtering.
  [warn] severe_comb: right bench: -8.2 dB, 1.49 ms after the direct sound, severe comb filtering.
left at (0.25, 2.65, 1.35), ITDG 1.49 ms
  surface  material        mirror point          extra m     ms     dB  severity
  front    acoustic_panel  (0.00, 2.72, 1.38)      0.462   1.35  -24.1  pass
  rear     acoustic_panel  (5.00, 2.84, 1.43)      8.011  23.34  -31.5  pass
  left     acoustic_panel  (0.58, 0.00, 1.42)      4.898  14.27  -35.0  pass
  right    acoustic_panel  (0.62, 6.00, 1.43)      5.593  16.30  -30.9  pass
  floor    acoustic_panel  (0.58, 2.82, 0.00)      2.159   6.29  -26.9  pass
  ceiling  acoustic_panel  (0.62, 2.84, 2.70)      1.871   5.45  -23.7  pass
  bench    plywood         (0.55, 2.80, 0.90)      0.513   1.49   -8.2  warn
right at (0.25, 3.35, 1.35), ITDG 1.49 ms
  surface  material        mirror point          extra m     ms     dB  severity
  front    acoustic_panel  (0.00, 3.28, 1.38)      0.462   1.35  -24.1  pass
  rear     acoustic_panel  (5.00, 3.16, 1.43)      8.011  23.34  -31.5  pass
  left     acoustic_panel  (0.62, 0.00, 1.43)      5.593  16.30  -30.9  pass
  right    acoustic_panel  (0.58, 6.00, 1.42)      4.898  14.27  -35.0  pass
  floor    acoustic_panel  (0.58, 3.18, 0.00)      2.159   6.29  -26.9  pass
  ceiling  acoustic_panel  (0.62, 3.16, 2.70)      1.871   5.45  -23.7  pass
  bench    plywood         (0.55, 3.20, 0.90)      0.513   1.49   -8.2  warn
```

### mirrors

Stick the middle of a panel on the mirror point. The thickness given is the quarter wavelength of the first notch,
`c / (4 f)`, which a porous absorber flat on the surface needs there. Below a few hundred hertz that is more than
anyone wants to hang on a wall, and the tool says so. A thinner panel still weakens the reflection higher up.

A move is listed only after the whole geometry was calculated again at the new position. Each is the smallest one of
its kind, in steps of 0.1 m up to 1 m, that improves the result: a better verdict, or the same verdict with fewer
severe criteria. The number of findings can still go up, as one `FAIL` may become several `WARN`. Left and right move
together.

```console
$ python3 -m garage_audio.early_reflection_comb_filter_engine mirrors --preset bare-concrete-floor-bounce
Verdict: FAIL
  [fail] severe_comb: left floor: -4.4 dB, 2.76 ms after the direct sound, severe comb filtering.
  [fail] severe_comb: right floor: -4.4 dB, 2.76 ms after the direct sound, severe comb filtering.
Mirror points (x, y, z):
  left     front    (0.00, 2.16, 1.20)
  left     rear     (6.00, 2.67, 1.20)
  left     left     (1.19, 0.00, 1.20)
  left     right    (1.56, 6.00, 1.20)
  left     floor    (1.40, 2.55, 0.00)
  left     ceiling  (1.40, 2.55, 2.70)
  right    front    (0.00, 3.84, 1.20)
  right    rear     (6.00, 3.33, 1.20)
  right    left     (1.56, 0.00, 1.20)
  right    right    (1.19, 6.00, 1.20)
  right    floor    (1.40, 3.45, 0.00)
  right    ceiling  (1.40, 3.45, 2.70)
Treat first:
  left floor at (1.40, 2.55, 0.00), porous thickness 0.47 m for 181 Hz. Impractically thick for the first notch: a 0.2 m panel only reaches down to about 429 Hz. For the notch, move the speaker or the seat.
  right floor at (1.40, 3.45, 0.00), porous thickness 0.47 m for 181 Hz. Impractically thick for the first notch: a 0.2 m panel only reaches down to about 429 Hz. For the notch, move the speaker or the seat.
Moves that help (recomputed):
  listener x -0.6 m: WARN, findings 2 -> 2
  listener z +0.4 m: WARN, findings 2 -> 2
  speakers x +0.6 m: WARN, findings 2 -> 4
```

### impulse

This adds up the direct sound and all reflections with their frequency-dependent absorption, from 100 Hz to 10 kHz:

`H(f) = 1 + sum( a_i(f) exp(-j 2 pi f dt_i) )`, with `a_i(f) = r_i(f) * direct / reflected` and
`r_i(f) = sqrt(1 - absorption_i(f))`.

The speaker counts as omnidirectional here, the worst case. Only if it is aimed away from you, so that a reflection
gets more of its sound than you do, is that added. The levels are therefore higher than those of `reflections`,
which count the directivity. The verdict and the exit status are the same as for `analyze`.

```console
$ python3 -m garage_audio.early_reflection_comb_filter_engine impulse --preset asymmetric_workbench_bounce
Verdict: FAIL
  [warn] severe_comb: left floor: -7.0 dB, 4.70 ms after the direct sound, severe comb filtering.
  [fail] severe_comb: left ceiling: -4.5 dB, 2.52 ms after the direct sound, severe comb filtering.
  [fail] severe_comb: left bench: -2.6 dB, 1.11 ms after the direct sound, severe comb filtering.
  [warn] severe_comb: right floor: -7.0 dB, 4.70 ms after the direct sound, severe comb filtering.
  [fail] severe_comb: right ceiling: -4.5 dB, 2.52 ms after the direct sound, severe comb filtering.
left: C50 -4.0 dB, D50 0.28, peak to notch 32.8 dB from 100 to 10000 Hz, ripple 4.7 dB rms
  surface       material          energy dB  delay ms  r 125 Hz  r 1 kHz  r 4 kHz  flags
  workbench     plywood                -1.8      1.11      0.95     0.95     0.95  haas, near_non_minimum_phase
  front_wall    drywall                -2.3      1.59      0.84     0.98     0.95  haas
  ceiling       drywall                -3.2      2.52      0.84     0.98     0.95  haas
  floor         concrete               -4.6      4.70      0.99     0.99     0.98  haas
  left_wall     wood_stud              -5.5      4.99      0.85     0.95     0.94  haas
  right_wall    drywall               -10.8     15.79      0.84     0.98     0.95  -
  back_wall     garage_door_steel     -12.3     20.38      0.92     0.97     0.97  -
  worst notches:
      1480 Hz  -20.7 dB  minimum-phase
      4786 Hz  -18.0 dB  NON-MINIMUM-PHASE
       489 Hz  -17.8 dB  minimum-phase
      3959 Hz  -17.6 dB  NON-MINIMUM-PHASE
      6612 Hz  -17.3 dB  minimum-phase
  8 of 154 notches are non-minimum-phase.
right: C50 -2.5 dB, D50 0.36, peak to notch 35.6 dB from 100 to 10000 Hz, ripple 5.6 dB rms
  surface       material          energy dB  delay ms  r 125 Hz  r 1 kHz  r 4 kHz  flags
  front_wall    drywall                -2.3      1.59      0.84     0.98     0.95  haas
  ceiling       drywall                -3.2      2.52      0.84     0.98     0.95  haas
  floor         concrete               -4.6      4.70      0.99     0.99     0.98  haas
  right_wall    drywall                -8.1      9.70      0.84     0.98     0.95  haas
  left_wall     wood_stud              -8.9     10.79      0.85     0.95     0.94  haas
  back_wall     garage_door_steel     -12.3     20.38      0.92     0.97     0.97  -
  worst notches:
      9295 Hz  -24.4 dB  NON-MINIMUM-PHASE
       308 Hz  -21.8 dB  NON-MINIMUM-PHASE
       166 Hz  -18.1 dB  minimum-phase
      4680 Hz  -17.7 dB  minimum-phase
      2643 Hz  -17.6 dB  NON-MINIMUM-PHASE
  19 of 150 notches are non-minimum-phase.
Left/right early energy differs by 1.5 dB.
  Image shift risk: left workbench against right workbench, on one side only.
EQ: Cut only. At a notch the reflection cancels the direct sound, and a boost raises both alike. Where the notch is non-minimum-phase, no stable causal filter can undo it at all. Move or treat instead.
```

* **C50** is the direct sound against the first-order reflections within 50 ms, and **D50** the share of the direct
  sound in the sum. They are not the C50 and D50 of ISO 3382, which compare early with late sound in a measurement.
* **energy** is the mean of the octave bands from 125 Hz to 4 kHz, relative to the direct sound. Treat the top of the
  list first.
* **haas** marks a delay of 1 to 15 ms. Such a reflection is not heard as an echo; it moves and widens the image.
* **Image shift risk** means that a reflection of -10 dB or more in this window has no counterpart on the other side,
  or one that differs by more than 3 dB.
* **peak to notch** is the highest peak against the deepest notch. One narrow notch, where several reflections happen
  to cancel, sets it, so it can get worse in a room that got better.
* **ripple** is the standard deviation of the whole response in dB, less sensitive to a single notch.
* To compare before and after, look at **C50** first: any added absorption raises it. Peak to notch and ripple also
  depend on how the reflections happen to line up, and can rise although every reflection got weaker.

`--json` has all of it under `early_response`, with the response at 161 frequencies. `analyze --json` has it too.

#### Materials by frequency

| Material | 125 Hz | 250 Hz | 500 Hz | 1 kHz | 2 kHz | 4 kHz | broadband |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `concrete` | 0.01 | 0.01 | 0.02 | 0.02 | 0.02 | 0.03 | 0.02 |
| `drywall` | 0.29 | 0.10 | 0.05 | 0.04 | 0.07 | 0.09 | 0.05 |
| `cinderblock` | 0.10 | 0.05 | 0.06 | 0.07 | 0.09 | 0.08 | 0.07 |
| `wood_stud` | 0.28 | 0.22 | 0.17 | 0.09 | 0.10 | 0.11 | 0.12 |
| `garage_door_steel` | 0.15 | 0.10 | 0.07 | 0.05 | 0.05 | 0.05 | 0.06 |
| `mineral_wool_4in` | 0.80 | 0.95 | 0.97 | 0.97 | 0.97 | 0.95 | 0.97 |
| `heavy_curtain` | 0.14 | 0.35 | 0.55 | 0.72 | 0.70 | 0.65 | 0.66 |

These are typical values, not the data of a product. Between the bands they are interpolated over the logarithm of
the frequency, and beyond the ends they stay constant. `cinderblock` is painted; bare block absorbs more. The
broadband value is the mean of 500 Hz to 2 kHz and sets the level and the verdict. `steel_door`, `plywood` and
`acoustic_panel` have only a broadband value, used at all frequencies.

### compare

`--against PRESET`, `--move-listener X Y Z` or `--move-speaker X Y Z` (once for each speaker) give the second case.
The exit status is that of the case after the change.

```console
$ python3 -m garage_audio.early_reflection_comb_filter_engine compare --preset bare-concrete-floor-bounce --move-listener 2.0 3.0 1.2
Before
Verdict: FAIL
  [fail] severe_comb: left floor: -4.4 dB, 2.76 ms after the direct sound, severe comb filtering.
  [fail] severe_comb: right floor: -4.4 dB, 2.76 ms after the direct sound, severe comb filtering.
After
Verdict: WARN
  [warn] severe_comb: left floor: -6.1 dB, 3.26 ms after the direct sound, severe comb filtering.
  [warn] severe_comb: right floor: -6.1 dB, 3.26 ms after the direct sound, severe comb filtering.
```

## DSP configuration

`dsp-config` prints only the YAML, so you can save it:

```bash
python3 -m garage_audio.early_reflection_comb_filter_engine dsp-config --preset front-wall-sbir-dip \
  --layout 2.1 --port-tuning-hz 30 > reflections.yml
```

Layouts: `stereo` (left, right), `2.1` (left, right, sub) and `biamp` (tweeter left and right, woofer left and right).

It can cut 3 dB at the first peak of a reflection that counts, between 20 and 1000 Hz. It leaves a cut out, and says
so in a comment, if it would land within 10 % of a notch of another surface, or of a cut it already makes on that
side.

Where the cuts go:

| Layout | Cuts from the geometry, per side | Your `--eq` and `--shelf` |
| --- | --- | --- |
| `stereo` | that side's output | both outputs |
| `2.1` | that side's main; never the sub, whose position is unknown | both mains and the sub |
| `biamp` | that side's tweeter and woofer | all four outputs |

Your own filters act as if they were before the crossover, so the summed response stays right around it. In `2.1`, a
comment names each geometry cut at or below the crossover, which the sub plays without it.

The exit status is 0 when a configuration
is printed, whatever the room verdict, which is written in a comment. No configuration fixes a reflection.

| Option | Bounds |
| --- | --- |
| `--limiter-dbfs` | -12 to -0.1, default -1 |
| `--eq FREQ:GAIN[:Q]` | your own cut: 20 to 1000 Hz, -12 to 0 dB, Q 0.5 to 10 |
| `--shelf FREQ:GAIN[:Q]` | your own low shelf: 20 to 500 Hz, -12 to 0 dB, Q 0.4 to 0.7071 |
| `--tweeter-hpf-hz` | `biamp`: 800 to 10000, default 2000; it is always there |
| `--sub-crossover-hz` | `2.1`: 40 to 200, default 80 |
| `--sub-delay-ms` | `2.1`: 0 to 20 |
| `--port-tuning-hz` | 15 to 100, if the bass driver is ported (the sub in `2.1`, else the mains or woofers) |
| `--subsonic-hz` | at least the larger of 18 and 0.7 times the port tuning, up to 200 |
| `--sweep-dbfs` | test sweep, -60 to -12 |
| `--identify-dbfs` | speaker identification tone, -60 to -20 |
| `--play-minutes` | 1 to 240 |

A value outside its bounds is refused, never adjusted. The last three are not part of CamillaDSP: they are written as
a comment, for when you test. Before the YAML is printed, [the DSP linter](dsp-linter.md) checks it and it has to
pass without a warning.

Before you use it, replace the two placeholder device names, check the sample format and channel count, and start
with the amplifiers turned down.

```console
$ python3 -m garage_audio.early_reflection_comb_filter_engine dsp-config --preset bare-concrete-floor-bounce
# python3 -m garage_audio.early_reflection_comb_filter_engine: stereo, cut-only. Placeholder device names: replace them.
# Outputs: 0 left, 1 right
# Room verdict: FAIL. A configuration does not fix a reflection.
# Test signals: sweep at most -18 dBFS, identify at most -30 dBFS, play at most 60 minutes.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
  left_floor_cut_1:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 361.961
      q: 2.0
      gain: -3.0
  right_floor_cut_1:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 361.961
      q: 2.0
      gain: -3.0
pipeline:
  - type: "Filter"
    channels:
      - 0
    names:
      - "left_floor_cut_1"
      - "output_limiter"
  - type: "Filter"
    channels:
      - 1
    names:
      - "right_floor_cut_1"
      - "output_limiter"
```

## Why a notch is never boosted

At a notch the reflection arrives half a cycle late and cancels the direct sound. A boost raises both by the same
amount, so they still cancel. What you get is less headroom, more cone movement and distortion, and a much louder
sound everywhere else in the room.

Some notches are worse: they are **non-minimum-phase**. If the reflections together are weaker than the direct sound,
the comb could be undone in theory, at one point in space, with a filter that boosts. If a reflection is as loud as
the direct sound or louder (`r * direct / reflected >= 1`), or several add up to that, the filter that would undo the
notch is unstable or would have to start before the sound arrives. It does not exist, however much power you have.

A single flat surface cannot get there with a speaker aimed at you, as its way is longer and it absorbs a little.
It can if the speaker points away from you. `impulse` marks a reflection from 0.8 as `near_non_minimum_phase` and from
1 as `non_minimum_phase`, and tests every notch of the sum. In a bare garage several reflections add up, so some of
the notches are non-minimum-phase although no single reflection is.

The minimum-phase ones are not boosted either: the filter would fit one position of your head and be wrong a hand's
width away. Any request for positive gain is refused:

```console
$ python3 -m garage_audio.early_reflection_comb_filter_engine dsp-config --preset unsafe-notch-boost-fail
error: Refused: positive gain (+6 dB at 450 Hz). A cancellation notch cannot be boosted; no configuration is given.
```

## Limits of the model

* **First order only.** Sound that bounces twice or more is not counted.
* **Specular.** Every surface is a large flat mirror. Shelves, bikes, cars and tools scatter and block sound, and a
  bench does not hide the floor bounce here.
* **Broadband absorption** for the levels and the verdict: one value per material. Real panels do little in the bass,
  and a thin steel door moves at some frequencies. `impulse` uses the absorption by frequency.
* **No phase shift at a surface.** Every reflection keeps its polarity. Real absorbers also delay the sound a little.
* **Simple directivity**, the same at all frequencies.
* **Obstacles only reflect.** A bench or vehicle does not block the direct sound or another reflection.
* Room modes are not calculated. For those see [room decay](room-decay.md) and [room acoustics](room-acoustics.md).
* It is an estimate from your tape measure. Measure at the seat, see [measurement workflow](measurement-workflow.md).

Turn the amplifiers off before you move speakers, and secure stands and wall mounts against falling.

## Related tools

* [SBIR and reflection advisor](sbir-reflection-advisor.md): starts from single distances to the boundaries of one
  speaker. Use it for a quick check of a speaker position; this engine needs the whole room and gives mirror points.
  Both use the same speed of sound and comb notches.
* [Imaging advisor](imaging-advisor.md): looks at the stereo image and symmetry of a speaker pair. Its axes are
  swapped against the ones here (there `x` runs along the width and `y` along the length), so swap them when you copy
  numbers across.
