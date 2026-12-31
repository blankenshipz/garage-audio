# Speaker cable, damping factor and ripple guide

A long, thin speaker cable does three things in a garage: it turns amplifier power into heat, it loosens the grip of the
amplifier on the woofer, and it bends the frequency response. This engine calculates all three from the length and gauge
of the cable, names the thinnest copper gauge that is good enough, and writes a CamillaDSP configuration that trims the
bent response with a cut. It never boosts.

The code is `garage_audio/speaker_cable_damping_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens
no audio device and no network connection, plays nothing and changes no setting. It calculates from the values you type in
and measures nothing.

## Which gauge for which run

The thinnest copper gauge that keeps the ripple at or below 0.25 dB and the damping factor at or above 20. The length is
one way, from the amplifier to the speaker:

<!-- table gauge -->
| Run | 4 ohm speaker | 8 ohm speaker |
|---|---|---|
| 2 m | 16 AWG | 20 AWG |
| 3 m | 14 AWG | 18 AWG |
| 5 m | 12 AWG | 16 AWG |
| 8 m | 10 AWG | 14 AWG |
| 10 m | 10 AWG | 14 AWG |
| 15 m | shorter run | 12 AWG |
| 20 m | shorter run | 10 AWG |
| 30 m | shorter run | shorter run |

These rows are output of the engine at 20 C with its default amplifier (0.04 ohm). The 4 ohm speaker falls to 3.2 ohm and
peaks at 25 ohm, the 8 ohm one falls to 6.4 ohm and peaks at 40 ohm. "Shorter run" means that even 10 AWG misses a target:
use 10 AWG and move the amplifier closer. The targets are strict. A cable that misses them slightly still works, as the
ripple only becomes worth a cut at 0.5 dB.

A lower AWG number is a thicker wire. An 8 ohm speaker tolerates about twice the resistance of a 4 ohm one.

## Quick start

Run these from the top folder of the repository:

<!-- exit 0 -->
```sh
python3 -m garage_audio.speaker_cable_damping_engine --list-presets
```

```text
short_12awg_copper_8ohm_optimal            5 m of 12 AWG copper to an 8 ohm bookshelf speaker: nothing to fix.
long_patio_18awg_cca_4ohm_ripple_and_loss  25 m of 18 AWG CCA to a 4 ohm patio speaker at 35 C: ripple, loss, gets a cut.
ceiling_rafter_16awg_copper_4ohm_moderate  6 m of 16 AWG copper along the rafters to a 4 ohm speaker: usable, not optimal.
ported_sub_14awg_50ft_guarded              50 ft of 14 AWG copper to a 4 ohm ported sub tuned to 30 Hz, with the subsonic high-pass.
unsafe_boost_cable_loss_makeup             Asks for a boost that makes up for the cable loss. Refused.
unsafe_1ohm_short_circuit_load             A load that falls to 1 ohm, close to a short circuit. Refused.
```

The last two show what is refused. `--json` prints JSON, and `--emit-yaml` prints only the CamillaDSP configuration.

<!-- exit 0 -->
```sh
python3 -m garage_audio.speaker_cable_damping_engine --preset short_12awg_copper_8ohm_optimal
```

```text
short_12awg_copper_8ohm_optimal: pass
  Cable      5 m one way, 12 AWG copper, 20 C: 0.052 ohm
  Speaker    8 ohm, lowest 6.4, peak 40 at 55 Hz, sealed
  Damping    factor 86.9 with 0.092 ohm in total
  Loss       -0.10 dB, 1.1 % of the power, 1.1 W of 100 W
  Ripple     0.10 dB
  Trim       none needed
  Copper     16 AWG is the thinnest that meets the targets: ripple 0.19 dB, factor 46.6
  Protection high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  [CABLE_GAUGE_OPTIMAL]
  [NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED]
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

## What the cable does

The current flows there and back, so a run of cable counts twice:

```text
R_cable = 2 * length * ohm per meter        R_total = amplifier output impedance + R_cable
damping factor = Z_nom / R_total            loss = 20 * log10(Z_nom / (Z_nom + R_total)) dB
```

| AWG | 10 | 12 | 14 | 16 | 18 | 20 | 22 |
|---|---|---|---|---|---|---|---|
| Copper, ohm per meter of one conductor at 20 C | 0.003277 | 0.005211 | 0.008286 | 0.01317 | 0.02095 | 0.03331 | 0.05296 |

Copper gains 0.393 % of resistance per degree, so a hot attic counts a little: set `--ambient-temp-c`.

