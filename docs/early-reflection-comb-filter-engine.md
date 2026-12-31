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
```

`--preset NAME` loads an example room; any other option replaces its value.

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
| `--surface NAME=MATERIAL` | `front`, `rear`, `left`, `right`, `floor`, `ceiling`, `bench` |
| `--temperature-c C` | air temperature, default 20 |

Materials and the share of the sound they absorb: `concrete` 0.02, `drywall` 0.05, `steel_door` 0.10, `plywood`
(also OSB) 0.10, `acoustic_panel` 0.90. Without `--surface` and without a preset the floor is concrete, the bench
plywood and all else drywall.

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

A bounce off the bench counts only if its mirror point is on the bench top and both the speaker and your head are
above it.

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
sound everywhere else in the room. Any request for positive gain is refused:

```console
$ python3 -m garage_audio.early_reflection_comb_filter_engine dsp-config --preset unsafe-notch-boost-fail
error: Refused: positive gain (+6 dB at 450 Hz). A cancellation notch cannot be boosted; no configuration is given.
```

## Limits of the model

* **First order only.** Sound that bounces twice or more is not counted.
* **Specular.** Every surface is a large flat mirror. Shelves, bikes, cars and tools scatter and block sound, and a
  bench does not hide the floor bounce here.
* **Broadband absorption.** One value per material for all frequencies. Real panels do little in the bass, and a thin
  steel door moves at some frequencies.
* **Simple directivity**, the same at all frequencies.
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
