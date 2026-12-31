# Group delay and phase alignment guide

Two speakers that play the same tone at the crossover can add up to +6 dB, or cancel each other. This engine calculates which
of the two you get for mains with a subwoofer, or for a woofer with a tweeter. It finds the delay and the polarity that make
them add up, and writes a CamillaDSP configuration that does exactly that and cannot add gain.

**All numbers here are synthetic model results, not measurements.** The engine opens no audio device, plays nothing and
changes no setting. It knows your room only by the values you type in. Confirm the result with a measurement at the listening
position before you rely on it.

The code is `garage_audio/group_delay_phase_alignment_engine.py`. It needs Python 3 and nothing else.

## Commands

Run these from the top folder of the repository:

| Command | Question it answers |
|---|---|
| `analyze` | Which delay and polarity align the two ways, and how good is the result? |
| `curve` | What are level, phase and group delay of each way from 20 Hz to 20 kHz? |
| `dsp-config` | What is the CamillaDSP configuration for it? |
| `presets` | Which ready-made examples are there? |
| `thresholds` | Which limits are used? |

Every command takes `--json`. The first three take `--preset NAME`, and other options replace its values. `dsp-config` also
takes `--output FILE`, which writes a new file and never replaces one. `analyze --help` lists all options.

| Exit status | Meaning |
|---|---|
| `0` | PASS or WARN |
| `1` | FAIL. There is no configuration |
| `2` | Refused values or wrong arguments. There is no configuration |

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine presets
PASS     sealed-mains-ported-sub          2.1: sealed mains and a ported sub at the same distance.
PASS     sealed-mains-ported-sub-allpass  The same, with an all-pass if one helps and is safe.
PASS     corner-sub-misaligned            2.1: ported sub in the far corner, 2.2 m further away than the mains.
PASS     biamp-2way-crossover-check       Active two-way, LR4 at 2200 Hz, woofer 30 mm behind the tweeter.
PASS     biamp-lr2-polarity               Active two-way with LR2, which cancels at the crossover without an inversion.
REFUSED  unsafe-delay-refused             Sub delay of 25 ms, above 20 ms.
REFUSED  unsafe-limiter-refused           Limiter at 0 dBFS, above -0.1 dBFS.
REFUSED  unsafe-subsonic-refused          Port at 35 Hz with a 20 Hz high-pass, below 24.5 Hz.
```

Exit status: `0`

## Walkthroughs

The outputs in this guide are complete, and a test compares them with the real commands.

### Sealed mains with a ported sub

Both are at the same distance, but the boxes and the subsonic filter turn the phase by different amounts:

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine analyze --preset sealed-mains-ported-sub
Alignment: PASS (sealed-mains-ported-sub)
  Crossover    LR4 at 80 Hz, sub with mains
  Delay        sub 0.604 ms, mains 0.000 ms (optimal)
  Polarity     sub normal, mains normal
                             before     after
  Sum at the crossover        -0.7      -0.5 dB
  Phase error there           22.7       5.3 deg
  Worst phase error           29.3      15.5 deg
  Deepest dip                  0.2       0.1 dB
  Ripple of the sum            0.7       0.6 dB
  Group delay mismatch        1.66      2.26 ms
  Group delay margin          4.18      3.57 ms
  System margin (info)       -5.58     -6.01 ms
  State there             in_phase  in_phase
Checks:
  [PASS] phase: The worst phase error is 15.5 degrees at 63 Hz (at most 60).
  [PASS] dip: The deepest dip is 0.1 dB at 63 Hz (at most 1.5 dB).
  [PASS] ripple: The sum varies by 0.6 dB from 63 to 107 Hz (at most 3 dB).
  [PASS] group_delay: The ways differ by 2.26 ms at 63 Hz (threshold 5.83 ms).
  [PASS] delay_range: The alignment needs 0.604 ms on the sub (at most 20 ms).
Note: The whole system is 6.01 ms above the audibility threshold at 67 Hz. This is not judged: it comes mostly from the crossover, the subsonic filter and the boxes, which no alignment takes away.
Synthetic model, not a measurement. No sound was played and no setting was applied.
```

