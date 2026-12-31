# Bi-amp crossover alignment engine

This engine sets up an active two-way speaker, where the woofer and the tweeter each have their own amplifier channel. From the driver data it
calculates the crossover, the time-alignment delay, the level match and the vertical lobing, and it writes a CamillaDSP configuration that the
[DSP linter](dsp-linter.md) has checked. The code is
[garage_audio/biamp_crossover_alignment_engine.py](../garage_audio/biamp_crossover_alignment_engine.py), standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.biamp_crossover_alignment_engine --preset pa_12in_horn_lr4_aligned
```

```text
pa_12in_horn_lr4_aligned: pass, LR4 at 1200 Hz
  Delay      woofer 0.4370 ms, tweeter 0.0000 ms (depth difference +150 mm, c 343.2 m/s)
  Level      woofer 0.0 dB, tweeter -10.0 dB
  Polarity   tweeter normal
  Ripple     24.37 dB unaligned, 0.00 dB aligned, 24.37 dB recovered
  Null check -120.0 dB with the tweeter polarity flipped
  Lobing     spacing 0.94 wavelengths, tilt 33.7 deg toward the tweeter unaligned, 0.0 deg aligned
  Protection tweeter high-pass 1200 Hz (floor 1000 Hz), woofer subsonic none, limiter -1 dBFS
  DSP linter pass
  Flags      BIAMP_TIME_ALIGNED_PHASE_LOCKED, WOOFER_DELAYED_FOR_HORN_DEPTH, TWEETER_PADDED_CUT_ONLY, TWEETER_HPF_PROTECTION_VERIFIED
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

All presets, including three that are always refused:

<!-- exit 0 -->
```sh
python3 -m garage_audio.biamp_crossover_alignment_engine --list-presets
```

```text
pa_12in_horn_lr4_aligned                12 inch PA woofer with a deep compression driver horn
bookshelf_6in_dome_lr4_aligned          6 inch bookshelf woofer with a flush silk dome
two_way_lr2_inverted_polarity           5 inch two-way with LR2 slopes and an inverted tweeter
ported_15in_horn_high_sensitivity_pad   Ported 15 inch woofer with a 110 dB horn and a subsonic high-pass
wide_spacing_lr8_lobing_warning         LR8 with the horn mounted far above the woofer
unsafe_tweeter_hpf_below_800hz          Refused: 500 Hz high-pass on a compression driver
unsafe_omit_tweeter_hpf                 Refused: tweeter without a high-pass
unsafe_positive_woofer_boost            Refused: woofer boosted up to the level of the horn
```

The report as JSON, and the configuration alone:

<!-- exit 0 -->
```sh
python3 -m garage_audio.biamp_crossover_alignment_engine --preset bookshelf_6in_dome_lr4_aligned --json
```

<!-- exit 0 -->
```sh
python3 -m garage_audio.biamp_crossover_alignment_engine --preset ported_15in_horn_high_sensitivity_pad --emit-yaml
```

Every input can replace that of the preset. `--help` lists them with their ranges:

<!-- exit 0 -->
```sh
python3 -m garage_audio.biamp_crossover_alignment_engine --preset pa_12in_horn_lr4_aligned --topology LR8 --crossover-hz 1500 --tweeter-z-offset-mm 180 --json
```

An unsafe request gives no configuration:

<!-- exit 2 -->
```sh
python3 -m garage_audio.biamp_crossover_alignment_engine --preset unsafe_tweeter_hpf_below_800hz --emit-yaml
```

```text
refused: crossover_hz: must be a finite number from 800 to 6000 Hz
```

The exit status is 0 for a safe result, also with a lobing warning (verdict `warn`), and 2 for a refused or invalid one.

## Why a deep horn needs a delay on the woofer

Sound starts at the diaphragm, not at the baffle. In a PA box the compression driver sits behind its horn, often 150 to 200 mm deeper than the dust
cap of the woofer, so the horn arrives late. A digital delay cannot make it earlier. The **woofer** has to wait instead:

```text
c     = 331.3 * sqrt(1 + T / 273.15)                 343.2 m/s at 20 C
delay = |tweeter depth - woofer depth| / c           150 mm -> 0.437 ms
```

At 1200 Hz that is about half a period, so the drivers cancel where they should add: the example above loses 24 dB. With a flush dome in a bookshelf
speaker it is the other way round. The dome is ahead, and the **tweeter** gets the delay. One of the two delays is always 0 and none is negative.

Measure the depths from the front of the baffle to the diaphragm, or to the dust cap for a cone.

## Why LR2 inverts the tweeter and LR4 and LR8 do not

A Linkwitz-Riley low-pass and high-pass are both 6 dB down at the crossover and add to a flat level if they are in phase. The phase between them
depends on the order:

| Topology | Slope | Phase between the drivers | Tweeter polarity |
| --- | --- | --- | --- |
| LR2 | 12 dB/octave | 180 degrees | inverted, otherwise there is a null |
| LR4 | 24 dB/octave | 360 degrees, in phase | normal |
| LR8 | 48 dB/octave | 720 degrees, in phase | normal |

The configuration has `inverted: true` on the tweeter for LR2, so wire both drivers with normal polarity.

**Check it by ear or microphone.** Flip the polarity of the tweeter for a moment: an aligned speaker then has a deep null at the crossover. The
report calculates it as `polarity_check_null_depth_db`, where -120 dB stands for a perfect null. In a real garage reflections fill it, and 20 dB or
more is a good result. A shallow null means that the depths or the polarity are wrong.

## Why the tweeter high-pass is mandatory

In a bi-amped speaker no passive capacitor protects the tweeter. Its excursion grows by a factor of four for each octave down, and below its resonance
Fs nothing but the suspension holds it. One bass note at full amplifier power can tear the diaphragm at once. So the crossover, which is the tweeter
high-pass, has to be at least **800 Hz and at least 2 x Fs**. A silk dome with an Fs of 950 Hz cannot be crossed below 1900 Hz.

Also use the higher limit of the data sheet if it gives one, put a series capacitor in the tweeter line against amplifier faults and pops, and check
which output feeds which driver before you connect the tweeter.

A ported woofer has a similar problem below its port tuning Fb, where the air no longer holds the cone. It gets a subsonic high-pass of at least
max(18 Hz, 0.75 x Fb), which is also the default. A sealed woofer gets one only if you ask for it.

## Vertical lobing

Above and below the axis the distances to the two drivers differ, so the sound cancels at some angles. The wider the spacing `d` is against the
wavelength at the crossover, the more of these lobes there are:

```text
lambda        = c / crossover                        343.2 / 1200 = 286 mm
spacing_ratio = d / lambda                           270 / 286 = 0.94
```

Above 1 the report has the flag `VERTICAL_COMB_LOBING_WARN`. Move the drivers together or cross lower, but never below the tweeter floor. A steeper
slope makes the affected range narrower.

Without the delay the main lobe also leans, by `asin(depth difference / spacing)`, **toward the driver that arrives late**: only a place nearer to that
driver makes up for its lag. A deep horn above a woofer points the lobe up at the ceiling. A positive `unaligned_lobe_tilt_deg` is toward the tweeter.
After the alignment it is 0 degrees, on the axis.

## Cut-only level matching

A 105 dB horn on a 95 dB woofer needs 10 dB less, so the horn gets -10 dB and the woofer 0 dB. If the woofer is the louder one, the woofer is cut.
The quieter driver is never boosted, because that takes headroom and drives it harder. This assumes the same gain for both amplifier channels.

## The configuration

| Outputs | Driver | Filters in order |
| --- | --- | --- |
| 0, 1 | Woofer left, right | subsonic high-pass if ported, Linkwitz-Riley low-pass, delay, level, limiter |
| 2, 3 | Tweeter left, right | Linkwitz-Riley high-pass, delay, level with the polarity, limiter |

The capture and playback devices are `Stdin` and `Stdout` placeholders at 48 kHz: put in your own.

## Safety bounds

| What | Bound |
| --- | --- |
| Tweeter high-pass | at least max(800 Hz, 2 x Fs), at most 6000 Hz |
| Driver levels | 0 dB or less |
| Delays | 0 to 20 ms |
| Limiter | -12 to -0.1 dBFS, last in every chain |
| Subsonic high-pass of a ported woofer | at least max(18 Hz, 0.75 x Fb) |
| DSP linter | no violation and no warning |

`--omit-tweeter-hpf`, `--allow-tweeter-hpf-below-floor`, `--allow-positive-driver-boost` and `--allow-negative-delay` exist only to be refused.

## What it does not know

- The sum is that of ideal drivers with matched levels. The response and phase of real drivers and horns add to it, so the 0.00 dB of the report is
  the limit for the electrical part, not a prediction for your garage.
- The small phase shift of the subsonic high-pass at the crossover is left out. It is about 2 degrees for 35 Hz and 1200 Hz.
- The limiter holds peaks. It is no protection against too much average power.

Measure at a low level with a microphone on the axis, and change the depths until the null check is deepest.

## See also

- [Active bi-amp and tri-amp alignment engine](active-speaker-biamp-alignment-engine.md), for subs, three ways and listening height
- [Phase and crossover alignment guide](guides/phase-and-crossover-alignment-guide.md)
- [Active bi-amp guide](guides/active-biamp-guide.md)
