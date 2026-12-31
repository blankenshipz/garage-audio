# Turntable, RIAA and rumble guide

A turntable is the hardest source in a garage system. Its signal is tiny, a dust click is far louder than the music, and
the stylus also picks up warps, footsteps and the subwoofer itself. This engine calculates the level at the audio
interface, the cut-only RIAA curve and the rumble filter that a subwoofer needs, and writes a CamillaDSP configuration.

The code is `garage_audio/riaa_phono_rumble_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens no
audio device and no network connection and changes no setting. It calculates from the values you type in and measures
nothing. For cartridge loading and tonearm resonance, use `garage_audio/phono_cartridge_advisor.py`.

## Quick start

Run these from the top folder of the repository:

```console
$ python3 -m garage_audio.riaa_phono_rumble_engine --list-presets
mm_hardware_preamp_ported_sub_optimal
hot_mm_clipping_consumer_adc
low_output_mc_flat_preamp_digital_riaa
concrete_slab_warped_vinyl_sealed_sub
unsafe_positive_riaa_boost
unsafe_ported_rumble_hpf_below_floor
```

```console
$ python3 -m garage_audio.riaa_phono_rumble_engine
Phono chain: mm_hardware_preamp_ported_sub_optimal
  Cartridge         mm, 4 mV at 5 cm/s, 40 dB gain
  Preamp output     0.4000 Vrms into 4.9 Vrms full scale
  Nominal level     -21.76 dBFS
  Click peak        -1.76 dBFS (margin to 0 dBFS +1.76 dB)
  Recommended gain  40.00 dB
  RIAA              20 Hz +19.27 dB, 20 kHz -19.62 dB, relative to 1 kHz
  Digital RIAA      off (in the preamp)
  Rumble high-pass  24 Hz LR4, floor 24 Hz (ported, Fb 32 Hz)
  DSP linter        0 violations, 0 warnings
  Flags             PORTED_SUB_RUMBLE_GUARD_ACTIVE, MONO_BASS_WARP_CANCEL_RECOMMENDED, PHONO_CHAIN_OPTIMAL
  Note: Sum the bass to mono below 100 Hz: it cancels the vertical motion of warps.
```

Every field has an option that replaces the value of the preset, for example `--port-tuning-fb-hz 40`. `--json` prints
JSON, `--emit-yaml` prints the CamillaDSP configuration, and both together put it into the JSON as `camilladsp_yaml`. The
exit status is 0, or 2 for values that are invalid or refused as unsafe. A flag such as `ADC_CLICK_CLIP_RISK` is a
finding and leaves the status at 0, so scripts have to read `flags`.

```console
$ python3 -m garage_audio.riaa_phono_rumble_engine --json
[...]
  "flags": [
    "PORTED_SUB_RUMBLE_GUARD_ACTIVE",
    "MONO_BASS_WARP_CANCEL_RECOMMENDED",
    "PHONO_CHAIN_OPTIMAL"
  ],
  "levels": {
    "preamp_output_vrms": 0.4,
    "nominal_adc_dbfs": -21.7627,
    "click_peak_adc_dbfs": -1.7627,
    "adc_clip_margin_db": 1.7627,
    "click_threshold_margin_db": 0.7627,
    "recommended_preamp_gain_db": 40.0
  },
[...]
```

## Connecting the turntable

1. Turntable to phono preamp, with a short cable, and the ground wire on the preamp. Then preamp to a line input.
2. Find the output of the cartridge in its data sheet, in mV at 5 cm/s, and the gain of the preamp in dB.
3. Find the full scale of the line input in Vrms. 2.0 Vrms is common for consumer inputs. +16 dBu is 4.9 Vrms.
4. Put the turntable on a wall shelf or a heavy, damped base, away from the subwoofer.

| Cartridge | `cartridge_type` | Typical output | Typical gain |
|---|---|---|---|
| Moving magnet | `mm` | 2 to 10 mV | 40 dB |
| High-output moving coil | `high_output_mc` | 1 to 3.5 mV | 40 to 46 dB |
| Low-output moving coil | `low_output_mc` | 0.05 to 1 mV | 60 dB |

An output outside the typical range only gives a note.

## Click headroom at the ADC

```text
Vrms        = cartridge_output_mv / 1000 * 10^(preamp_gain_db / 20)
nominal     = 20 log10(Vrms / adc_max_vrms)            dBFS
click peak  = nominal + pop_transient_headroom_db      dBFS
clip margin = 0 - click peak                           dB
```

An MM of 5 mV with 40 dB and an MC of 0.5 mV with 60 dB both give 0.5 Vrms: what counts is the sum of output and gain.
Clicks and pops are taken as 20 dB above the nominal level unless you say otherwise. That is an assumption, not a
measurement. Record a dusty side and look at the peaks to check it.

```console
$ python3 -m garage_audio.riaa_phono_rumble_engine --preset hot_mm_clipping_consumer_adc
Phono chain: hot_mm_clipping_consumer_adc
  Cartridge         mm, 8 mV at 5 cm/s, 40 dB gain
  Preamp output     0.8000 Vrms into 2 Vrms full scale
  Nominal level     -7.96 dBFS
  Click peak        +12.04 dBFS (margin to 0 dBFS -12.04 dB)
  Recommended gain  24.96 dB
  RIAA              20 Hz +19.27 dB, 20 kHz -19.62 dB, relative to 1 kHz
  Digital RIAA      off (in the preamp)
  Rumble high-pass  20 Hz LR4, floor 18 Hz (sealed)
  DSP linter        0 violations, 0 warnings
  Flags             ADC_CLICK_CLIP_RISK, MONO_BASS_WARP_CANCEL_RECOMMENDED
  Note: Set the preamp gain to about 25.0 dB.
  Note: Sum the bass to mono below 100 Hz: it cancels the vertical motion of warps.
