# Digital volume and dither engine

Can you turn the music down in CamillaDSP, or should you turn the knob of the amplifier? Does your DAC need dither? This engine answers both from a few data
sheet values: how much dynamic range is left at a digital volume, whether the hiss of the DAC can be heard in the room, and which dither fits. The code is in
`garage_audio/digital_volume_dither_engine.py` (standard library only).

It opens no audio device, does not use the network, plays nothing, writes no file and applies nothing. **It is a calculation from the values you type in, not a
measurement.**

## The short answer

| Your situation | What to do |
|---|---|
| 24-bit DAC, digital volume down to about -30 dB | Leave it. It is transparent |
| You listen at -35 dB or lower most of the time | Turn the amplifier down, then the digital volume up |
| You hear hiss with the music paused | Turn the amplifier down. The digital volume does not change this hiss |
| 16-bit DAC or 16-bit playback format behind a DSP | Add TPDF dither, or use a 24-bit format |
| 24-bit or 32-bit playback | No dither. The analog noise of the DAC already does it |

## Why digital volume is transparent down to about -30 dB

CamillaDSP calculates in floating point, so turning down loses nothing inside of it. What counts is the noise that comes after it, and with 24 bits that is
not the rounding. An ideal 24-bit converter has an SNR of 146 dB, a good USB interface some 106 dB. The rounding is 40 dB below the analog noise and adds
practically nothing.

The analog noise stays where it is while the music gets quieter, so every dB of digital volume costs one dB of range. With 106 dB, these are left:

| Digital volume | Effective range | Effective bits |
|---|---|---|
| 0 dB | 106 dB | 17.3 |
| -10 dB | 96 dB | 15.7 |
| -20 dB | 86 dB | 14.0 |
| -30 dB | 76 dB | 12.3 |
| -40 dB | 66 dB | 10.7 |
| -60 dB | 46 dB | 7.3 |

The engine calls 75 dB or more transparent, if the hiss is also at least 6 dB below the noise of the room. A DAC with 106 dB gets there at almost -31 dB, one
with 118 dB at almost -43 dB. The 75 dB are a rule of thumb: a garage with 38 dBA and music at 100 dB SPL has a range of about 60 dB.

## When to turn the amplifier down instead

The amplifier amplifies the hiss of the DAC along with the music. Its knob lowers both, and the range stays. The digital volume lowers only the music.

The engine recommends a cut at the knob if the total attenuation is -30 dB or lower, or if the hiss is audible. It is the larger one of

- the part of the total attenuation beyond -20 dB, and
- if the hiss is audible, what brings it to 6 dB below the noise of the room,

rounded to a whole dB towards more cut. It is never more than your digital volume, because only that much can be given back at the same loudness. Cuts of the
DSP, like an EQ, have to stay.

**Turn the amplifier down first, and only then the digital volume up.** In the other order the speakers get the full difference, which can be 30 dB.

## When dither matters

Without dither, the rounding error follows the music and distorts quiet passages. Dither is a little noise that makes the error a steady hiss instead.
`none` therefore has the best number below and still is the wrong choice for 16 bits.

- **16-bit playback behind a DSP:** use `triangular_tpdf`. Every EQ, crossover or volume gives results with more than 16 bits, which have to be rounded.
- **Shaped dither** moves the noise to frequencies where the ear is less sensitive. It works only at the sample rate it is made for. At another one the engine
  counts it as plain TPDF and raises a flag. The bonus is **perceptual**: the total noise power even rises.
- **24-bit playback:** none, as long as the DAC has an SNR below 130 dB. All real ones do.

In CamillaDSP, TPDF is the `Dither` filter with type `Flat` and an amplitude of 2. `Lipshitz441` exists too. There is no F-weighted type for 48 kHz;
`Gesemann48` and `Shibata48` serve the same purpose. The filter belongs at the very end of the pipeline, after the limiter. The engine names it only in a comment
of its YAML, which ends with the limiter. The [sample rate advisor](sample-rate-advisor.md) has more on formats.