Exit status: `0`

"Before" is without any delay and with normal polarity. "After" is with the values at the top.

An all-pass turns the phase and leaves the level alone. With `--allpass auto` the engine looks for one of the first or second
order. It is used only if it takes at least 5 degrees off the worst phase error, does not raise the group delay mismatch
relative to its threshold, and does not push the whole system over the audibility threshold or further over it. If the
alignment needs more than 20 ms without one, none is searched and the verdict stays FAIL:

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine analyze --preset sealed-mains-ported-sub-allpass
Alignment: PASS (sealed-mains-ported-sub-allpass)
  Crossover    LR4 at 80 Hz, sub with mains
  Delay        sub 0.000 ms, mains 0.167 ms (optimal)
  Polarity     sub normal, mains normal
  All-pass     order 2 at 20 Hz, Q 1 on the mains
                             before     after
  Sum at the crossover        -0.7      -0.5 dB
  Phase error there           22.7      -2.3 deg
  Worst phase error           29.3       5.4 deg
  Deepest dip                  0.2       0.0 dB
  Ripple of the sum            0.7       0.6 dB
  Group delay mismatch        1.66      0.46 ms
  Group delay margin          4.18      3.09 ms
  System margin (info)       -5.58     -4.25 ms
  State there             in_phase  in_phase
Checks:
  [PASS] phase: The worst phase error is 5.4 degrees at 63 Hz (at most 60).
  [PASS] dip: The deepest dip is 0.0 dB at 63 Hz (at most 1.5 dB).
  [PASS] ripple: The sum varies by 0.6 dB from 63 to 107 Hz (at most 3 dB).
  [PASS] group_delay: The ways differ by 0.46 ms at 92 Hz (threshold 3.55 ms).
  [PASS] delay_range: The alignment needs 0.167 ms on the mains (at most 20 ms).
All-pass: Takes the worst phase error from 15.5 to 5.4 degrees.
Note: The whole system is 4.25 ms above the audibility threshold at 82 Hz. This is not judged: it comes mostly from the crossover, the subsonic filter and the boxes, which no alignment takes away.
Synthetic model, not a measurement. No sound was played and no setting was applied.
```

Exit status: `0`

The first result already passes, so the simpler one without an all-pass is a good choice too.

### Sub in the far corner

The sub is 2.2 m further away than the mains, so its sound arrives 6.4 ms later. At 80 Hz this is half a period, and the two
cancel. A sub cannot be moved forward in time, so the **mains** are delayed:

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine analyze --preset corner-sub-misaligned
Alignment: PASS (corner-sub-misaligned)
  Crossover    LR4 at 80 Hz, sub with mains
  Delay        sub 0.000 ms, mains 5.938 ms (optimal)
  Polarity     sub normal, mains normal
                             before     after
  Sum at the crossover       -19.1      -0.8 dB
  Phase error there         -166.9       4.1 deg
  Worst phase error          179.0      14.2 deg
  Deepest dip                 24.4       0.1 dB
  Ripple of the sum           20.9       1.1 dB
  Group delay mismatch        6.71      2.50 ms
  Group delay margin         -3.57      3.33 ms
  System margin (info)      -10.10     -6.92 ms
  State there                 null  in_phase
Checks:
  [PASS] phase: The worst phase error is 14.2 degrees at 63 Hz (at most 60).
  [PASS] dip: The deepest dip is 0.1 dB at 63 Hz (at most 1.5 dB).
  [PASS] ripple: The sum varies by 1.1 dB from 63 to 107 Hz (at most 3 dB).
  [PASS] group_delay: The ways differ by 2.50 ms at 63 Hz (threshold 5.83 ms).
  [PASS] delay_range: The alignment needs 5.938 ms on the mains (at most 20 ms).
Note: The whole system is 6.92 ms above the audibility threshold at 62 Hz. This is not judged: it comes mostly from the crossover, the subsonic filter and the boxes, which no alignment takes away.
Synthetic model, not a measurement. No sound was played and no setting was applied.
```

