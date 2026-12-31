# Modal decay and ringing engine

One bass note that hangs in the room long after the others is a room mode that rings. This engine takes the modes you read
off a waterfall plot (cumulative spectral decay, CSD), says how badly each one rings, and offers a CamillaDSP configuration
that **only cuts**. Where an equalizer cannot help, it says so and sizes a bass trap instead. The code is in
`garage_audio/modal_decay_ringing_engine.py` (standard library only).

It is read-only: it plays nothing, applies nothing and writes no file. The results are estimates from the numbers you type in.

## Why a bare concrete garage booms

An axial mode is a wave that runs back and forth between two parallel surfaces. Bare concrete absorbs only about 1 to 2 % of
the bass at each bounce, so the wave survives many of them. A decay time of 600 to 1200 ms at the axial bass modes is typical of
such a garage; around 300 ms sounds tight. Every kick drum then excites the same note, which is still audible when the next one
comes: one-note bass.

## What an equalizer can and cannot do

| Situation | What works | Why |
|---|---|---|
| Peak, minimum phase | Cut it | The resonance and the notch are close to inverse. The cut lowers the peak and puts less energy into the ringing, so the waterfall gets shorter. |
| Null | Move the subwoofer or the seat, or use several subwoofers | The direct and the reflected wave cancel. A boost feeds both, so they still cancel, and only headroom and cone excursion are lost. |
| Not minimum phase | Bass trap | The dip or peak comes from reflections with excess phase. A filter that flattens the level there does not undo the time behavior and adds ringing of its own. |

A cut is right at the measuring position. At other seats the mode has another level, so keep cuts modest and check them there.
Only absorption takes the energy out of the room everywhere.

## Quick start

Run every command from the root of the checkout. Without arguments, all safe presets are evaluated.

```console
$ python3 -m garage_audio.modal_decay_ringing_engine --preset bare_concrete_one_note_55hz_boom
bare_concrete_one_note_55hz_boom: target T60 300 ms, deepest cut -12 dB
  55 Hz (length axial): ONE_NOTE_BOOM_WARN, T60 900 ms, peak +10 dB
    Q 11.26, decay 66.7 dB/s, bandwidth 4.89 Hz
    MIN_PHASE_CUT_DAMPING_APPLIED: Cut-only notch. Measure the waterfall again with it. The estimate is still above the target, so add bass traps.
    Peaking -10 dB, Q 11.26; estimated T60 after the cut 613 ms
  High-pass 20 Hz (floor 18 Hz), limiter -1 dBFS, linter pass
  Flags: ONE_NOTE_BOOM_WARN, MIN_PHASE_CUT_DAMPING_APPLIED, CUT_ONLY_ZERO_BOOST_VERIFIED
  Estimates from typed-in measurements. Cut-only, never applied automatically; start at a low volume and measure the waterfall again.
```

```console
$ python3 -m garage_audio.modal_decay_ringing_engine --preset non_minimum_phase_corner_trap_needed
non_minimum_phase_corner_trap_needed: target T60 300 ms, deepest cut -12 dB
  45 Hz (corner mode): ONE_NOTE_BOOM_WARN, T60 750 ms, peak +7 dB
    Q 7.67, decay 80.0 dB/s, bandwidth 5.86 Hz
    NON_MINIMUM_PHASE_TRAP_REQUIRED: Tuned membrane trap at 45 Hz in a corner: a 19.1 cm deep sealed cavity behind a panel of 9.3 kg/m2. A porous corner trap would have to reach 191 cm from the wall, a quarter wavelength.
  High-pass 20 Hz (floor 18 Hz), limiter -1 dBFS, linter pass
  Flags: ONE_NOTE_BOOM_WARN, NON_MINIMUM_PHASE_TRAP_REQUIRED, CUT_ONLY_ZERO_BOOST_VERIFIED
  Estimates from typed-in measurements. Cut-only, never applied automatically; start at a low volume and measure the waterfall again.
```

For your own room give each mode as `FREQ_HZ:PEAK_DB:T60_MS:PHASE`, up to six times. The peak is relative to your target
curve, and `PHASE` is `min` or `nonmin`. In a measurement program, a mode is minimum phase where the excess group delay is flat.