## Quickstart

Run every command from the root of the checkout. The blocks show the real, complete output; `tests/digital_volume_dither_engine.py` compares them.

```console
$ python3 -m garage_audio.digital_volume_dither_engine --list-presets
Presets:
  umc1820_24bit_daytime_transparent        24-bit USB interface at -12 dB in a garage by day
  late_night_minus48db_turn_down_amp_knob  the same interface at -48 dB late at night, with the amplifier still wide open
  budget_16bit_usb_dongle_needs_tpdf       16-bit USB dongle without dither behind a DSP
  pro_24bit_high_gain_pa_hiss_floor        professional 24-bit DAC on a loud PA with full gain, in a quiet room at night
  unsafe_positive_digital_volume           REFUSED: a digital boost of 6 dB
  unsafe_12bit_unsupported                 REFUSED: a DAC with 12 bits
```

### A 24-bit interface by day: PASS

```console
$ python3 -m garage_audio.digital_volume_dither_engine --preset umc1820_24bit_daytime_transparent
Digital volume: PASS (umc1820_24bit_daytime_transparent)
  Source             16 bit, 48000 Hz
  DAC                24 bit, 106 dB analog SNR
  Quantization SNR   146.26 dB, with dither none 146.26 dB
  DAC dynamic range  106.00 dB
  Attenuation        -16.0 dB (volume -12, DSP cuts -4)
  Effective range    90.00 dB, 14.66 bits
  DAC hiss in room   -4.0 dBA, room noise 38 dBA
  Amplifier knob     0 dB recommended
  Dither             none recommended
Flags: DIGITAL_VOLUME_TRANSPARENT, ANALOG_SELF_DITHERED_24BIT
Recommendations:
  - No dither is needed: the analog noise of the DAC at -106 dB covers the last bit of 24.
  - The digital volume is transparent at this setting.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Turn the amplifier down before you turn any digital volume up.
```

### -48 dB late at night: WARN

```console
$ python3 -m garage_audio.digital_volume_dither_engine --preset late_night_minus48db_turn_down_amp_knob
Digital volume: WARN (late_night_minus48db_turn_down_amp_knob)
  Source             16 bit, 48000 Hz
  DAC                24 bit, 106 dB analog SNR
  Quantization SNR   146.26 dB, with dither none 146.26 dB
  DAC dynamic range  106.00 dB
  Attenuation        -52.0 dB (volume -48, DSP cuts -4)
  Effective range    54.00 dB, 8.68 bits
  DAC hiss in room   -4.0 dBA, room noise 28 dBA
  Amplifier knob     -32 dB recommended
  Dither             none recommended
Flags: EXCESSIVE_DIGITAL_ATTENUATION_WARN, ANALOG_SELF_DITHERED_24BIT
Recommendations:
  - The signal is turned down by 52 dB in the digital domain, which leaves 54.0 dB of dynamic range. Lower the gain of the amplifier instead.
  - Turn the knob of the amplifier down by 32 dB first, and only then the digital volume up from -48 to -16 dB. The loudness stays the same, and the hiss falls to -36.0 dBA.
  - No dither is needed: the analog noise of the DAC at -106 dB covers the last bit of 24.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Turn the amplifier down before you turn any digital volume up.
```

### A 16-bit dongle: WARN

```console
$ python3 -m garage_audio.digital_volume_dither_engine --preset budget_16bit_usb_dongle_needs_tpdf
Digital volume: WARN (budget_16bit_usb_dongle_needs_tpdf)
  Source             16 bit, 48000 Hz
  DAC                16 bit, 94 dB analog SNR
  Quantization SNR   98.09 dB, with dither none 98.09 dB
  DAC dynamic range  92.57 dB
  Attenuation        -21.0 dB (volume -18, DSP cuts -3)
  Effective range    71.57 dB, 11.60 bits
  DAC hiss in room   5.4 dBA, room noise 38 dBA
  Amplifier knob     0 dB recommended
  Dither             triangular_tpdf recommended
Flags: DITHER_RECOMMENDED_16BIT_DAC
Recommendations:
  - A 16-bit DAC without dither turns quiet passages into distortion. Add triangular_tpdf, or play in a 24-bit format if the DAC has one.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Turn the amplifier down before you turn any digital volume up.
```

