# Subwoofer Qtc alignment guide

A subwoofer that booms under the bench often has nothing wrong with it except a box that is too small. This engine takes
the Thiele-Small values of the driver and the volume of the box, says how the two fit together, and writes a CamillaDSP
configuration that tames the hump with a cut. It never boosts.

The code is `garage_audio/sub_qtc_alignment_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens no
audio device and no network connection, plays nothing and changes no setting. It calculates from the values you type in and
measures nothing.

## Quick start

Run these from the top folder of the repository:

<!-- exit 0 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --list-presets
```

```text
butterworth_12in_sealed_qtc_071_optimal    12 inch driver in 60 L sealed: maximally flat.
under_bench_compact_car_sub_qtc_115_boomy  Car subwoofer in a 17.8 L sealed box under the bench: boomy, gets a cut.
ported_15in_garage_sub_30hz_fb_guarded     15 inch driver in 170 L ported at 30 Hz, with the subsonic high-pass.
ebp_mismatch_low_ebp_in_ported_box_warn    Driver with an EBP of 37 in a ported box: a sealed one suits it better.
unsafe_positive_linkwitz_transform_boost   Asks for a Linkwitz transform that boosts the bass. Refused.
unsafe_qts_exceeds_qes                     Qts above Qes, which no driver can have. Refused.
```

The last two show what is refused. `--json` prints JSON, and `--emit-yaml` prints only the CamillaDSP configuration.

## What Qtc says about a sealed box

The air in a sealed box is a second spring for the cone. A smaller box is a stiffer spring, which raises both the resonance
and its Q:

```text
alpha = Vas / Vb        Qtc = Qts * sqrt(1 + alpha)        Fc = Fs * sqrt(1 + alpha)
```

| Qtc | Hump | F3 | What it sounds like |
|---|---|---|---|
| below 0.55 | none | well above Fc | Overdamped: tight, but the bass falls early. The box is larger than needed |
| 0.577 (Bessel) | none | 1.27 Fc | Best transient response |
| 0.707 (Butterworth) | none | Fc | Maximally flat. The usual target |
| 0.85 | 0.4 dB | 0.86 Fc | Slightly full. Above this the engine adds the cut |
| 1.0 | 1.2 dB | 0.79 Fc | Warm, then boomy |
| 1.2 | 2.4 dB | 0.74 Fc | Typical compact car box under a bench: one-note bass |

The F3 column is relative to Fc, and Fc itself rises as the box shrinks. A small box does not play deeper.

<!-- exit 0 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --preset butterworth_12in_sealed_qtc_071_optimal
```

```text
butterworth_12in_sealed_qtc_071_optimal: pass
  Driver     Fs 25 Hz, Qts 0.5, Qes 0.55, Vas 60 L
  EBP        45.5, favors: sealed
  Box        sealed, 60 L, alpha 1.000
  Alignment  Qtc 0.707, Fc 35.4 Hz, F3 35.4 Hz
  Hump       0.00 dB
  Damping    none needed
  Protection high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  [SEALED_QTC_OPTIMAL]
  [NO_POSITIVE_LINKWITZ_BOOST_VERIFIED]
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

## A boomy box gets a cut, not a boost

<!-- exit 0 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --preset under_bench_compact_car_sub_qtc_115_boomy
```

```text
under_bench_compact_car_sub_qtc_115_boomy: pass
  Driver     Fs 30 Hz, Qts 0.55, Qes 0.62, Vas 60 L
  EBP        48.4, favors: sealed
  Box        sealed, 17.8 L, alpha 3.371
  Alignment  Qtc 1.150, Fc 62.7 Hz, F3 46.8 Hz
  Hump       2.12 dB at 79.5 Hz
  Damping    Peaking -2.12 dB at 79.54 Hz, Q 0.7071
  Protection high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  [SEALED_HIGH_QTC_BOOMY_DAMPED]
  [NO_POSITIVE_LINKWITZ_BOOST_VERIFIED]
  Note: The cut flattens the hump, but it adds no deep bass. A larger box lowers Qtc and Fc.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The cut has the height of the hump and sits at its frequency. Its Q is fixed at 0.7071, so that box and cut together stay at
or below 0 dB. A narrower cut would leave shoulders on both sides. The price is a shallow dip above the hump, 0.23 dB here.

A Linkwitz transform goes further: it moves the box to a lower Fc by boosting everything below the old one. That is refused
here. For the same level, the excursion of the cone grows with the square of the falling frequency: one octave lower needs
four times as much, or 12 dB, and 16 times the amplifier power. A small driver under a bench reaches its stop long before
that. The cut costs neither excursion nor power.