```

A click that clips in the ADC cannot be repaired afterwards: neither a digital volume nor the limiter helps. Lower the
gain of the preamp. The recommended gain puts the click peak at -3 dBFS, within 0 to 80 dB. If the click headroom is
above 33 dB, the peak goes up to at most -1 dBFS to keep the music out of the noise. Above 35 dB no gain satisfies both
limits, and a note says so.

## Rumble, concrete slabs and ported subwoofers

A concrete slab does not bounce like a wooden floor, but it carries the shocks of doors, compressors and dropped tools
into the turntable. Warps add a signal of about 0.5 to 6 Hz, and the resonance of arm and cartridge at about 8 to 12 Hz
lifts what is near it. RIAA playback amplifies the lowest bass by 19 dB relative to 1 kHz, and all of this reaches the
woofer.

In a sealed box the air spring still holds the cone. In a ported one it does not below the tuning Fb: the cone
moves freely, makes hardly any sound and can hit its stop. So the high-pass is mandatory, and its floor is:

- sealed: 18 Hz
- ported: the greater of 18 Hz and 0.75 * Fb

Without `rumble_hpf_hz` the corner is 20 Hz, or the floor if that is higher. The filter is a 4th-order Linkwitz-Riley
high-pass: 6 dB down at the corner and about 24.6 dB down one octave below. A lower corner is refused:

```console
$ python3 -m garage_audio.riaa_phono_rumble_engine --preset unsafe_ported_rumble_hpf_below_floor
error: rumble_hpf_hz: 20 Hz is below the floor of 24 Hz, which is 0.75 times the port tuning of 32 Hz. Below its tuning a ported driver is not held back
```

A warp moves the stylus vertically, and that appears as the difference of the two channels. Summing the bass to mono
below 100 Hz cancels it, with little loss, because the bass on most records is mono. So the engine always recommends it.
**The configuration does not do it for you**: use the mono switch of the preamp or a crossover that sums the subwoofer.

The filter is no cure for acoustic feedback above its corner. If the bass builds up into a howl, move the turntable.

## Digital RIAA, only as a cut

Use `apply_digital_riaa` only behind a flat preamp. Behind a normal phono preamp the curve would be applied twice.

```text
H(f) = (1 + j w T2) / ((1 + j w T1) (1 + j w T3)),  w = 2 pi f
T1 = 3180 us (50.05 Hz)   T2 = 318 us (500.5 Hz)   T3 = 75 us (2122.1 Hz)
```

RIAA tables have 0 dB at 1 kHz, which means a boost of 19.27 dB at 20 Hz. Here the same curve is shifted down, so that
its highest point, 20 Hz, is at 0 dB:

| Frequency | Relative to 1 kHz | Cut-only |
|---|---|---|
| 20 Hz | +19.27 dB | 0.00 dB |
| 1 kHz | 0.00 dB | -19.27 dB |
| 20 kHz | -19.62 dB | -38.89 dB |

The music gets about 20 dB quieter, which the volume control has to make up. `allow_positive_riaa_boost` exists only to
be refused.

The configuration has three cuts for the curve. A first-order high shelf of -20 dB at 158.3 Hz is exactly the pair T1 and
T2. Another one near 6 kHz and a small second-order trim, whose Q is `shelf_q`, follow T3 up to 20 kHz. The cascade
starts at 0 dB at DC, so it lies 0.64 dB below the table. Apart from that it stays within 0.2 dB of the exact curve,
before the rumble filter, and the report has the error as `cascade_max_error_db`.

```console
$ python3 -m garage_audio.riaa_phono_rumble_engine --preset low_output_mc_flat_preamp_digital_riaa --emit-yaml
[...]
filters:
  rumble_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 20.0
      order: 4
  riaa_bass_turnover:
    type: Biquad
    parameters:
      type: HighshelfFO
      freq: 158.268
      gain: -20.0
  riaa_treble_cut:
    type: Biquad
    parameters:
      type: HighshelfFO
      freq: 6016.5124
      gain: -19.1227
  riaa_treble_trim:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 17284.2396
      gain: -0.9558
      q: 0.7071
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Mixer
    name: phono_stereo
  - type: Filter
    channels: [0]
    names: [rumble_highpass, riaa_bass_turnover, riaa_treble_cut, riaa_treble_trim, output_limiter]
  - type: Filter
    channels: [1]
    names: [rumble_highpass, riaa_bass_turnover, riaa_treble_cut, riaa_treble_trim, output_limiter]
