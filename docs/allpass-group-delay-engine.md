# All-pass and group delay engine

Two filters can both be right and still not fit together. If the mains are crossed with LR4 and the subwoofer brings its own BW2, both are
90 degrees apart at the crossover and part of the bass is lost there. An equalizer cannot repair that, a unity-gain **all-pass** can. This
engine calculates the phase of both paths, finds the all-pass, and says whether the bass of the subwoofer path hangs on audibly. The code is in
`garage_audio/allpass_group_delay_engine.py` (standard library only).

It is read-only: it plays nothing, opens no device and applies nothing. **It is a calculation, not a measurement.** Read the
[limits](#limits-of-the-model) before you trust a number.

Related pages:

- The [group delay advisor](group-delay-advisor.md) judges a whole subwoofer branch with notches and delays, with its own, stricter thresholds.
- The [phase advisor](phase-advisor.md) finds delay and polarity, and the [crossover designer](crossover-designer-engine.md) builds a
  crossover whose slopes match from the start.
- The [DSP linter](dsp-linter.md) checks every configuration that leaves this engine.

## Quickstart

Run the commands from the root of the checkout. The outputs are real; `...` stands for lines left out.

```text
$ python3 -m garage_audio.allpass_group_delay_engine --list-presets
matched_lr4_80hz_phase_coherent
    LR4 on both sides at 80 Hz: in phase at the crossover
mismatched_lr4_main_bw2_sub_allpass_fix
    LR4 mains and the BW2 plate amplifier of a subwoofer: 90 degrees apart, repaired by an all-pass
ported_28hz_sub_group_delay_boom_warn
    Large low-loss ported box tuned to 28 Hz with a steep subsonic high-pass: the bass hangs on
sealed_sub_tight_group_delay_clean
    Sealed subwoofer with a resonance of 32 Hz: short delay, small phase error
unsafe_subsonic_below_ported_floor
    REFUSED: subsonic high-pass at 16 Hz for a port tuned to 28 Hz
unsafe_allpass_q_25
    REFUSED: all-pass with a Q of 25
```

A safe preset ends with exit status 0, also if it raises a warning flag. A refused or invalid request ends with 2. `--json` prints the whole
report with the response of both paths from 15 to 500 Hz, and `--emit-yaml` the CamillaDSP configuration.

## Phase mismatch at the crossover

At the crossover both paths play the same tone at a similar level, so their phase decides about the sum. In phase they add up fully. At
90 degrees about 3 dB are lost, and at 180 degrees equal levels cancel.

| Slopes, both at the same frequency | Phase between the paths | What to do |
|---|---|---|
| LR4 and LR4 | 0 degrees at every frequency | Nothing |
| LR2 and LR2, or BW2 and BW2 | 180 degrees | Invert the subwoofer, no filter needed |
| LR4 mains and BW2 subwoofer | 90 degrees at the crossover | Match the slopes, or use an all-pass |
| LR4 and LR4 with a real box | The box adds a lead of its own | An all-pass, if it is more than 15 degrees |

Matched LR4 slopes are the reference:

```text
$ python3 -m garage_audio.allpass_group_delay_engine --preset matched_lr4_80hz_phase_coherent
Crossover: 80 Hz, main LR4, sub LR4, box none
Flags: PHASE_COHERENCE_CLEAN
As stated:
  phase sub - main   0.0 deg
  summation loss     0.00 dB
  worst group delay  5.61 ms = 0.45 cycles at 80.2 Hz (audible above 1.50)
All-pass: not needed
dsp_linter: PASS, 0 violations, 0 warnings
Read-only: nothing was changed. This is a calculation without the room, the distances and the roll-off of the mains. Turn the volume down before you load a filter, and measure the sum at the crossover.
```

The mismatch and its repair:

```text
$ python3 -m garage_audio.allpass_group_delay_engine --preset mismatched_lr4_main_bw2_sub_allpass_fix
Crossover: 80 Hz, main LR4, sub BW2, box none
Flags: CROSSOVER_PHASE_MISMATCH
As stated:
  phase sub - main   90.0 deg
  summation loss     -2.88 dB
  worst group delay  2.81 ms = 0.23 cycles at 80.2 Hz (audible above 1.50)
All-pass (solver): order 2 at 228.06 Hz, Q 0.4, 0.0 dB, in the sub path
With the all-pass:
  phase sub - main   0.0 deg
  summation loss     0.00 dB
  worst group delay  2.60 ms = 0.39 cycles at 150.0 Hz (audible above 1.21)
Flags with the all-pass: PHASE_COHERENCE_CLEAN
dsp_linter: PASS, 0 violations, 0 warnings
- Put the all-pass into the sub path, which leads at the crossover.
Read-only: nothing was changed. This is a calculation without the room, the distances and the roll-off of the mains. Turn the volume down before you load a filter, and measure the sum at the crossover.
```

`phase sub - main` is positive if the subwoofer leads. `summation loss` compares the sum with the same two levels in phase.

## Why an all-pass does not color the sound

An all-pass has the transfer function `H(s) = D(-s) / D(s)`. On the frequency axis its numerator is the complex conjugate of its denominator.
Both have the same size, so `|H| = 1`, 0.0 dB at every frequency. Only the phase turns:

| Filter | CamillaDSP | At its frequency | In total |
|---|---|---|---|
| AP1 | `Biquad` / `AllpassFO`, `freq` | -90 degrees | -180 degrees |
| AP2 | `Biquad` / `Allpass`, `freq` and `q` | -180 degrees | -360 degrees |

- **It goes into the path that leads.** An all-pass can only delay, so the solver never puts it into the late path.
- **Each path stays flat, the sum changes.** That is the purpose: the dip at the crossover fills up without any boost.
- **It costs group delay.** The solver knows for each Q the frequency that closes the gap at the crossover. Of these it takes the filter with the
  smallest mismatch half an octave around, and counts 10 degrees for each cycle of delay that it adds there.
- **A distance is not a phase shift.** For different distances to the listener use a delay first, then this engine.

The filters in the configuration, with the limiter as the last step on every output:

```text
$ python3 -m garage_audio.allpass_group_delay_engine --preset mismatched_lr4_main_bw2_sub_allpass_fix --emit-yaml
...
  sub_lowpass:
    type: BiquadCombo
    parameters:
      type: ButterworthLowpass
      freq: 80.0
      order: 2
  sub_allpass:
    type: Biquad
    parameters:
      type: Allpass
      freq: 228.06
      q: 0.4
  safety_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
...
pipeline:
  - type: Mixer
    name: sub_routing
  - type: Filter
    channels: [0, 1]
    names: [main_highpass]
  - type: Filter
    channels: [2]
    names: [sub_trim, sub_lowpass, sub_allpass]
  - type: Filter
    channels: [0, 1, 2]
    names: [safety_limiter]
...
```

The configuration is only printed if `dsp_linter` has 0 violations and 0 warnings. Both devices are placeholders. If the paths are within
15 degrees already, there is no all-pass in it.

## Group-delay boom of a ported subwoofer

Group delay is how late the envelope of a tone arrives: `gd = -d(phase) / d(omega)`. What counts for the ear is roughly the delay in cycles,
`gd_cycles = gd_ms / 1000 * f`. Some milliseconds are nothing at 30 Hz and a lot at 1 kHz.

A sealed box is a high-pass of 2nd order. A ported box is one of 4th order: near the tuning the port resonates, stores energy and gives it
back late. The subsonic high-pass that the box needs adds its own delay just below that. The kick drum then hangs on.

The engine flags `AUDIBLE_GROUP_DELAY_BOOM` if the subwoofer path exceeds this threshold anywhere from 25 to 150 Hz:

| Frequency | Threshold |
|---|---|
| Up to 100 Hz | 1.5 cycles |
| 100 to 200 Hz | Falling with the logarithm of the frequency |
| From 200 Hz | 1.0 cycle |

This is a rule of thumb in the tradition of Blauert and Laws and of Flanagan. Their tests were done at higher frequencies.

```text
$ python3 -m garage_audio.allpass_group_delay_engine --preset ported_28hz_sub_group_delay_boom_warn
Crossover: 80 Hz, main LR4, sub LR4, box ported
Flags: CROSSOVER_PHASE_MISMATCH, AUDIBLE_GROUP_DELAY_BOOM
As stated:
  phase sub - main   94.4 deg
  summation loss     -3.35 dB
  worst group delay  65.47 ms = 1.85 cycles at 28.3 Hz (audible above 1.50)
All-pass (solver): order 1 at 74.11 Hz, 0.0 dB, in the sub path
With the all-pass:
  phase sub - main   0.0 deg
  summation loss     0.00 dB
  worst group delay  69.22 ms = 1.96 cycles at 28.3 Hz (audible above 1.50)
Flags with the all-pass: AUDIBLE_GROUP_DELAY_BOOM
dsp_linter: PASS, 0 violations, 0 warnings
- Put the all-pass into the sub path, which leads at the crossover.
- An all-pass cannot remove group delay. Use a gentler subsonic high-pass (not below its floor), more losses or a different tuning of the box, or a sealed box.
Read-only: nothing was changed. This is a calculation without the room, the distances and the roll-off of the mains. Turn the volume down before you load a filter, and measure the sum at the crossover.
```

**The all-pass repairs the phase, not the boom.** It even adds some delay, and the flag stays. What helps is a gentler subsonic high-pass that
is still above its floor, a box with less resonance, or a sealed box. Here `--subsonic-alignment BW2` alone lowers the worst delay from 1.85 to
1.54 cycles, which is better but still just above the threshold. A sealed box is far below it:

```text
$ python3 -m garage_audio.allpass_group_delay_engine --preset sealed_sub_tight_group_delay_clean
Crossover: 80 Hz, main LR4, sub LR4, box sealed
Flags: PHASE_COHERENCE_CLEAN
As stated:
  phase sub - main   34.0 deg
  summation loss     -0.39 dB
  worst group delay  7.75 ms = 0.56 cycles at 72.0 Hz (audible above 1.50)
All-pass (solver): order 1 at 261.98 Hz, 0.0 dB, in the sub path
With the all-pass:
  phase sub - main   0.0 deg
  summation loss     0.00 dB
  worst group delay  8.36 ms = 0.64 cycles at 76.8 Hz (audible above 1.50)
Flags with the all-pass: PHASE_COHERENCE_CLEAN
dsp_linter: PASS, 0 violations, 0 warnings
- Put the all-pass into the sub path, which leads at the crossover.
Read-only: nothing was changed. This is a calculation without the room, the distances and the roll-off of the mains. Turn the volume down before you load a filter, and measure the sum at the crossover.
```

Not every ported box booms. This preset has a strong motor in a large box with low losses. With the default box values the same tuning stays
below the threshold.

## Your own system

```text
$ python3 -m garage_audio.allpass_group_delay_engine --crossover-hz 90 --main-alignment BW2 --sealed-fc-hz 35
Crossover: 90 Hz, main BW2, sub LR4, box sealed
Flags: CROSSOVER_PHASE_MISMATCH
As stated:
  phase sub - main   122.9 deg
  summation loss     -5.98 dB
  worst group delay  6.81 ms = 0.55 cycles at 81.4 Hz (audible above 1.50)
All-pass (solver): order 1 at 48.92 Hz, 0.0 dB, in the sub path
With the all-pass:
  phase sub - main   0.0 deg
  summation loss     0.00 dB
  worst group delay  9.07 ms = 0.70 cycles at 76.8 Hz (audible above 1.50)
Flags with the all-pass: PHASE_COHERENCE_CLEAN
dsp_linter: PASS, 0 violations, 0 warnings
- Put the all-pass into the sub path, which leads at the crossover.
- Try the polarity of the subwoofer first: inverted, 57.1 degrees are left without any filter.
Read-only: nothing was changed. This is a calculation without the room, the distances and the roll-off of the mains. Turn the volume down before you load a filter, and measure the sum at the crossover.
```

`--sealed-fc-hz` or `--ported-fb-hz` describe the box; without them only the filters count. For a ported box `--ported-fs-hz`, `--ported-qts`,
`--ported-ql` and `--ported-compliance-ratio` (Vas / Vb) refine it. To check an all-pass that you have already, state it with
`--allpass-freq-hz`, and with `--allpass-q` for the second order. `--help` lists all options.

For scripts there is `--json`:

```text
$ python3 -m garage_audio.allpass_group_delay_engine --preset sealed_sub_tight_group_delay_clean --json
...
  "allpass_source": "solver",
  "allpass": {
    "path": "sub",
    "order": 1,
    "freq_hz": 261.98,
    "q": null,
    "gain_db": 0.0,
    "camilladsp": {
      "type": "Biquad",
      "parameters": {
        "type": "AllpassFO",
        "freq": 261.98
      }
    },
    "added_gd_ms_at_crossover": 1.1114
  },
...
```

From Python, `analyze(crossover_hz=80.0, sub_alignment='BW2')` returns the same report as a dict. A refusal raises `AllpassEngineError`, a
`ValueError`; for a hard bound it is its subclass `AllpassSafetyError`.

## Safety bounds

These are fixed and no option turns them off. A violation prints an error, no configuration, and ends with exit status 2.

| Value | Allowed |
|---|---|
| `crossover_hz` | Above 0 and below half the sample rate |
| `sample_rate_hz` | 44100, 48000, 88200, 96000, 176400 or 192000 |
| `allpass_q` | Above 0 and up to 10.0 |
| `ported_fb_hz` | Above 0 |
| `subsonic_hz` of a ported box | Required, at least `max(18.0, 0.75 * ported_fb_hz)` |
| `gain_db` | -24 to 0 dB, never a boost |
| `allow_positive_gain_boost` | Never true |
| `limiter_dbfs` | -12.0 to -0.1 dBFS |
| Every number | Finite; NaN, infinities and booleans are refused |

**The subsonic floor is stricter than the common 0.7 * Fb.** The enforced policy uses 0.75, like the agent policy of this repository. What
passes here therefore also satisfies `max(18.0, 0.7 * Fb)`. Below its tuning a ported box no longer holds the cone, and the driver can be damaged.

```text
$ python3 -m garage_audio.allpass_group_delay_engine --preset unsafe_subsonic_below_ported_floor
error: subsonic_hz: 16 Hz is below the floor of 21 Hz for a port tuned to 28 Hz, max(18, 0.75 * Fb); below its tuning the port does not hold the cone
```

```text
$ python3 -m garage_audio.allpass_group_delay_engine --preset unsafe_allpass_q_25
error: allpass_q: 25 is outside the safe range, above 0 and up to 10; a narrow all-pass rings
```

## Limits of the model

- The room, the distances and the roll-off of the mains are not included. Small mains with a resonance near the crossover shift the phase a lot.
- The filters are analog. CamillaDSP runs digital ones, which hardly differ in the bass. For a crossover above 500 Hz the report says that it is
  outside of the range this engine is made for.
- The phase is made to fit at the crossover. Away from it a remainder is left, more so with a box.
- Port noise, compression and excursion are not covered.

Before you load a filter, turn the volume down. Afterwards measure the sum at the crossover: with the right all-pass, inverting the subwoofer
must give a deep dip there.