The cut cannot add deep bass. For that, build a larger box, or stuff the one you have. Loose polyfil makes a sealed box act
as if it were larger, and the engine counts 15 % for it. That is a rule of thumb; the real gain depends on the filling:

<!-- exit 0 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --preset under_bench_compact_car_sub_qtc_115_boomy --polyfil-stuffing
```

```text
custom: pass
  Driver     Fs 30 Hz, Qts 0.55, Qes 0.62, Vas 60 L
  EBP        48.4, favors: sealed
  Box        sealed, 17.8 L, counts as 20.47 L with polyfil, alpha 2.931
  Alignment  Qtc 1.091, Fc 59.5 Hz, F3 45.2 Hz
  Hump       1.78 dB at 78.1 Hz
  Damping    Peaking -1.78 dB at 78.13 Hz, Q 0.7071
  Protection high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  [SEALED_HIGH_QTC_BOOMY_DAMPED]
  [NO_POSITIVE_LINKWITZ_BOOST_VERIFIED]
  Note: The cut flattens the hump, but it adds no deep bass. A larger box lowers Qtc and Fc.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The model is of the box alone. A garage adds modes of its own, which can be larger than this hump. Measure before you trust
the sound of one place in the room.

## Sealed or ported: the EBP

The efficiency bandwidth product is `EBP = Fs / Qes`. It is a quick guide to the box that a driver was made for:

| EBP | Favors | Flag `EBP_ENCLOSURE_MISMATCH_WARN` |
|---|---|---|
| below 50 | sealed | ported box with an EBP below 45 |
| 50 to 90 | either | |
| above 90 | ported | sealed box with an EBP above 95 |

<!-- exit 0 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --preset ebp_mismatch_low_ebp_in_ported_box_warn
```

```text
ebp_mismatch_low_ebp_in_ported_box_warn: warn
  Driver     Fs 26 Hz, Qts 0.6, Qes 0.7, Vas 80 L
  EBP        37.1, favors: sealed
  Box        ported, 90 L, Fb 26 Hz
  Ratios     Vb/Vas 1.12, Fb/Fs 1.00
  Protection high-pass 19.5 Hz (floor 19.5 Hz), limiter -1 dBFS
  [PORTED_SUBSONIC_GUARD_ACTIVE]
  [EBP_ENCLOSURE_MISMATCH_WARN]
  [NO_POSITIVE_LINKWITZ_BOOST_VERIFIED]
  Note: An EBP of 37.1 favors a sealed box, not a ported one.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A mismatch is a warning, and the exit status stays 0. The box works, but another kind would suit the driver better.

## Ported boxes

Below its tuning a ported box no longer holds the cone. The subsonic high-pass is therefore mandatory, at the higher of
18 Hz and 0.75 Fb or above. Without `--sub-hpf-hz` the engine uses this floor.

<!-- exit 0 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --preset ported_15in_garage_sub_30hz_fb_guarded
```

```text
ported_15in_garage_sub_30hz_fb_guarded: pass
  Driver     Fs 29 Hz, Qts 0.31, Qes 0.33, Vas 220 L
  EBP        87.9, favors: either
  Box        ported, 170 L, Fb 30 Hz
  Ratios     Vb/Vas 0.77, Fb/Fs 1.03
  Protection high-pass 22.5 Hz (floor 22.5 Hz), limiter -1 dBFS
  [PORTED_SUBSONIC_GUARD_ACTIVE]
  [NO_POSITIVE_LINKWITZ_BOOST_VERIFIED]
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A corner below the floor is refused, never moved:

<!-- exit 2 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --preset ported_15in_garage_sub_30hz_fb_guarded --sub-hpf-hz 20
```

```text
error: sub_hpf_hz: 20 Hz is refused, as it is below the floor of 22.5 Hz (the higher of 18 Hz and 0.75 of the tuning of 30 Hz)
```

The engine calculates no response for a ported box. It gives the ratios `Vb/Vas` and `Fb/Fs`, with a note outside 0.3 to 2
and 0.7 to 1.4, which are rules of thumb. For cone excursion use the
[subwoofer excursion protection guide](subwoofer-excursion-protection-engine.md), and for port noise the
[port velocity guide](port-velocity-advisor.md).

## Your own subwoofer

Take the values from the data sheet. `--vb-liters` is the net volume, without the driver, the braces and the port:

<!-- exit 0 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --enclosure-type sealed --fs-hz 28 --qts 0.42 --qes 0.46 \
  --vas-liters 75 --vb-liters 40 --limiter-db -2
```