```console
$ python3 -m garage_audio.modal_decay_ringing_engine --mode 48:8:700:min --mode 70:-9:350:min --enclosure ported --fb 30
custom: target T60 300 ms, deepest cut -12 dB
  48 Hz: ONE_NOTE_BOOM_WARN, T60 700 ms, peak +8 dB
    Q 7.64, decay 85.7 dB/s, bandwidth 6.28 Hz
    MIN_PHASE_CUT_DAMPING_APPLIED: Cut-only notch. Measure the waterfall again with it. The estimate is still above the target, so add bass traps.
    Peaking -8 dB, Q 7.64; estimated T60 after the cut 515 ms
  70 Hz: MODERATE_RINGING, T60 350 ms, peak -9 dB
    Q 5.57, decay 171.4 dB/s, bandwidth 12.56 Hz
    MODAL_NULL_SKIPPED_NO_BOOST: A null is never boosted. Move the subwoofer or the seat, or use several subwoofers that cancel the mode.
  High-pass 22.5 Hz (floor 22.5 Hz), limiter -1 dBFS, linter pass
  Flags: ONE_NOTE_BOOM_WARN, MIN_PHASE_CUT_DAMPING_APPLIED, MODAL_NULL_SKIPPED_NO_BOOST, CUT_ONLY_ZERO_BOOST_VERIFIED, PORTED_SUBSONIC_HPF_VERIFIED
  Estimates from typed-in measurements. Cut-only, never applied automatically; start at a low volume and measure the waterfall again.
```

The configuration on its own, with placeholder device names that you have to replace:

```console
$ python3 -m garage_audio.modal_decay_ringing_engine --preset mixed_peaks_and_82hz_null_safe --emit-yaml
# mixed_peaks_and_82hz_null_safe
title: "Modal decay damping, cut-only"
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
    type: Biquad
    parameters:
      type: Highpass
      freq: 20.0
      q: 0.7071
  modal_cut_1:
    type: Biquad
    parameters:
      type: Peaking
      freq: 41.0
      q: 4.4752
      gain: -6.5
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, modal_cut_1, output_limiter]
```

An unsafe request is refused with exit status 2 and prints no configuration:

```console
$ python3 -m garage_audio.modal_decay_ringing_engine --preset unsafe_ported_subsonic_too_low
refused: subsonic_hpf_hz: 19 Hz is refused; a port tuned to 32 Hz needs 24 Hz or more, max(18, 0.75 * fb_hz)
```

| Option | Meaning |
|---|---|
| `--preset NAME`, `--list-presets` | One preset, or the list of them |
| `--mode HZ:DB:MS:PHASE` | Your own mode, instead of a preset |
| `--json`, `--emit-yaml` | The whole result as JSON, or only the configuration. For several presets the YAML has one document each. |
| `--target-t60 MS` | 150 to 600, default 300 |
| `--max-cut DB` | Deepest cut, -18 to -1, default -12 |
| `--limiter DBFS` | -12 to -0.1, default -1 |
| `--enclosure`, `--fb HZ`, `--subsonic-hpf HZ` | `sealed` or `ported`; a ported box needs its tuning |
| `--allow-boost-modal-null`, `--allow-positive-eq-boost`, `--allow-eq-non-minimum-phase` | Exist only to be refused |

Exit status: 0 for a result, 2 for a refusal or wrong arguments.

## Presets

| Preset | Situation | Result |
|---|---|---|
| `bare_concrete_one_note_55hz_boom` | 55 Hz, +10 dB, 900 ms | `ONE_NOTE_BOOM_WARN`, `MIN_PHASE_CUT_DAMPING_APPLIED` |
| `mixed_peaks_and_82hz_null_safe` | 41 Hz peak and 82 Hz null | Cut at 41 Hz, `MODAL_NULL_SKIPPED_NO_BOOST` |
| `non_minimum_phase_corner_trap_needed` | 45 Hz, 750 ms, not minimum phase | `NON_MINIMUM_PHASE_TRAP_REQUIRED`, no filter |
| `treated_garage_tight_bass_ported_safe` | 38 and 62 Hz within the target, port at 28 Hz | `MODAL_DECAY_TIGHT`, `PORTED_SUBSONIC_HPF_VERIFIED` |
| `unsafe_boost_modal_null` | Asks for a boost of a null | Refused, exit 2 |
| `unsafe_eq_non_minimum_phase` | Asks for EQ on excess phase | Refused, exit 2 |
| `unsafe_ported_subsonic_too_low` | High-pass at 19 Hz for a port at 32 Hz | Refused, exit 2 |

