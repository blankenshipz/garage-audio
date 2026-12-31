# Passive crossover Zobel engine

A garage two-way that sounds shouty around the crossover often has a woofer with a high voice-coil inductance and no Zobel network. This
engine sizes the two parts that fix it, the L-pad for a tweeter that is too loud and the protection capacitor for a bi-amped one. Until the
parts are in, it writes a CamillaDSP configuration that turns the shout down. **It only ever cuts.**

```sh
python3 -m garage_audio.passive_crossover_zobel_engine --preset passive_8in_high_inductance_no_zobel_trimmed
```

```text
Preset: passive_8in_high_inductance_no_zobel_trimmed
  Woofer             Re 6 ohm, Le 1.2 mH
  Crossover          2500 Hz, passive
  Impedance there    19.78 ohm, 3.30 times Re
  Zobel              7.50 ohm + 21.33 uF (recommended)
  Shout peak         5.18 dB (estimate)
  DSP trim           -5.18 dB at 2500 Hz, Q 1
  L-pad              none
  Tweeter capacitor  21.22 uF, corner 1250 Hz (for bi-amp use only)
  Subsonic filter    20 Hz, sealed
  Limiter            -1 dBFS, last on every output
  DSP linter         pass, 0 violations, 0 warnings
Flags:
  UNCOMPENSATED_INDUCTANCE_SHOUT_TRIMMED
  ZOBEL_NETWORK_RECOMMENDED
  NO_POSITIVE_CROSSOVER_BOOST_VERIFIED
```

It is read-only: it plays nothing, opens no device and writes no file. The results are calculations from a few datasheet values. Measure the
finished speaker before you trust them.

## Why a high-inductance woofer shouts

A voice coil is a resistor `Re` in series with an inductance `Le`, so its impedance rises with frequency:

```text
X_L = 2 pi f Le        |Z| = sqrt(Re^2 + X_L^2)        rise ratio = |Z| / Re
```

A second-order passive low-pass is a coil in series and a capacitor in parallel with the woofer, and it is designed for a fixed load. The
woofer damps the resonance of these two parts. When its impedance rises to three times `Re`, that damping is mostly gone: the filter rings up
near its corner and the woofer plays on into the range where ears are most sensitive.

The engine estimates the peak for a passive crossover without a Zobel, when the rise ratio is above 1.35:

```text
shout peak = min(6, 20 log10(min(2, sqrt(rise ratio)))) dB
```

This is a rule of thumb and not a simulation. The real peak depends on the coil, the capacitor and the cone.

## Build a Zobel network

A Zobel is **one resistor and one capacitor in series, connected across the woofer terminals**, after the low-pass. As the coil's impedance
rises, the Zobel's falls, and the crossover sees a nearly constant load.

```text
Rz = 1.25 Re        Cz = Le / Rz^2
```

Worked example, for `Re` 6 ohm and `Le` 1.2 mH:

1. Rz = 1.25 x 6 = 7.5 ohm.
2. Cz = 0.0012 / 7.5^2 = 0.00002133 F = 21.33 uF. Buy 22 uF.
3. Use a non-polarized film or bipolar capacitor and a power resistor. [The network engine](passive-crossover-network-engine.md) works out the
   resistor's heat at your amplifier power.
4. Switch the amplifier off and unplug it before you open the speaker. Mount the resistor away from wood and damping material.
5. Tell the engine with `--has-zobel-installed`. The trim then goes away, so the shout is not corrected twice.

```sh
python3 -m garage_audio.passive_crossover_zobel_engine --preset passive_6in_with_zobel_clean
```

```text
Preset: passive_6in_with_zobel_clean
  Woofer             Re 5.6 ohm, Le 0.6 mH
  Crossover          2800 Hz, passive
  Impedance there    11.95 ohm, 2.13 times Re
  Zobel              7.00 ohm + 12.24 uF (installed)
  Shout peak         0.00 dB (estimate)
  DSP trim           none
  L-pad              none
  Tweeter capacitor  18.95 uF, corner 1400 Hz (for bi-amp use only)
  Subsonic filter    33.75 Hz, ported
  Limiter            -1 dBFS, last on every output
  DSP linter         pass, 0 violations, 0 warnings
Flags:
  IMPEDANCE_WELL_CONTROLLED
  NO_POSITIVE_CROSSOVER_BOOST_VERIFIED
```

## Match a hot tweeter with an L-pad