### A loud PA in a quiet room: WARN

There is enough range here, but the PA makes the hiss of a good DAC audible.

```console
$ python3 -m garage_audio.digital_volume_dither_engine --preset pro_24bit_high_gain_pa_hiss_floor
Digital volume: WARN (pro_24bit_high_gain_pa_hiss_floor)
  Source             24 bit, 96000 Hz
  DAC                24 bit, 112 dB analog SNR
  Quantization SNR   146.26 dB, with dither none 146.26 dB
  DAC dynamic range  112.00 dB
  Attenuation        -18.0 dB (volume -15, DSP cuts -3)
  Effective range    94.00 dB, 15.32 bits
  DAC hiss in room   22.0 dBA, room noise 24 dBA
  Amplifier knob     -5 dB recommended
  Dither             none recommended
Flags: AUDIBLE_DAC_NOISE_FLOOR_RISK, ANALOG_SELF_DITHERED_24BIT
Recommendations:
  - The hiss of the DAC reaches 22.0 dBA in a room with 24 dBA. The digital volume cannot lower it, only the knob of the amplifier or a quieter DAC can.
  - Turn the knob of the amplifier down by 5 dB first, and only then the digital volume up from -15 to -10 dB. The loudness stays the same, and the hiss falls to 17.0 dBA.
  - No dither is needed: the analog noise of the DAC at -112 dB covers the last bit of 24.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Turn the amplifier down before you turn any digital volume up.
```

### Refused presets

Both have an exit status of 2.

```console
$ python3 -m garage_audio.digital_volume_dither_engine --preset unsafe_positive_digital_volume
error: digital_attenuation_db: must be 0 dB or below, because this engine only cuts
```

```console
$ python3 -m garage_audio.digital_volume_dither_engine --preset unsafe_12bit_unsupported
error: dac_bit_depth: must be 16, 24 or 32 bits, not 12
```

### Your own values

Every option replaces one value of the preset. Without `--preset`, that is `umc1820_24bit_daytime_transparent`.

```console
$ python3 -m garage_audio.digital_volume_dither_engine --dac-bit-depth 16 --dither-type lipshitz_441 --sample-rate-hz 48000 --digital-attenuation-db -10
Digital volume: WARN (umc1820_24bit_daytime_transparent, changed)
  Source             16 bit, 48000 Hz
  DAC                16 bit, 106 dB analog SNR
  Quantization SNR   98.09 dB, with dither lipshitz_441 93.32 dB
  DAC dynamic range  93.09 dB
  Attenuation        -14.0 dB (volume -10, DSP cuts -4)
  Effective range    79.09 dB, 12.84 bits
  DAC hiss in room   8.9 dBA, room noise 38 dBA
  Amplifier knob     0 dB recommended
  Dither             triangular_tpdf recommended
Flags: DIGITAL_VOLUME_TRANSPARENT, SAMPLE_RATE_SHAPED_DITHER_MISMATCH
Recommendations:
  - lipshitz_441 is made for 44100 Hz and not for 48000 Hz. Use triangular_tpdf, or a noise shaping for this sample rate.
  - The digital volume is transparent at this setting.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Turn the amplifier down before you turn any digital volume up.
```

### JSON