[...]
```

A flat preamp also passes the treble as it was cut, up to 19.6 dB louder than at 1 kHz. Clicks are mostly treble, so
allow for more `pop_transient_headroom_db` with such a preamp.

Before use, replace the device names `phono_capture` and `main_playback`, and run `camilladsp --check`. The sample rate is
48 kHz, and the shelves are only right at that rate. There is no crossover in the configuration.

## Flags

| Flag | Meaning |
|---|---|
| `ADC_CLICK_CLIP_RISK` | The click peak is above -1 dBFS |
| `ADC_UNDERDRIVEN_NOISE_FLOOR_WARN` | The nominal level is below -36 dBFS |
| `PORTED_SUB_RUMBLE_GUARD_ACTIVE` | Ported subwoofer; the high-pass is at or above max(18, 0.75 * Fb) |
| `DIGITAL_RIAA_CUT_ONLY_ACTIVE` | The configuration contains the RIAA cuts |
| `MONO_BASS_WARP_CANCEL_RECOMMENDED` | Sum the bass to mono below 100 Hz; always given |
| `PHONO_CHAIN_OPTIMAL` | Neither of the first two. The rumble floor holds for every report |

## Presets

| Preset | Result |
|---|---|
| `mm_hardware_preamp_ported_sub_optimal` | `PHONO_CHAIN_OPTIMAL`, high-pass at 24 Hz |
| `hot_mm_clipping_consumer_adc` | `ADC_CLICK_CLIP_RISK` |
| `low_output_mc_flat_preamp_digital_riaa` | `DIGITAL_RIAA_CUT_ONLY_ACTIVE` |
| `concrete_slab_warped_vinyl_sealed_sub` | `MONO_BASS_WARP_CANCEL_RECOMMENDED`, high-pass at 25 Hz |
| `unsafe_positive_riaa_boost` | Refused, exit status 2 |
| `unsafe_ported_rumble_hpf_below_floor` | Refused, exit status 2 |

## Safety bounds

Anything outside is refused with `RiaaPhonoRumbleError`, a `ValueError`, and with exit status 2 on the command line. So
are NaN, infinities, and true or false in place of a number.

| Field | Allowed | Default |
|---|---|---|
| `cartridge_type` | `mm`, `high_output_mc`, `low_output_mc` | required |
| `cartridge_output_mv` | 0.01 to 100 mV | required |
| `preamp_gain_db` | 0 to 80 dB | required |
| `adc_max_vrms` | 0.01 to 100 Vrms | required |
| `sub_enclosure` | `sealed`, `ported` | required |
| `pop_transient_headroom_db` | 6 to 36 dB | 20 dB |
| `port_tuning_fb_hz` | 5 to 200 Hz | required if ported |
| `rumble_hpf_hz` | 18 to 150 Hz; ported also at least 0.75 * Fb | 20 Hz, or the floor if higher |
| `shelf_q` | 0.1 to 0.7071 | 0.7071 |
| `limiter_db` | -12.0 to -0.1 dBFS | -1.0 dBFS |
| `apply_digital_riaa` | true or false | false |
| `allow_positive_riaa_boost` | false only | false |

Every configuration has the rumble high-pass first and the limiter last on both channels. It is read back from its text
and only given out if the [DSP linter](dsp-linter.md) has no violations and no warnings.

See also the [subwoofer excursion protection guide](subwoofer-excursion-protection-engine.md).