Exit status: `0`

An inverted sub alone would look good at the crossover, but the sub would still be late. The engine shows this if you state
the delay yourself:

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine analyze --preset corner-sub-misaligned --high-delay-ms 0
Alignment: FAIL (corner-sub-misaligned)
  Crossover    LR4 at 80 Hz, sub with mains
  Delay        sub 0.000 ms, mains 0.000 ms (stated)
  Polarity     sub inverted, mains normal
                             before     after
  Sum at the crossover       -19.1      -0.9 dB
  Phase error there         -166.9      13.1 deg
  Worst phase error          179.0      58.5 deg
  Deepest dip                 24.4       0.9 dB
  Ripple of the sum           20.9       1.6 dB
  Group delay mismatch        6.71      6.71 ms
  Group delay margin         -3.57     -3.57 ms
  System margin (info)      -10.10    -13.77 ms
  State there                 null  in_phase
Checks:
  [PASS] phase: The worst phase error is 58.5 degrees at 63 Hz (at most 60).
  [PASS] dip: The deepest dip is 0.9 dB at 63 Hz (at most 1.5 dB).
  [PASS] ripple: The sum varies by 1.6 dB from 63 to 107 Hz (at most 3 dB).
  [FAIL] group_delay: The ways differ by 6.71 ms at 107 Hz (threshold 3.14 ms).
Note: The whole system is 13.77 ms above the audibility threshold at 62 Hz. This is not judged: it comes mostly from the crossover, the subsonic filter and the boxes, which no alignment takes away.
Recommendations:
  - Leave the delays and the polarity out, so that the best ones are found.
Synthetic model, not a measurement. No sound was played and no setting was applied.
```

Exit status: `1`

This is the configuration for the aligned version. The comments at its top repeat every WARN and every note:

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine dsp-config --preset corner-sub-misaligned
# Alignment: PASS (corner-sub-misaligned)
#   Crossover    LR4 at 80 Hz, sub with mains
#   Delay        sub 0.000 ms, mains 5.938 ms (optimal)
#   Polarity     sub normal, mains normal
#   DSP linter   pass, 0 errors, 0 warnings
#   camilladsp   --check skipped (camilladsp is not installed)
# Note: The whole system is 6.92 ms above the audibility threshold at 62 Hz. This is not judged: it comes mostly from the crossover, the subsonic filter and the boxes, which no alignment takes away.
# Set the device names before use, and start at a low volume.
# Synthetic model, not a measurement. No sound was played and no setting was applied.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:Loopback,1"
    format: S32_LE
  playback:
    type: Alsa
    channels: 3
    device: "hw:0"
    format: S32_LE
filters:
  sub_subsonic_highpass:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 20.0
      order: 2
  sub_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 80.0
      order: 4
  sub_eq_cut:
    type: Biquad
    parameters:
      type: Peaking
      freq: 42.0
      gain: -5.0
      q: 3.0
  sub_delay:
    type: Delay
    parameters:
      delay: 0.0
      unit: ms
  mains_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 80.0
      order: 4
  mains_delay:
    type: Delay
    parameters:
      delay: 5.9375
      unit: ms
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -3.0
      soft_clip: false
mixers:
  split:
    channels:
      in: 2
      out: 3
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
            inverted: false
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
            inverted: false
      - dest: 2
        sources:
          - channel: 0
            gain: -6.0206
            inverted: false
          - channel: 1
            gain: -6.0206
            inverted: false
pipeline:
  - type: Mixer
    name: split
  - type: Filter
    channels: [0]
    names: [mains_highpass, mains_delay, output_limiter]
  - type: Filter
    channels: [1]
    names: [mains_highpass, mains_delay, output_limiter]
  - type: Filter
    channels: [2]
    names: [sub_subsonic_highpass, sub_lowpass, sub_eq_cut, sub_delay, output_limiter]
```

