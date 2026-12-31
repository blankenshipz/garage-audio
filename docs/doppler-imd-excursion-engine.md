# Doppler IMD, excursion and sub-relief high-pass engine

This engine answers one question about a small 2-way speaker: what does the bass do to the voices? It calculates how far a bass tone moves the
woofer, how much that movement modulates a midrange tone on the same cone, and what a high-pass with a subwoofer changes. Then it writes a
cut-only CamillaDSP configuration that the [DSP linter](dsp-linter.md) has checked. The code is
`garage_audio/doppler_imd_excursion_engine.py`, standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## Why small speakers get muddy when they are loud

In a 2-way speaker the woofer plays the bass and most of the voices, up to a crossover at about 2 kHz. A garage is large and noisy, so the level goes
up, and without a subwoofer the small cone has to do all the bass as well. Two things follow.

**The cone runs out of travel.** The sound pressure of a small piston depends on its acceleration. Half the frequency at the same level therefore
needs four times the excursion (1/f²), and 6 dB more needs twice. A 5.25 inch woofer at 95 dB and 45 Hz would have to move 11 mm each way.
Many can do 4 to 6 mm. Beyond Xmax the motor and the suspension are no longer linear, and the driver can be damaged.

**The voices ride on the moving cone.** While the bass moves the cone towards you and away, a voice from the same cone is shifted up and down in
frequency. This Doppler effect is frequency modulation: a 1500 Hz tone gets sidebands at 1500 ± 45 Hz that are not in the music. It happens
even in a perfectly linear driver. It grows with the excursion and with the midrange frequency.

An equalizer cannot remove the sidebands. Less excursion can.

## What a sub-relief high-pass does

An 80 to 100 Hz high-pass on the 2-way speakers hands the bass to a subwoofer, whose cone plays no voices. With a 4th-order Linkwitz-Riley (LR4)
filter at 90 Hz, a 45 Hz tone reaches the small woofer 24.6 dB lower. Excursion and Doppler IMD both fall to 1/17.

## Run it

A bookshelf speaker without a subwoofer at 95 dB:

<!-- exit 0 -->
```sh
python3 -m garage_audio.doppler_imd_excursion_engine --preset bookshelf_5_25_full_range_95db_overexcursion
```

```text
bookshelf_5_25_full_range_95db_overexcursion: warn
  5.25 inch, Xmax 5 mm, 95 dB at 1 m, half_space, 45 Hz under 1500 Hz
  High-pass          none, full-range
  Full-range           11.06 mm   221.1 % of Xmax  Doppler IMD  21.48 % (-13.4 dB)
  After trim            5.00 mm    99.9 % of Xmax  Doppler IMD   9.71 % (-20.3 dB)
  IMD reduction      24.6 dB to 1.26 %, if you added LR4 90 Hz (reference, not applied)
  Protection trim    -6.90 dB
  Flags              WOOFER_XMAX_OVEREXCURSION, AUDIBLE_DOPPLER_IMD_WARN, EXCURSION_CUT_TRIM_APPLIED
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The cone would need 221 % of Xmax. The trim of -6.90 dB brings it back to its limit, but turns down everything and still leaves much IMD. The
reference line shows what a high-pass would do instead. The same speaker with a subwoofer, at 92 dB:

<!-- exit 0 -->
```sh
python3 -m garage_audio.doppler_imd_excursion_engine --preset bookshelf_5_25_with_90hz_lr4_sub_relief_clean
```

```text
bookshelf_5_25_with_90hz_lr4_sub_relief_clean: pass
  5.25 inch, Xmax 5 mm, 92 dB at 1 m, half_space, 45 Hz under 1500 Hz
  High-pass          LR4 90 Hz
  Full-range            7.83 mm   156.5 % of Xmax  Doppler IMD  15.21 % (-16.4 dB)
  After high-pass       0.46 mm     9.2 % of Xmax  Doppler IMD   0.89 % (-41.0 dB)
  IMD reduction      24.6 dB from LR4 90 Hz
  Protection trim    0.00 dB
  Flags              SUB_RELIEF_HPF_ACTIVE, WOOFER_MIDRANGE_CLEAN
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Not everything is clean with a high-pass. At 95 dB this speaker has 1.26 % and still gets the warning, though it had 21.48 % before:

<!-- exit 0 -->
```sh
python3 -m garage_audio.doppler_imd_excursion_engine --preset bookshelf_5_25_with_90hz_lr4_sub_relief_clean --target-spl-db-1m 95
```

```text
custom: warn
  5.25 inch, Xmax 5 mm, 95 dB at 1 m, half_space, 45 Hz under 1500 Hz
  High-pass          LR4 90 Hz
  Full-range           11.06 mm   221.1 % of Xmax  Doppler IMD  21.48 % (-13.4 dB)
  After high-pass       0.65 mm    13.0 % of Xmax  Doppler IMD   1.26 % (-38.0 dB)
  IMD reduction      24.6 dB from LR4 90 Hz
  Protection trim    0.00 dB
  Flags              AUDIBLE_DOPPLER_IMD_WARN, SUB_RELIEF_HPF_ACTIVE
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Use your own values without a preset, or replace those of one as above:

<!-- exit 0 -->
```sh
python3 -m garage_audio.doppler_imd_excursion_engine --cone-diameter-in 6.5 --xmax-mm 6 --target-spl-db-1m 90 --highpass-hz 80 --highpass-slope LR4
```

```text
custom: pass
  6.5 inch, Xmax 6 mm, 90 dB at 1 m, half_space, 45 Hz under 1500 Hz
  High-pass          LR4 80 Hz
  Full-range            4.06 mm    67.6 % of Xmax  Doppler IMD   7.88 % (-22.1 dB)
  After high-pass       0.37 mm     6.2 % of Xmax  Doppler IMD   0.72 % (-42.9 dB)
  IMD reduction      20.8 dB from LR4 80 Hz
  Protection trim    0.00 dB
  Flags              SUB_RELIEF_HPF_ACTIVE, WOOFER_MIDRANGE_CLEAN
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Unsafe requests are refused with exit status 2:

<!-- exit 2 -->
```sh
python3 -m garage_audio.doppler_imd_excursion_engine --preset unsafe_allow_overexcursion
```

```text
error: allow_woofer_overexcursion: driving a woofer beyond Xmax is never allowed
```

| Preset | Result |
|---|---|
| `bookshelf_5_25_full_range_95db_overexcursion` | beyond Xmax, trim needed |
| `bookshelf_5_25_with_90hz_lr4_sub_relief_clean` | clean at 92 dB with a subwoofer |
| `studio_6_5_moderate_doppler_imd_warn` | 38 % of Xmax, but 4.43 % Doppler IMD |
| `pa_10in_high_eff_80hz_lr4_headroom` | clean at 100 dB, 8 % of Xmax |
| `unsafe_allow_overexcursion` | refused |
| `unsafe_vocal_below_bass` | refused |

`--list-presets` lists them, `--json` prints the whole report and `--emit-yaml` only the configuration.

## The formulas

| Quantity | Formula |
|---|---|
| Piston area | `Sd = pi/4 * d_eff^2`, `d_eff = 0.82 * cone_diameter_in * 0.0254` |
| Pressure | `p_rms = 20e-6 * 10^(target_spl_db_1m / 20)` |
| Peak excursion, one-way | `X = p_rms * Omega * r * sqrt(2) / (rho * (2*pi*f_bass)^2 * Sd)`, `r` = 1 m |
| Solid angle | `Omega` = `2*pi` for `half_space`, `4*pi` for `free_field` (twice the excursion) |
| High-pass, `x = f_bass / fc` | LR2 `x^2/(1+x^2)`, LR4 `x^4/(1+x^4)`, BW4 `x^4/sqrt(1+x^8)` |
| Modulation index | `beta = 2*pi*f_vocal*X / c` |
| Doppler IMD | `beta/sqrt(2) * 100` %, `20*log10(beta/sqrt(2))` dB |
| Protection trim | `20*log10(xmax_mm / x_mm)` beyond Xmax, else 0; never above 0 dB |

`X`, the utilization and the flags are for the cone after the high-pass and before the trim. The report has the values before the high-pass and after
the trim too. The configuration takes the trim rounded down to 0.01 dB.

| Flag | Meaning |
|---|---|
| `WOOFER_XMAX_OVEREXCURSION` | more than 100 % of Xmax |
| `AUDIBLE_DOPPLER_IMD_WARN` | Doppler IMD of 1 % or more |
| `SUB_RELIEF_HPF_ACTIVE` | a high-pass is set |
| `EXCURSION_CUT_TRIM_APPLIED` | the trim is below 0 dB |
| `WOOFER_MIDRANGE_CLEAN` | within Xmax and below 1 % |

## What it does not tell you

- **Only one bass tone is judged.** Without a high-pass, lower tones need more excursion, so choose the lowest one you play loud. With LR4 and
  BW4 the cone moves most near the corner frequency: also run it with `--bass-freq-hz` at the corner. With LR2, use the lowest tone.
- **The trim protects at the level you give.** It assumes that the speaker plays at the target level at the present gain. Playing louder needs more
  cut, and the limiter is set in dBFS and does not know the excursion.
- **1 % is a guide value**, not a hearing threshold. Music with steady bass under a clear voice shows the effect most.
- **IMD is a first-order value.** From about `beta` = 0.5 (35 %) read it as "far too much" and not as a measured percentage.
- **The model is a closed box in open space.** Ports, room gain and the other distortion of the driver are not in it. The
  [driver excursion advisor](driver-excursion-advisor.md) covers ports and heat.

## Using the configuration

The configuration has the high-pass if one is set, the trim, and the limiter last, on both outputs. The device names are placeholders. It has no
subwoofer output: add one with a matching low-pass, or the bass is missing. The [crossover designer](crossover-designer-engine.md)
and the [subwoofer excursion protection engine](subwoofer-excursion-protection-engine.md) help with that side. An LR2 crossover needs one side
with inverted polarity; an LR4 one does not.

## Safety bounds

These requests are refused with exit status 2 and a message on stderr. No configuration is written.

| Input | Accepted |
|---|---|
| `allow_woofer_overexcursion` | only false |
| `cone_diameter_in` | above 0, at most 24 inch |
| `xmax_mm` | above 0, at most 50 mm, one-way |
| `target_spl_db_1m` | 40 to 125 dB |
| `bass_freq_hz` | 15 to 300 Hz |
| `vocal_freq_hz` | above `bass_freq_hz`, at most 20000 Hz |
| `highpass_hz` | none, or 18 to 500 Hz; 40 to 200 Hz is the useful range |
| `highpass_slope` | `LR2`, `LR4`, `BW4` |
| `radiation` | `half_space`, `free_field` |
| `limiter_db` | -12.0 to -0.1 dBFS |
| `speed_of_sound_m_s` | 300 to 400 m/s |
| `air_density_kg_m3` | 0.8 to 1.6 kg/m³ |

Numbers must be finite; true and false are no numbers. A cone so small that it needs more than 150 dB of cut is refused too. Every emitted text is read
back and must pass the linter without a violation or a warning.

High levels also harm hearing. See the [hearing safety advisor](hearing-safety-advisor.md) before you raise the target.