```console
$ python3 -m garage_audio.digital_volume_dither_engine --preset late_night_minus48db_turn_down_amp_knob --json
{
  "schema_version": 1,
  "kind": "digital_volume_dither_analysis",
  "applied": false,
  "live_sound_changed": false,
  "ok": true,
  "verdict": "WARN",
  "inputs": {
    "source_bit_depth": 16,
    "dac_bit_depth": 24,
    "dac_real_snr_db": 106.0,
    "sample_rate_hz": 48000,
    "digital_attenuation_db": -48.0,
    "dsp_cut_headroom_db": -4.0,
    "dither_type": "none",
    "amp_max_spl_db": 102.0,
    "room_noise_floor_dba": 28.0,
    "limiter_db": -1.0,
    "allow_positive_digital_gain": false
  },
  "results": {
    "source_quantization_snr_db": 98.0905,
    "quantization_snr_db": 146.2553,
    "dither_penalty_db": 0.0,
    "quantization_with_dither_snr_db": 146.2553,
    "combined_dac_dr_db": 105.999591,
    "total_attenuation_db": -52.0,
    "effective_dr_db": 53.999591,
    "effective_bits": 8.676659,
    "acoustic_dac_floor_dba": -3.999591,
    "recommended_amp_knob_cut_db": -32.0,
    "digital_attenuation_after_knob_cut_db": -16.0,
    "acoustic_floor_after_knob_cut_dba": -35.999591,
    "recommended_dither_type": "none"
  },
  "flags": [
    "EXCESSIVE_DIGITAL_ATTENUATION_WARN",
    "ANALOG_SELF_DITHERED_24BIT"
  ],
  "recommendations": [
    "The signal is turned down by 52 dB in the digital domain, which leaves 54.0 dB of dynamic range. Lower the gain of the amplifier instead.",
    "Turn the knob of the amplifier down by 32 dB first, and only then the digital volume up from -48 to -16 dB. The loudness stays the same, and the hiss falls to -36.0 dBA.",
    "No dither is needed: the analog noise of the DAC at -106 dB covers the last bit of 24."
  ],
  "safety_note": "Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Turn the amplifier down before you turn any digital volume up."
}
```

### CamillaDSP configuration

```console
$ python3 -m garage_audio.digital_volume_dither_engine --preset budget_16bit_usb_dongle_needs_tpdf --emit-yaml
# Digital volume: cut-only gain and limiter. Calculated, not measured, and not applied.
# The devices are neutral pipes: put your own capture and playback devices in their place.
# Keep the limiter as the last filter, and start with the volume down.
# Dither: triangular_tpdf is recommended for this 16-bit DAC (CamillaDSP filter Dither, type Flat, amplitude 2, bits 16).
# It is not part of this configuration, which ends with the limiter.
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Stdin
    channels: 2
    format: S32_LE
  playback:
    type: Stdout
    channels: 2
    format: S32_LE
filters:
  digital_volume:
    type: Gain
    parameters:
      gain: -21.0
      scale: dB
      inverted: false
      mute: false
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [digital_volume, output_limiter]
```

The gain is the total attenuation, so do not add it to cuts that your configuration already has. The configuration must pass the
[DSP linter](dsp-linter.md) without a violation or a warning, or it is not printed.

## Inputs

| Option | Allowed | Meaning |
|---|---|---|
| `--source-bit-depth` | 16, 24, 32 | Bits of the music. Only reported; it changes no other result |
| `--dac-bit-depth` | 16, 24, 32 | Bits of the playback format of the DAC |
| `--dac-real-snr-db` | 40 to 150 | Analog SNR from the data sheet: some 94 for a cheap dongle, 106 for a UMC1820, 118 for a professional DAC |
| `--sample-rate-hz` | above 0 | Rate of the playback |
| `--digital-attenuation-db` | 0 or below | Digital volume |
| `--dsp-cut-headroom-db` | 0 or below | Sum of the trim and the EQ cuts |
| `--dither-type` | see below | Dither in use |
| `--amp-max-spl-db` | 50 to 135 | Level in the room at 0 dBFS with the present knob setting |
| `--room-noise-floor-dba` | 0 to 100 | Noise of the room. See the [noise floor advisor](noise-floor-advisor.md) |
| `--limiter-db` | -12.0 to -0.1 | Ceiling of the limiter in dBFS, default -1.0 |

## Formulas