Horns and many dome tweeters are louder than the woofer. A single series resistor lowers the level, but the crossover then sees a higher
load and its corner moves. An L-pad uses two resistors, one in series and one across the tweeter, so that **the load stays the same and the
crossover frequency with it**:

```text
K = 10^(dB / 20)        Rs = Rt (K - 1) / K        Rp = Rt / (K - 1)        Rs + (Rp || Rt) = Rt
```

The engine checks the last identity to 1e-9 ohm.

```sh
python3 -m garage_audio.passive_crossover_zobel_engine --preset hot_horn_tweeter_6db_lpad_matched
```

```text
Preset: hot_horn_tweeter_6db_lpad_matched
  Woofer             Re 6.2 ohm, Le 0.8 mH
  Crossover          1800 Hz, passive
  Impedance there    10.97 ohm, 1.77 times Re
  Zobel              7.75 ohm + 13.32 uF (installed)
  Shout peak         0.00 dB (estimate)
  DSP trim           none
  L-pad              series 2.99 ohm, parallel 6.03 ohm, input 6.00 ohm
  Tweeter capacitor  29.47 uF, corner 900 Hz (for bi-amp use only)
  Subsonic filter    20 Hz, sealed
  Limiter            -1 dBFS, last on every output
  DSP linter         pass, 0 violations, 0 warnings
Flags:
  IMPEDANCE_WELL_CONTROLLED
  LPAD_SIZED_FOR_TWEETER_MATCH
  NO_POSITIVE_CROSSOVER_BOOST_VERIFIED
```

The identity holds for the resistance that you enter. A real tweeter's impedance changes with frequency, most of all at its resonance.

## Protect a bi-amped tweeter

In an active system the tweeter is wired straight to its amplifier. A wrong channel, a lost configuration or a thump at switch-on then
reaches it at full range. A capacitor in series is a last defence that no software can switch off.

```text
corner = max(800 Hz, crossover / 2)        C = 1 / (2 pi Rt corner)
```

The corner is below the crossover, to disturb it less, and never below 800 Hz. It is only a first-order filter: it does not replace the
high-pass in the DSP, and it still adds some phase shift at the crossover. Measure with the capacitor in place. If there is an L-pad, put the
capacitor before it. The capacitor is always reported, and required only with `--active-biamp-mode`.

```sh
python3 -m garage_audio.passive_crossover_zobel_engine --preset active_biamp_2way_tweeter_protected
```

```text
Preset: active_biamp_2way_tweeter_protected
  Woofer             Re 5.8 ohm, Le 0.9 mH
  Crossover          2000 Hz, active bi-amp
  Impedance there    12.71 ohm, 2.19 times Re
  Zobel              7.25 ohm + 17.12 uF (not needed)
  Shout peak         0.00 dB (estimate)
  DSP trim           none
  L-pad              none
  Tweeter capacitor  26.53 uF, corner 1000 Hz (required)
  Subsonic filter    20 Hz, sealed
  Limiter            -1 dBFS, last on every output
  DSP linter         pass, 0 violations, 0 warnings
Flags:
  IMPEDANCE_WELL_CONTROLLED
  ACTIVE_BIAMP_TWEETER_GUARD_ACTIVE
  NO_POSITIVE_CROSSOVER_BOOST_VERIFIED
```

Outputs 0 and 1 are then the woofers, and 2 and 3 the tweeters. Check the wiring at a very low level first. The
[active bi-amp guide](guides/active-biamp-crossover-guide.md) has the steps.

## Why the trim only cuts

- **A boost costs headroom and heat.** 6 dB more takes four times the power, in the range where a small tweeter has the least to spare.
- **A dip at a crossover is often a cancellation.** Both drivers get the same boost and still cancel.
- **A wrong cut is harmless.** If the estimate is too high, the speaker sounds a little dull. Nothing breaks.

From 1.2 dB the engine adds one peaking filter at the crossover, with Q 1.0 and the gain at minus the estimated peak. Behind a passive
crossover the DSP cannot reach the woofer alone, so the trim lowers the tweeter around the crossover too. The Zobel is the real repair.

```sh
python3 -m garage_audio.passive_crossover_zobel_engine --emit-yaml
```

```yaml
title: "Two-way speaker protection, cut-only"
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
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 20.0
      order: 2
  shout_trim:
    type: Biquad
    parameters:
      type: Peaking
      freq: 2500.0
      q: 1.0
      gain: -5.181068691199483
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, shout_trim, output_limiter]
```