```text
custom: pass
  Driver     Fs 28 Hz, Qts 0.42, Qes 0.46, Vas 75 L
  EBP        60.9, favors: either
  Box        sealed, 40 L, alpha 1.875
  Alignment  Qtc 0.712, Fc 47.5 Hz, F3 47.1 Hz
  Hump       0.00 dB
  Damping    none needed
  Protection high-pass 18 Hz (floor 18 Hz), limiter -2 dBFS
  [SEALED_QTC_OPTIMAL]
  [NO_POSITIVE_LINKWITZ_BOOST_VERIFIED]
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

An option given together with `--preset` replaces that value of the preset.

## Emit the configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --preset under_bench_compact_car_sub_qtc_115_boomy --emit-yaml
```

```text
# Cut-only subwoofer alignment: under_bench_compact_car_sub_qtc_115_boomy
# Output: 0 subwoofer, from both inputs
# Replace both device names, and set the format and channel counts of your interface.
# There is no crossover low-pass here: add the one of your system.
# Never boost, and never remove the limiter or the subsonic high-pass.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 1, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  subsonic_highpass: {"type": "Biquad", "parameters": {"type": "Highpass", "freq": 18.0, "q": 0.7071}}
  qtc_damping_cut: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 79.54, "q": 0.7071, "gain": -2.12}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
mixers:
  to_sub: {"channels": {"in": 2, "out": 1}, "mapping": [{"dest": 0, "sources": [{"channel": 0, "gain": -6.0206}, {"channel": 1, "gain": -6.0206}]}]}
pipeline:
  - {"type": "Mixer", "name": "to_sub"}
  - {"type": "Filter", "channels": [0], "names": ["subsonic_highpass", "qtc_damping_cut", "limiter"]}
```

Both inputs are mixed at -6.02 dB each, so that the sum cannot exceed 0 dB. A ported box gets a high-pass of 24 dB per
octave instead of 12. The limiter is last. The engine reads the text back and checks it with the
[DSP linter](../garage_audio/dsp_linter.py); it prints nothing that has a violation or a warning.

Set the device names to yours, add the crossover low-pass, which is not in it, and run `camilladsp --check` on the file.
Start at a low volume. For more than one subwoofer see the [multi-sub guide](multisub-optimizer-engine.md).

## Safety bounds

These are refused with exit status 2 and a message on stderr:

| Setting | Allowed |
|---|---|
| `allow_positive_linkwitz_boost` | never |
| `fs_hz` | above 0, at most 200 Hz |
| `qts` | above 0, at most 2.5, and not above `qes`, as 1/Qts = 1/Qes + 1/Qms |
| `qes` | above 0, at most 3.0 |
| `vas_liters`, `vb_liters` | above 0, at most 2000 L |
| `fb_hz` | above 5, at most 120 Hz; mandatory for a ported box |
| `sub_hpf_hz` | sealed from 18 Hz, ported from the higher of 18 Hz and 0.75 Fb; at most 120 Hz |
| `limiter_db` | -12.0 to -0.1 dBFS; default -1.0 |

Values that are not finite numbers, an unknown enclosure and an unknown preset are refused too. So is a sealed box so small
that its hump lies above 500 Hz or 24 dB, which is most likely a typing error.

<!-- exit 2 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --preset unsafe_positive_linkwitz_transform_boost
```

```text
error: allow_positive_linkwitz_boost: refused; a Linkwitz transform that boosts the bass multiplies cone excursion and amplifier power. This engine only cuts.
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.sub_qtc_alignment_engine --preset unsafe_qts_exceeds_qes
```

```text
error: qts: 0.6 is above qes 0.45, which is impossible, as 1/Qts = 1/Qes + 1/Qms
```

## Flags

| Flag | Meaning |
|---|---|
| `SEALED_QTC_OPTIMAL` | Qtc from 0.60 to 0.80 |
| `SEALED_HIGH_QTC_BOOMY_DAMPED` | Qtc above 0.85, and the cut is in the configuration |
| `SEALED_OVERDAMPED_LARGE_BOX` | Qtc below 0.55 |
| `EBP_ENCLOSURE_MISMATCH_WARN` | The driver suits the other kind of box |
| `PORTED_SUBSONIC_GUARD_ACTIVE` | Ported box with its mandatory high-pass |
| `NO_POSITIVE_LINKWITZ_BOOST_VERIFIED` | On every accepted result: no gain in the configuration is above 0 dB |

A Qtc between these ranges, such as 0.577 or 0.82, has no flag of its own. Nothing is wrong with it.

## Test

```sh
python3 scripts/run-synthetic-tests sub_qtc_alignment_engine.py
```