```text
quantization_snr             = 6.0206 * dac_bit_depth + 1.7609
quantization_with_dither_snr = quantization_snr + dither_penalty
combined_dac_dr              = -10 log10(10^(-quantization_with_dither_snr / 10) + 10^(-dac_real_snr / 10))
total_attenuation            = digital_attenuation + dsp_cut_headroom
effective_dr                 = combined_dac_dr + total_attenuation
effective_bits               = (effective_dr - 1.7609) / 6.0206
acoustic_dac_floor           = amp_max_spl - combined_dac_dr
```

| Dither | Penalty | Why |
|---|---|---|
| `none` | 0.00 dB | No noise added, but distortion |
| `rectangular` | -3.01 dB | Twice the noise power |
| `triangular_tpdf` | -4.77 dB | Three times the noise power |
| `lipshitz_441` | +5.23 dB at 44100 Hz, else -4.77 dB | TPDF and a perceptual bonus of 10 dB (published: some 8 to 12) |
| `f_weighted_48` | +7.23 dB at 48000 Hz, else -4.77 dB | TPDF and a perceptual bonus of 12 dB (published: some 10 to 15) |

## Flags

| Flag | Raised when | Verdict |
|---|---|---|
| `DIGITAL_VOLUME_TRANSPARENT` | Effective range of 75 dB or more, and hiss at least 6 dB below the room noise | |
| `EXCESSIVE_DIGITAL_ATTENUATION_WARN` | Total attenuation of -35 dB or lower | WARN |
| `AUDIBLE_DAC_NOISE_FLOOR_RISK` | Hiss above the room noise minus 6 dB | WARN |
| `DITHER_RECOMMENDED_16BIT_DAC` | 16-bit DAC with dither `none` | WARN |
| `ANALOG_SELF_DITHERED_24BIT` | 24 or 32 bits and a DAC with less than 130 dB SNR | |
| `SAMPLE_RATE_SHAPED_DITHER_MISMATCH` | Shaped dither at a sample rate it is not made for | WARN |

An effective range below 75 dB is a WARN too, even without a flag. Transparent speaks only of the volume: a 16-bit DAC can be transparent and still need dither.

## Hard safety bounds

These are refused with an error and an exit status of 2, and nothing can switch that off:

- a digital volume or a sum of DSP cuts above 0 dB, and `--allow-positive-digital-gain` itself
- bit depths other than 16, 24 and 32, and an unknown dither
- a DAC SNR outside of 40 to 150 dB, a maximum level outside of 50 to 135 dB SPL, or a room noise outside of 0 to 100 dBA
- a limiter outside of -12.0 to -0.1 dBFS
- a sample rate of 0 or below, and everything that is no finite number

The limits themselves are allowed. For YAML, the total attenuation must also be at least -150 dB, the lowest gain that CamillaDSP takes, and the sample rate a
whole number that the linter accepts. PASS and WARN both have an exit status of 0.

## From Python

```python
from garage_audio.digital_volume_dither_engine import analyze_digital_volume, emit_camilladsp_yaml

report = analyze_digital_volume(dac_bit_depth=24, dac_real_snr_db=106, digital_attenuation_db=-20)
print(report['verdict'], report['results']['effective_dr_db'], report['flags'])
```

Refused values raise `DigitalVolumeError`, with a `code` and a `message`.

## Limits of the model

- **Data sheet SNR is A-weighted in most cases, and optimistic.** Quantization noise is not weighted. The sum of both is good to a few dB.
- **Only the noise of the DAC counts.** The amplifier has its own hiss, which its knob may not lower, and ground loops hum. See [gain staging](gain-staging.md).
- **Hiss 6 dB below the room noise is a rule of thumb.** Hiss is brighter than most room noise and can be heard near a tweeter.
- **0 dBFS at the maximum level is loud.** Protect your ears and the speakers: see the [amplifier headroom engine](amp-headroom-engine.md) and the
  [hearing safety advisor](hearing-safety-advisor.md).