The devices are placeholders: put in your own. The limiter is last on every output, and each configuration must pass the
[DSP linter](dsp-linter.md) without a violation or a warning before it is given out.

## Presets

| Preset | Result |
|---|---|
| `passive_8in_high_inductance_no_zobel_trimmed` | Default. Trimmed by 5.18 dB, Zobel recommended |
| `passive_6in_with_zobel_clean` | Ported box with a Zobel, nothing to trim |
| `active_biamp_2way_tweeter_protected` | Capacitor of 26.53 uF, tweeter high-pass at 2000 Hz |
| `hot_horn_tweeter_6db_lpad_matched` | L-pad of 2.99 and 6.03 ohm |
| `unsafe_boost_crossover_dip` | Refused, exit status 2 |
| `unsafe_500hz_tweeter_crossover` | Refused, exit status 2 |

```sh
python3 -m garage_audio.passive_crossover_zobel_engine --preset unsafe_500hz_tweeter_crossover
```

```text
refused: crossover_hz: 500 Hz is outside 800 to 8000 Hz; the tweeter needs a crossover of at least 800 Hz
```

## Your own speaker

Fields that you leave out come from the preset, so give all that you know:

```sh
python3 -m garage_audio.passive_crossover_zobel_engine --woofer-re-ohm 5.4 --woofer-le-mh 0.9 --crossover-hz 2200 --tweeter-re-ohm 4.8 --tweeter-attenuation-db 3
python3 -m garage_audio.passive_crossover_zobel_engine --enclosure-type ported --fb-hz 42 --json
python3 -m garage_audio.passive_crossover_zobel_engine --list-presets
```

`--json` gives the full report with the linter verdict and the configuration. `--no-has-zobel-installed` and `--no-active-biamp-mode` switch
off what a preset has on. The exit status is 0 for a safe result and 2 for a refusal or wrong arguments, with the reason on stderr.

## Fields and safety bounds

Anything outside these bounds is refused, as are NaN, infinities and values of the wrong type.

| Field | Default | Typical | Hard bounds |
|---|---|---|---|
| `woofer_re_ohm` | 6.0 | 2 to 16 | 1.5 to 32 |
| `woofer_le_mh` | 1.2 | 0.05 to 6 | 0.01 to 10 |
| `crossover_hz` | 2500 | 800 to 6000 | 800 to 8000 |
| `has_zobel_installed` | false | | true or false |
| `tweeter_re_ohm` | 6.0 | 3 to 8 | 1.5 to 32 |
| `tweeter_attenuation_db` | 0 | 0 to 15 | 0 to 20 |
| `active_biamp_mode` | false | | true or false |
| `limiter_db` | -1.0 | -6 to -1 | -12 to -0.1 |
| `enclosure_type` | sealed | | sealed or ported |
| `fb_hz` | none | 30 to 60 | 10 to 200, required if ported and unused if sealed |
| `sub_hpf_hz` | 20 sealed, the floor if ported | 20 to 50 | 10 to 200; ported at least max(18, 0.75 `fb_hz`) |
| `boost_crossover_dip` | false | | true is always refused |

## Flags

| Flag | Meaning |
|---|---|
| `IMPEDANCE_WELL_CONTROLLED` | The estimated peak is below 1.2 dB |
| `UNCOMPENSATED_INDUCTANCE_SHOUT_TRIMMED` | The peak is 1.2 dB or more, and the DSP cuts it |
| `ZOBEL_NETWORK_RECOMMENDED` | Passive, without a Zobel, and a rise ratio above 1.35 |
| `ACTIVE_BIAMP_TWEETER_GUARD_ACTIVE` | Bi-amp mode: tweeter high-pass in the DSP, and the capacitor is required |
| `LPAD_SIZED_FOR_TWEETER_MATCH` | An L-pad was calculated |
| `NO_POSITIVE_CROSSOVER_BOOST_VERIFIED` | No gain in the configuration is above 0 dB |

## Related

- [Passive crossover network engine](passive-crossover-network-engine.md): the whole two-way network, simulated
- [Passive crossover and cabling guide](guides/passive-crossover-and-cabling-guide.md)
- [Limiter advisor](limiter-advisor.md)
- [Speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md)

The outputs on this page are checked by the tests:

```sh
python3 -m unittest tests/passive_crossover_zobel_engine.py
```