The power figure is `R_total / (Z_nom + R_total)`: the share of the delivered amplifier power that is dissipated in the
source and cable resistance instead of the speaker. The amplifier part of it is a simplification, as feedback lowers the
output impedance of most amplifiers without a real resistor. The JSON output therefore has the share of the cable alone
too, as `cable_only_wasted_pct` and `cable_only_watts`.

A damping factor of 20 is a common rule of thumb. More than that changes little, as the resistance of the voice coil
itself then dominates the damping of the woofer.

### How resistance becomes ripple

A speaker is not a fixed resistance. An "8 ohm" speaker can fall to 6 ohm in the midrange and rise to 40 ohm at the
resonance of its woofer. Together with the resistance of the cable it forms a voltage divider:

```text
H(Z) = 20 * log10(Z / (Z + R_total)) dB        ripple = H(Z_peak) - H(Z_min)
```

Where the impedance is high, almost nothing is lost. Where it is low, more is. The response then follows the impedance
curve of the speaker, and the bass around the resonance stands out by the ripple. That is the loose, one-note bass of a
long thin cable. With no resistance there is no ripple, whatever the speaker.

## Why CCA costs bass control and power

CCA, copper-clad aluminum, is aluminum wire with a thin copper skin. It is cheap, looks like copper and has 1.61 times the
resistance here. That is about two gauge sizes: 14 AWG CCA is close to 16 AWG copper. For 10 m to the 4 ohm speaker from
above:

<!-- table cca -->
| Cable | Damping factor | Ripple | Power lost |
|---|---|---|---|
| 12 AWG copper | 27.7 | 0.33 dB | 3.5 % |
| 12 AWG CCA | 19.2 | 0.47 dB | 4.9 % |
| 14 AWG copper | 19.4 | 0.47 dB | 4.9 % |
| 14 AWG CCA | 13.0 | 0.69 dB | 7.1 % |
| 16 AWG copper | 13.2 | 0.68 dB | 7.1 % |
| 16 AWG CCA | 8.6 | 1.02 dB | 10.4 % |
| 18 AWG copper | 8.7 | 1.01 dB | 10.3 % |
| 18 AWG CCA | 5.6 | 1.51 dB | 15.2 % |

Look for "OFC" or "pure copper" on the cable. If a scraped strand is silver inside, it is CCA, or tinned copper. The flag
`CCA_CONDUCTOR_PENALTY_WARN` is on every CCA result, even where a short run is good enough.

<!-- exit 0 -->
```sh
python3 -m garage_audio.speaker_cable_damping_engine --preset long_patio_18awg_cca_4ohm_ripple_and_loss
```

```text
long_patio_18awg_cca_4ohm_ripple_and_loss: warn
  Cable      25 m one way, 18 AWG cca, 35 C: 1.786 ohm
  Speaker    4 ohm, lowest 3.2, peak 25 at 70 Hz, sealed
  Damping    factor 2.2 with 1.826 ohm in total
  Loss       -3.27 dB, 31.3 % of the power, 31.3 W of 100 W
  Ripple     3.31 dB
  Trim       Peaking -3.31 dB at 70 Hz, Q 0.7071
  Copper     10 AWG is recommended, but misses the targets: ripple 0.49 dB, factor 18.7
  Protection high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  [AUDIBLE_IMPEDANCE_RIPPLE_DAMPED]
  [LOW_DAMPING_FACTOR_WARN]
  [HIGH_CABLE_POWER_LOSS_WARN]
  [CCA_CONDUCTOR_PENALTY_WARN]
  [NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED]
  Note: The cut evens out the resonance, but it brings back neither damping nor level. A thicker or shorter cable does.
  Note: CCA has 1.61 times the resistance of copper of the same gauge.
  Note: Even 10 AWG copper misses the targets at this length: a shorter run is needed.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

## A cut, never a boost

From a ripple of 0.5 dB on, the configuration gets one Peaking filter at the resonance with a gain of minus the ripple. It
takes the bass that stands out back down to the level of the rest.

The other way would be to boost the parts that the cable weakens. That is always refused. The lost power is already heating
the cable, and a boost sends more current through the same resistance. A boost of 3 dB asks for twice the amplifier power,
eats the headroom, and heats the voice coil. The remedy for loss is a thicker or a shorter cable.

The cut has its limits:

- It corrects the level and not the damping. The damping factor stays as it is.
- It makes the speaker quieter at the resonance, and nothing louder.
- Its Q is fixed at 0.7071, a broad and gentle cut. The engine does not know how wide the impedance peak of your speaker
  is, so the result is an approximation. Measure before and after.

Between 0.25 and 0.5 dB there is no cut. That is not optimal, but too little to correct:

<!-- exit 0 -->
```sh
python3 -m garage_audio.speaker_cable_damping_engine --preset ceiling_rafter_16awg_copper_4ohm_moderate
```

```text
ceiling_rafter_16awg_copper_4ohm_moderate: pass
  Cable      6 m one way, 16 AWG copper, 20 C: 0.158 ohm
  Speaker    4 ohm, lowest 3.2, peak 24 at 62 Hz, sealed
  Damping    factor 20.2 with 0.198 ohm in total
  Loss       -0.42 dB, 4.7 % of the power, 4.7 W of 100 W
  Ripple     0.45 dB
  Trim       none needed
  Copper     12 AWG is the thinnest that meets the targets: ripple 0.24 dB, factor 39.0
  Protection high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  [NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED]
  Note: A ripple between 0.25 and 0.5 dB is not optimal, but too small for a cut.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