Exit status: `0`

### Active two-way speaker

The woofer is 30 mm behind the tweeter. At 2200 Hz that is already 69 degrees:

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine analyze --preset biamp-2way-crossover-check
Alignment: PASS (biamp-2way-crossover-check)
  Crossover    LR4 at 2200 Hz, woofer with tweeter
  Delay        woofer 0.000 ms, tweeter 0.083 ms (optimal)
  Polarity     woofer normal, tweeter normal
                             before     after
  Sum at the crossover        -1.7       0.0 dB
  Phase error there          -69.3      -3.3 deg
  Worst phase error           91.1       4.3 deg
  Deepest dip                  2.1       0.0 dB
  Ripple of the sum            1.4       0.0 dB
  Group delay mismatch        0.09      0.00 ms
  Group delay margin          0.91      1.00 ms
  System margin (info)        0.94      0.80 ms
  State there                  dip  in_phase
Checks:
  [PASS] phase: The worst phase error is 4.3 degrees at 2895 Hz (at most 60).
  [PASS] dip: The deepest dip is 0.0 dB at 2853 Hz (at most 1.5 dB).
  [PASS] ripple: The sum varies by 0.0 dB from 1672 to 2895 Hz (at most 3 dB).
  [PASS] group_delay: The ways differ by 0.00 ms at 2200 Hz (threshold 1.00 ms).
  [PASS] delay_range: The alignment needs 0.083 ms on the tweeter (at most 20 ms).
Note: No subsonic high-pass is applied to the woofer (output 0 and 1), because no port tuning was stated. If the woofer is ported, state --port-tuning-hz and --subsonic-hz, or it can be damaged below its tuning.
Synthetic model, not a measurement. No sound was played and no setting was applied.
```

Exit status: `0`

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine curve --preset biamp-2way-crossover-check
Alignment: PASS (biamp-2way-crossover-check)
  Crossover    LR4 at 2200 Hz, woofer with tweeter
  Delay        woofer 0.000 ms, tweeter 0.083 ms (optimal)
  Polarity     woofer normal, tweeter normal
                          woofer                       tweeter
      Hz       dB    deg       ms       dB    deg       ms   sum dB  threshold ms
      20      0.0     -2     0.29   -120.0     -2     0.29      0.0          8.00
      25      0.0     -3     0.29   -120.0     -3     0.29      0.0          8.00
    31.5      0.0     -3     0.29   -120.0     -3     0.29      0.0          8.00
      40      0.0     -4     0.29   -120.0     -4     0.29      0.0          8.00
      50      0.0     -5     0.29   -120.0     -5     0.29      0.0          8.00
      63      0.0     -7     0.29   -120.0     -6     0.29      0.0          5.89
      80      0.0     -8     0.29   -115.4     -8     0.29      0.0          4.30
     100      0.0    -10     0.29   -107.6    -10     0.29      0.0          3.20
     125      0.0    -13     0.29    -99.9    -13     0.29      0.0          3.00
     160      0.0    -17     0.29    -91.3    -17     0.29      0.0          2.79
     200      0.0    -21     0.29    -83.6    -21     0.29      0.0          2.61
     250      0.0    -26     0.29    -75.8    -26     0.29      0.0          2.45
     315      0.0    -33     0.29    -67.8    -33     0.29      0.0          2.29
     400      0.0    -42     0.30    -59.5    -42     0.29      0.0          2.13
     500      0.0    -53     0.30    -51.7    -52     0.30      0.0          2.00
     630     -0.1    -67     0.31    -43.7    -66     0.30      0.0          1.82
     800     -0.1    -86     0.31    -35.5    -85     0.31      0.0          1.65
    1000     -0.4   -109     0.32    -27.9   -108     0.32      0.0          1.50
    1250     -0.8   -139     0.33    -20.7   -137     0.33      0.0          1.32
    1600     -2.1    179     0.33    -13.3   -178     0.33      0.0          1.14
    2000     -4.5    133     0.31     -7.9    136     0.31      0.0          1.00
    2200     -6.0    111     0.29     -6.0    114     0.29      0.0          1.00
    2500     -8.6     80     0.27     -4.1     84     0.26      0.0          1.00
    3150    -14.5     25     0.21     -1.8     30     0.21      0.0          1.00
    4000    -22.1    -31     0.16     -0.7    -25     0.16      0.0          1.00
    5000    -29.8    -85     0.13     -0.3    -77     0.13      0.0          1.00
    6300    -38.5   -143     0.12     -0.1   -133     0.11      0.0          1.00
    8000    -48.0    150     0.11      0.0    162     0.10      0.0          1.00
   10000    -57.9     76     0.10      0.0     91     0.10      0.0          1.00
   12500    -69.4    -11     0.10      0.0      7     0.09      0.0          1.00
   16000    -86.2   -130     0.09      0.0   -106     0.09      0.0          1.00
   20000   -112.8     97     0.09      0.0    126     0.09      0.0          1.00
Synthetic model, not a measurement. No sound was played and no setting was applied.
```

