# Speaker directivity and toe-in engine

A speaker that sounds right in front of the box can sound dull at the bench, and a bare concrete wall or a low ceiling cuts
regular notches into the response. This engine calculates both from a few distances, says how far to turn the speakers, and
offers a CamillaDSP configuration that **only cuts**. The code is in `garage_audio/speaker_directivity_toe_in_engine.py`
(standard library only).

It is read-only: it plays nothing, applies nothing and writes no file. The result is an estimate from the values you type in,
not a measurement. See the [limits of the model](#limits-of-the-model).

```mermaid
flowchart LR
    S[Speaker<br/>diameter, toe-in] -->|direct path| L[Workbench listener]
    S -->|image behind the wall| W[Sidewall reflection] --> L
    S -->|image above the ceiling| C[Ceiling reflection] --> L
    L --> B[Beaming and<br/>off-axis level]
    L --> F[Comb-filter<br/>notches and peaks]
    B --> T[Advice: toe-in]
    F --> P[Advice: move, tilt, absorb<br/>never boost a notch]
    G[HF glare in dB] --> H[Cut-only Highshelf<br/>0 dB or less, Q 0.7071 or less]
    H --> M[Limiter, always last]
```

## Command line

Run from the root of the checkout.

```sh
python3 -m garage_audio.speaker_directivity_toe_in_engine                  # all safe presets
python3 -m garage_audio.speaker_directivity_toe_in_engine --list-presets
python3 -m garage_audio.speaker_directivity_toe_in_engine --preset concrete_sidewall_bright_glare_trimmed
python3 -m garage_audio.speaker_directivity_toe_in_engine --preset concrete_sidewall_bright_glare_trimmed --emit-yaml
python3 -m garage_audio.speaker_directivity_toe_in_engine --speaker-spacing-m 3 --listening-distance-m 2.5 \
    --current-toe-in-deg 10 --sidewall-distance-m 0.5 --hf-glare-db 3 --json
```

Values given together with `--preset` replace those of the preset. Without a preset they replace the defaults.

| Option | Default | Meaning |
|---|---|---|
| `--woofer-diameter-mm`, `--tweeter-diameter-mm` | 165, 25 | Diameter of the moving part; for a waveguide, the width of its mouth |
| `--crossover-hz` | 2000 | Where the directivity of both drivers is compared |
| `--speaker-spacing-m`, `--listening-distance-m` | 2.2, 2.0 | Between the speakers; from their line to the bench |
| `--current-toe-in-deg` | 0 | 0 is straight ahead, up to 60 |
| `--secondary-offset-m` | 2.7 | Sideways from the centre line to the second position, about one bay |
| `--sidewall-distance-m` | 1.2 | From a speaker to the wall beside it |
| `--ceiling-height-m`, `--speaker-height-m`, `--listener-height-m` | 2.7, 1.2, 1.2 | From the floor |
| `--temperature-c` | 20 | Air temperature |
| `--hf-glare-db` | 0 | Excess treble that you measured or judged |
| `--shelf-freq-hz`, `--shelf-q` | 7000, 0.7071 | Highshelf, 6000 to 8000 Hz |
| `--highshelf-gain-db` | from the glare | An explicit cut, -12 to 0 dB |
| `--limiter-db` | -1 | Limiter, -12 to -0.1 dBFS |

`--comb-null-boost-db` and `--off-axis-boost-db` exist only so that such a request gets a clear refusal.

| Exit status | Meaning |
|---|---|
| 0 | Evaluated, with or without advisories |
| 2 | Refused as unsafe (`REFUSED`), or unusable values (`INVALID`); the reason is on stderr, and with `--json` also on stdout |

## Physics

| Quantity | Equation |
|---|---|
| Speed of sound | `c = 331.3 + 0.606 T` |
| Beaming begins (`ka = 1`) | `f_beam = c / (pi d)` |
| Piston directivity | `D = 2 J1(ka sin(theta)) / (ka sin(theta))`, with `ka = pi f d / c` |
| Off-axis level | `20 log10(abs(D))`, not below -60 dB |
| Exact aim | `theta_aim = atan((S / 2) / L)` |
| Direct path | `sqrt((S/2)^2 + L^2 + (hs - he)^2)` |
| Path by the sidewall at `w` | `sqrt((S/2 + 2w)^2 + L^2 + (hs - he)^2)`, the same as `sqrt(direct^2 + 4w(w + S/2))` |
| Path by the ceiling at `H` | `sqrt((S/2)^2 + L^2 + (2H - hs - he)^2)` |
| Delay | `1000 delta_d / c` ms |
| Notches, n = 1 to 5 | `(2n - 1) c / (2 delta_d)` |
| Peaks, n = 1 to 5 | `n c / delta_d` |

`J1` is the Taylor series up to an argument of 12. Above that its terms cancel badly, and the asymptotic Hankel expansion
takes over.

**Crossover match.** The levels of woofer and tweeter are compared 45 degrees off axis at the crossover frequency. Up to 2 dB is
`matched`, up to 6 dB `moderate`, and more is `severe`. The JSON result also has `ka` and the full -6 dB beamwidth, which is
`null` for a driver that does not fall by 6 dB anywhere in front.

**Second position.** The listener stands `--secondary-offset-m` to one side of the centre line, at the same distance from the
line of the speakers. With `x` for that offset, the speaker on that side is `abs(atan((S/2 - x) / L) - toe)` off axis and the
other one `abs(atan((S/2 + x) / L) - toe)`.

### Toe-in rule

`recommended = theta_aim * (1 - back_off)`, where `back_off` is the sum of:

- 2.5 % per dB of glare, at most 15 %. The bench then sits slightly off the tweeter axis.
- 5 % if the sidewall is nearer than 0.6 m.

This is a rule of thumb, not acoustics. Backing off is a compromise near a wall: it calms the direct treble but turns the speaker
slightly *towards* the wall. That is why it stays small. A small tweeter also changes little over a few degrees, so
the Highshelf does most of the work.

## Presets

### workbench_nearfield_6in_dome_ideal_toe

Aimed at the bench: nothing to turn, no shelf, only the limiter. The crossover is at 1800 Hz to limit the mismatch.

```text
== workbench_nearfield_6in_dome_ideal_toe ==
speed of sound   343.42 m/s
beaming from     woofer 663 Hz, tweeter 4373 Hz
crossover match  4.3 dB at 45 deg, 1800 Hz: moderate
toe-in           current 28.8, exact aim 28.8, recommended 28.8, adjust +0.0 deg
workbench        0.0 deg off axis, tweeter 0.0 dB at 8 kHz, 0.0 dB at 10 kHz
bay, near spk    67.5 deg off axis, tweeter -3.3 dB at 8 kHz, -5.4 dB at 10 kHz
bay, far spk     33.4 deg off axis, tweeter -1.1 dB at 8 kHz, -1.8 dB at 10 kHz
sidewall         1.749 m longer, 5.09 ms later
  notches        98, 295, 491, 687, 884 Hz
  peaks          196, 393, 589, 786, 982 Hz
ceiling          1.487 m longer, 4.33 ms later
  notches        115, 346, 577, 808, 1039 Hz
  peaks          231, 462, 693, 924, 1155 Hz
shelf            none
limiter          -1 dBFS, last in the pipeline
dsp_linter       pass, 0 violations, 0 warnings
flags            WELL_AIMED, DIRECTIVITY_MISMATCH
- The speakers already point at the workbench.
- Woofer and tweeter differ by 4.3 dB at 45 degrees at the crossover (moderate). A lower crossover or a waveguide narrows this; EQ does not.
```

### concrete_sidewall_bright_glare_trimmed

0.35 m from bare concrete, with 4.5 dB of glare. The shelf takes off exactly the glare.

```text
== concrete_sidewall_bright_glare_trimmed ==
speed of sound   343.42 m/s
beaming from     woofer 663 Hz, tweeter 4373 Hz
crossover match  5.4 dB at 45 deg, 2000 Hz: moderate
toe-in           current 20.0, exact aim 28.6, recommended 24.0, adjust +4.0 deg
workbench        8.6 deg off axis, tweeter -0.1 dB at 8 kHz, -0.1 dB at 10 kHz
bay, near spk    54.3 deg off axis, tweeter -2.5 dB at 8 kHz, -4.1 dB at 10 kHz
bay, far spk     40.6 deg off axis, tweeter -1.6 dB at 8 kHz, -2.5 dB at 10 kHz
sidewall         0.401 m longer, 1.17 ms later
  notches        428, 1285, 2142, 2998, 3855 Hz
  peaks          857, 1713, 2570, 3427, 4283 Hz
ceiling          1.403 m longer, 4.09 ms later
  notches        122, 367, 612, 857, 1102 Hz
  peaks          245, 490, 734, 979, 1224 Hz
shelf            Highshelf 7000 Hz, -4.5 dB, Q 0.7071
limiter          -1 dBFS, last in the pipeline
dsp_linter       pass, 0 violations, 0 warnings
flags            TOE_IN_ADJUSTMENT, DIRECTIVITY_MISMATCH, NEAR_SIDEWALL_COMB, HF_SHELF_CUT
- Turn each speaker 4.0 degrees inwards, to 24.0 degrees of toe-in.
- Woofer and tweeter differ by 5.4 dB at 45 degrees at the crossover (moderate). A lower crossover or a waveguide narrows this; EQ does not.
- The sidewall reflection has its first notch at 428 Hz. Move the speaker away from the wall or put an absorber at the reflection point; do not boost the notch.
- Cut the treble by 4.5 dB with the Highshelf.
```

The filters and the pipeline from `--emit-yaml`:

```yaml
filters:
  hf_glare_cut:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 7000.0
      q: 0.7071
      gain: -4.5
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [hf_glare_cut, output_limiter]
```

### wide_two_bay_off_axis_beaming_advisory

Speakers 4.8 m apart and not turned. The treble lost at the bench comes back by turning them, not by EQ.

```text
== wide_two_bay_off_axis_beaming_advisory ==
speed of sound   343.42 m/s
beaming from     woofer 663 Hz, tweeter 3215 Hz
crossover match  5.3 dB at 45 deg, 2000 Hz: moderate
toe-in           current 0.0, exact aim 35.0, recommended 35.0, adjust +35.0 deg
workbench        35.0 deg off axis, tweeter -2.3 dB at 8 kHz, -3.7 dB at 10 kHz
bay, near spk    5.0 deg off axis, tweeter -0.1 dB at 8 kHz, -0.1 dB at 10 kHz
bay, far spk     56.1 deg off axis, tweeter -5.1 dB at 8 kHz, -8.7 dB at 10 kHz
sidewall         1.714 m longer, 4.99 ms later
  notches        100, 301, 501, 701, 902 Hz
  peaks          200, 401, 601, 801, 1002 Hz
ceiling          1.336 m longer, 3.89 ms later
  notches        129, 386, 643, 900, 1157 Hz
  peaks          257, 514, 771, 1029, 1286 Hz
shelf            none
limiter          -1 dBFS, last in the pipeline
dsp_linter       pass, 0 violations, 0 warnings
flags            TOE_IN_ADJUSTMENT, HF_BEAMING_OFF_AXIS, DIRECTIVITY_MISMATCH
- Turn each speaker 35.0 degrees inwards, to 35.0 degrees of toe-in.
- The bench is 35.0 degrees off axis and loses 3.7 dB at 10 kHz. Turn the speakers; do not boost the treble.
- Woofer and tweeter differ by 5.3 dB at 45 degrees at the crossover (moderate). A lower crossover or a waveguide narrows this; EQ does not.
```

### low_ceiling_comb_filter_advisory

The speaker hangs 0.25 m below a 2.4 m ceiling. The first notch falls into the voice range.

```text
== low_ceiling_comb_filter_advisory ==
speed of sound   343.42 m/s
beaming from     woofer 663 Hz, tweeter 4373 Hz
crossover match  5.4 dB at 45 deg, 2000 Hz: moderate
toe-in           current 28.0, exact aim 28.8, recommended 28.8, adjust +0.8 deg
workbench        0.8 deg off axis, tweeter 0.0 dB at 8 kHz, 0.0 dB at 10 kHz
bay, near spk    66.7 deg off axis, tweeter -3.3 dB at 8 kHz, -5.3 dB at 10 kHz
bay, far spk     34.2 deg off axis, tweeter -1.2 dB at 8 kHz, -1.9 dB at 10 kHz
sidewall         1.669 m longer, 4.86 ms later
  notches        103, 309, 514, 720, 926 Hz
  peaks          206, 411, 617, 823, 1029 Hz
ceiling          0.232 m longer, 0.68 ms later
  notches        741, 2222, 3704, 5185, 6666 Hz
  peaks          1481, 2963, 4444, 5926, 7407 Hz
shelf            none
limiter          -1 dBFS, last in the pipeline
dsp_linter       pass, 0 violations, 0 warnings
flags            WELL_AIMED, DIRECTIVITY_MISMATCH, LOW_CEILING_COMB
- The speakers already point at the workbench.
- Woofer and tweeter differ by 5.4 dB at 45 degrees at the crossover (moderate). A lower crossover or a waveguide narrows this; EQ does not.
- The ceiling reflection has its first notch at 741 Hz. Tilt the speaker 22.6 degrees down to the listener, mount it lower or put an absorber on the ceiling; do not boost the notch.
```

### Refused presets

`unsafe_boost_comb_filter_null`, `unsafe_boost_off_axis_beaming` and `unsafe_highshelf_q_overshoot` show the refusals. Each
exits with 2:

```text
REFUSED: comb_null_boost_db: +6 dB refused; a comb-filter null cannot be filled by EQ: the reflection gets the same boost
REFUSED: off_axis_boost_db: +5 dB refused; beaming is the geometry of the driver; a boost overloads the tweeter and is too bright on axis. Turn the speaker instead
REFUSED: shelf_q: 1.4 is above 0.7071; the shelf would overshoot into a boost
```

## Safety invariants

- **Cut only.** Every gain is from -12 to 0 dB. A positive gain is refused.
- **Never boost a comb notch.** The reflection gets the same boost, so the two still cancel.
- **Never boost the off-axis roll-off.** It overloads the tweeter and is too bright for anyone on axis.
- **Shelf Q of 0.7071 or less.** A steeper cut shelf overshoots above 0 dB next to its corner.
- **A Limiter from -12.0 to -0.1 dBFS, always last**, on both outputs, with or without a shelf.
- `--allow-positive-eq`, `--allow-comb-null-boost` and `--bypass-limiter` are always refused.
- Unsafe requests are refused, not changed. Only a cut that is *derived* from more than 12 dB of glare stops at -12 dB, and
  then the flag `HF_SHELF_CUT_LIMITED` says so.
- Every configuration must pass `garage_audio.dsp_linter` without a violation or a warning before it is given out. The device
  names are placeholders.

## Limits of the model

- A rigid flat piston in a large baffle. Real domes and cones break up, and a waveguide is only roughly a piston of its mouth.
  More than 90 degrees off axis counts as 90.
- Off-axis angles are horizontal. The height difference counts for the path lengths only.
- One reflection from each surface, from a hard wall. The notch frequencies hold for that one path; their depth depends on the
  surface and on the directivity and is not calculated. The floor and the bench reflect too.

Related: [baffle step and boundary engine](baffle-step-boundary-engine.md) for the low end.