Every safe result also has `CUT_ONLY_ZERO_BOOST_VERIFIED`.

## Formulas

With `T60` in seconds:

| Value | Formula |
|---|---|
| Modal Q | `q_mode = pi * f * T60 / (6 * ln(10))`, about `0.2274 * f * T60` |
| Decay rate | `60 / T60` dB/s |
| Modal bandwidth | `f / q_mode` Hz |
| Cut | `gain = max(max_cut_db, -peak)`, `q = q_mode` limited to 2 to 12 |
| T60 after the cut | `T60 * 10^(-abs(gain) / 60)` |
| Quarter wave | `343 / (4 * f) * 100` cm |
| Membrane trap | depth = quarter wave / 10; panel mass = `(600 / f)^2 / depth` kg/m² |

**About the Q.** This is the convention of this engine and half of the textbook Q of a single resonance, which is
`pi * f * T60 / (3 * ln(10))`, about `f * T60 / 2.2`, with a -3 dB bandwidth of about `2.2 / T60`. Do not compare the numbers
directly with those of a measurement program. The notch is therefore wider than the resonance and also lowers its neighborhood a
little; if that sounds thin, use a smaller `--max-cut`.

**About the T60 after the cut.** It is a rule of thumb: a cut of 12 dB shortens the estimate by about 37 %. The real change
depends on how well the notch fits the mode. Measure the waterfall again.

**About the trap.** A porous absorber works best a quarter wavelength from the wall, almost 2 m at 45 Hz, so a thin panel of foam does
nothing there. A sealed cavity behind a heavy panel resonates instead. A tenth of the quarter wave is a chosen compromise between
size and a panel that can be built. Real panels are stiff and need tuning after they are built.

### Classes and actions

The class is `TIGHT_BASS` up to the target, `MODERATE_RINGING` up to 500 ms and `ONE_NOTE_BOOM_WARN` above. The target is checked
first. With a target above 500 ms, a mode between 500 ms and the target is `TIGHT_BASS`, but the flag `ONE_NOTE_BOOM_WARN` is still raised.

The first rule that fits decides the action:

1. Peak below 0 dB: a null, no filter (`MODAL_NULL_SKIPPED_NO_BOOST`).
2. Not minimum phase: no filter. Above the target a trap is recommended (`NON_MINIMUM_PHASE_TRAP_REQUIRED`).
3. Peak of 2 dB or more: a cut (`MIN_PHASE_CUT_DAMPING_APPLIED`), even if the decay is within the target.
4. Peak from 0 to 2 dB: no filter, as that is less than the difference between seats.

## Safety bounds

| Bound | Value |
|---|---|
| Modal notches | Never above 0 dB; `max_cut_db` from -18 to -1 dB |
| Limiter, always last | [-12.0, -0.1] dBFS |
| Subsonic high-pass, always first | Ported: at least `max(18.0, 0.75 * Fb)`, which is also the default. Otherwise at least 18 Hz, default 20 Hz |
| Port tuning | 10 to 80 Hz |
| Modes | 1 to 6 with different frequencies, as cuts at the same one would add up |
| Mode frequency | 15 to 300 Hz; outside 20 to 250 Hz with a note |
| T60 | Above 0 and up to 5000 ms; outside 80 to 3000 ms with a note |
| Peak | -24 to +24 dB |

Anything else is refused, also NaN, infinities, texts and booleans in place of numbers. Cuts at neighboring frequencies overlap and
add up between them, so enter one mode for one peak. Every configuration has passed the [DSP linter](dsp-linter.md) without
a violation or a warning. Start at a low volume when you try one.