## Ported subwoofers

Below its tuning a ported box no longer holds the cone. The subsonic high-pass is therefore mandatory, at the higher of
18 Hz and 0.75 Fb or above. Without `--sub-hpf-hz` the engine uses this floor. A ported box has two impedance peaks; give
the frequency of the higher one.

<!-- exit 0 -->
```sh
python3 -m garage_audio.speaker_cable_damping_engine --preset ported_sub_14awg_50ft_guarded
```

```text
ported_sub_14awg_50ft_guarded: warn
  Cable      15.24 m one way, 14 AWG copper, 20 C: 0.253 ohm
  Speaker    4 ohm, lowest 3.2, peak 30 at 48 Hz, ported, Fb 30 Hz
  Damping    factor 13.7 with 0.293 ohm in total
  Loss       -0.61 dB, 6.8 % of the power, 20.4 W of 300 W
  Ripple     0.68 dB
  Trim       Peaking -0.68 dB at 48 Hz, Q 0.7071
  Copper     10 AWG is recommended, but misses the targets: ripple 0.33 dB, factor 28.6
  Protection high-pass 24 Hz (floor 22.5 Hz), limiter -1 dBFS
  [AUDIBLE_IMPEDANCE_RIPPLE_DAMPED]
  [LOW_DAMPING_FACTOR_WARN]
  [NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED]
  Note: The cut evens out the resonance, but it brings back neither damping nor level. A thicker or shorter cable does.
  Note: Even 10 AWG copper misses the targets at this length: a shorter run is needed.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A corner below the floor is refused, never moved:

<!-- exit 2 -->
```sh
python3 -m garage_audio.speaker_cable_damping_engine --preset ported_sub_14awg_50ft_guarded --sub-hpf-hz 20
```

```text
error: sub_hpf_hz: 20 Hz is refused, as it is below the floor of 22.5 Hz (the higher of 18 Hz and 0.75 of the tuning of 30 Hz)
```

## Your own cable

Take the impedances from the data sheet or a measured impedance curve. Without one, 0.8 times the nominal impedance is a
usual lowest value. One foot is 0.3048 m:

<!-- exit 0 -->
```sh
python3 -m garage_audio.speaker_cable_damping_engine --run-length-m 12 --awg 14 --speaker-z-nom-ohm 8 \
  --speaker-z-min-ohm 6 --speaker-z-peak-ohm 45 --resonance-freq-hz 48 --amp-power-w 60 --limiter-db -2
```

```text
custom: pass
  Cable      12 m one way, 14 AWG copper, 20 C: 0.199 ohm
  Speaker    8 ohm, lowest 6, peak 45 at 48 Hz, sealed
  Damping    factor 33.5 with 0.239 ohm in total
  Loss       -0.26 dB, 2.9 % of the power, 1.7 W of 60 W
  Ripple     0.29 dB
  Trim       none needed
  Copper     12 AWG is the thinnest that meets the targets: ripple 0.20 dB, factor 48.5
  Protection high-pass 18 Hz (floor 18 Hz), limiter -2 dBFS
  [NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED]
  Note: A ripple between 0.25 and 0.5 dB is not optimal, but too small for a cut.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

An option given together with `--preset` replaces that value of the preset.