Exit status: `0`

A second-order Linkwitz-Riley crossover always needs one way inverted. Without it there is a null at the crossover:

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine analyze --preset biamp-lr2-polarity
Alignment: PASS (biamp-lr2-polarity)
  Crossover    LR2 at 2500 Hz, woofer with tweeter
  Delay        woofer 0.000 ms, tweeter 0.000 ms (optimal)
  Polarity     woofer inverted, tweeter normal
                             before     after
  Sum at the crossover      -120.0       0.0 dB
  Phase error there          180.0       0.0 deg
  Worst phase error          180.0       0.0 deg
  Deepest dip                120.0       0.0 dB
  Ripple of the sum          114.2       0.0 dB
  Group delay mismatch        0.00      0.00 ms
  Group delay margin          1.00      1.00 ms
  System margin (info)        1.05      1.05 ms
  State there                 null  in_phase
Checks:
  [PASS] phase: The worst phase error is 0.0 degrees at 2500 Hz (at most 60).
  [PASS] dip: The deepest dip is 0.0 dB at 2500 Hz (at most 1.5 dB).
  [PASS] ripple: The sum varies by 0.0 dB from 1423 to 4328 Hz (at most 3 dB).
  [PASS] group_delay: The ways differ by 0.00 ms at 2500 Hz (threshold 1.00 ms).
  [PASS] delay_range: The alignment needs 0.000 ms on the woofer (at most 20 ms).
Note: No subsonic high-pass is applied to the woofer (output 0 and 1), because no port tuning was stated. If the woofer is ported, state --port-tuning-hz and --subsonic-hz, or it can be damaged below its tuning.
Synthetic model, not a measurement. No sound was played and no setting was applied.
```

Exit status: `0`

### Refused values

These presets are unsafe on purpose. Each prints one line on stderr, exits with status 2 and writes no configuration:

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine dsp-config --preset unsafe-delay-refused
error: low_delay_ms: must be a finite number from 0 to 20 ms
```