## Emit the configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.speaker_cable_damping_engine --preset long_patio_18awg_cca_4ohm_ripple_and_loss --emit-yaml
```

```text
# Cut-only speaker cable trim: long_patio_18awg_cca_4ohm_ripple_and_loss
# Output: 0 the speaker on this cable, from both inputs
# Replace both device names, and set the format and channel counts of your interface.
# There is no crossover here: add the one of your system.
# Never boost to make up for cable loss, and never remove the limiter or the subsonic high-pass.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 1, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  subsonic_highpass: {"type": "Biquad", "parameters": {"type": "Highpass", "freq": 18.0, "q": 0.7071}}
  cable_ripple_cut: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 70.0, "q": 0.7071, "gain": -3.309}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
mixers:
  to_speaker: {"channels": {"in": 2, "out": 1}, "mapping": [{"dest": 0, "sources": [{"channel": 0, "gain": -6.0206}, {"channel": 1, "gain": -6.0206}]}]}
pipeline:
  - {"type": "Mixer", "name": "to_speaker"}
  - {"type": "Filter", "channels": [0], "names": ["subsonic_highpass", "cable_ripple_cut", "limiter"]}
```

The configuration is for the one speaker on this cable. Both inputs are mixed at -6.02 dB each, so that the sum cannot
exceed 0 dB. A ported box gets a high-pass of 24 dB per octave instead of 12. The limiter is last. The engine reads the text
back and checks it with the [DSP linter](../garage_audio/dsp_linter.py); it prints nothing that has a violation or a
warning.

Set the device names to yours, add the crossover of your system, which is not in it, and run `camilladsp --check` on the
file. Start at a low volume.

## Safety bounds

These are refused with exit status 2 and a message on stderr:

| Setting | Allowed |
|---|---|
| `boost_cable_loss_makeup` | never |
| `run_length_m` | above 0, at most 200 m |
| `awg` | 10, 12, 14, 16, 18, 20 or 22 |
| `conductor_material` | `copper` (default) or `cca` |
| `ambient_temp_c` | -20 to 60 C; default 20 |
| `speaker_z_nom_ohm` | above 0, at most 100 ohm |
| `speaker_z_min_ohm` | from 1.5 ohm to `speaker_z_nom_ohm` |
| `speaker_z_peak_ohm` | from `speaker_z_nom_ohm` to 1000 ohm |
| `resonance_freq_hz` | above 0, at most 500 Hz |
| `amp_output_z_ohm` | 0 to 2.0 ohm; default 0.04, a damping factor of 200 at 8 ohm |
| `amp_power_w` | above 0, at most 20000 W; default 100 |
| `fb_hz` | above 5, at most 120 Hz; mandatory for a ported box |
| `sub_hpf_hz` | sealed from 18 Hz, ported from the higher of 18 Hz and 0.75 Fb; at most 120 Hz |
| `limiter_db` | -12.0 to -0.1 dBFS; default -1.0 |

Values that are not finite numbers, unknown fields and an unknown preset are refused too.

<!-- exit 2 -->
```sh
python3 -m garage_audio.speaker_cable_damping_engine --preset unsafe_boost_cable_loss_makeup
```

```text
error: boost_cable_loss_makeup: refused; a boost that makes up for cable loss uses up amplifier headroom and heats the voice coil and the cable. Use a thicker or shorter cable. This engine only cuts.
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.speaker_cable_damping_engine --preset unsafe_1ohm_short_circuit_load
```

```text
error: speaker_z_min_ohm: 1 ohm is refused, as a load below 1.5 ohm is close to a short circuit for the amplifier
```

## Flags

| Flag | Meaning |
|---|---|
| `CABLE_GAUGE_OPTIMAL` | Ripple at most 0.25 dB and damping factor at least 20 |
| `AUDIBLE_IMPEDANCE_RIPPLE_DAMPED` | Ripple of 0.5 dB or more, and the cut is in the configuration |
| `LOW_DAMPING_FACTOR_WARN` | Damping factor below 20 |
| `HIGH_CABLE_POWER_LOSS_WARN` | 10 % or more of the power is lost |
| `CCA_CONDUCTOR_PENALTY_WARN` | The cable is CCA |
| `NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED` | On every accepted result: no gain in the configuration is above 0 dB |

A flag that ends in `_WARN` makes the verdict `warn`; the exit status stays 0. A value within 1e-9 of a threshold counts as
on it. The safety bounds have no such tolerance.

The [speaker wire guide](speaker-wire-damping-engine.md) describes a separate engine, which also counts connectors and
compares gauges. It has its own wire constants and targets, so its numbers and recommendations differ slightly.

## Test

```sh
python3 scripts/run-synthetic-tests speaker_cable_damping_engine.py
```