Exit status: `2`

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine dsp-config --preset unsafe-limiter-refused
error: limiter_dbfs: must be a finite number from -12 to -0.1 dBFS
```

Exit status: `2`

```console
$ python3 -m garage_audio.group_delay_phase_alignment_engine dsp-config --preset unsafe-subsonic-refused
error: subsonic_hz: must be stated and at least 24.5 Hz for a port at 35 Hz
```

Exit status: `2`

## Safety bounds

Nothing outside these bounds is accepted, and no option turns them off:

| Setting | Option | Allowed |
|---|---|---|
| Delay of the sub or woofer | `--low-delay-ms` | 0 to 20 ms |
| Delay of the mains or tweeter | `--high-delay-ms` | 0 to 20 ms |
| Peaking EQ, cut only | `--eq-gain-db` | -24 to 0 dB |
| Low shelf, cut only | `--shelf-gain-db` | -24 to 0 dB |
| Q of the shelf | `--shelf-q` | 0.1 to 0.7071 |
| Limiter, always last on every output | `--limiter-dbfs` | -12 to -0.1 dBFS |

- With `--port-tuning-hz`, `--subsonic-hz` must be stated and be at least 18 Hz and at least 0.7 times the tuning. Below its
  tuning a ported driver has no support from the box, and its excursion grows quickly.
- **Without `--port-tuning-hz` the engine cannot know that a box is ported.** It then requires no subsonic high-pass and adds
  none by itself. A note says so for the sub or woofer in `analyze`, under `notes` in the JSON, and in the comments at the top
  of the configuration. If you state only `--subsonic-hz`, that filter is applied, and the note says that it was not checked
  against a port. If the box is ported, state both options.
- A tweeter is never crossed over below 800 Hz.
- NaN, infinity and text in place of a number are refused.
- The finished configuration is checked again as a whole. Only cuts, crossovers, all-passes, delays and limiters are allowed,
  no mixer output can add gain, and `volume_limit` is 0 dB.
- The YAML is read back and must pass the DSP linter of this repository with 0 errors and 0 warnings. Its response, from the
  separate model of the linter, must be the one that was reported.
- `camilladsp --check` runs too if `camilladsp` is installed. If it is not, the output says `skipped`; run the check yourself
  on the machine that plays. The outputs in this guide are from a machine without it. The check uses a temporary file, which is
  deleted afterwards. If that file cannot be written, the command is refused with status 2.

The device names in the configuration are placeholders. Set your own, and start at a low volume.

## How it is judged

Only where the two ways are within 10 dB of each other. Elsewhere one of them is too quiet for a deep cancellation.

| Check | WARN above | FAIL above |
|---|---|---|
| Worst phase error | 60 degrees | 120 degrees |
| Deepest dip under the sum in phase | 1.5 dB | 6 dB |
| Ripple of the sum | 3 dB | 9 dB |
| Group delay mismatch of the ways | 1 times the threshold | 2 times the threshold |
| Delay that would be needed | | 20 ms |

Group delay is `-dphi/domega`: how late a narrow band of the sound arrives. The threshold is a rule of thumb in the tradition
of Blauert and Laws, not a copy of their results. They tested short clicks from 500 Hz up, so the values below that are
extrapolated:

| Frequency | Threshold |
|---|---|
| 50 Hz | 8 ms |
| 100 Hz | 3.2 ms |
| 500 Hz | 2 ms |
| 1000 Hz | 1.5 ms |
| 2000 Hz | 1 ms |

It is interpolated between these points on logarithmic scales and held outside them.

`System margin (info)` compares the group delay of the whole system with the same threshold. It is not judged: an ordinary
fourth-order crossover in the bass is already near or above it, and no alignment takes that away.

## What the model leaves out

- Room modes, reflections, and the drivers beyond an ideal sealed or ported box. In a real room these change the phase at the
  crossover, so the best delay by measurement can differ by some milliseconds.
- Different loudness of the two ways. Match their levels first.
- Latency of amplifiers, wireless links and DSP in the sub. Add it as distance: 1 ms is 0.343 m.

## Related guides

- [Group delay advisor](group-delay-advisor.md)
- [DSP linter](dsp-linter.md)

To run the tests of this engine:

```sh
python3 scripts/run-synthetic-tests group_delay_phase_alignment_engine.py
```
