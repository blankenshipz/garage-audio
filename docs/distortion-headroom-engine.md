# Distortion and clean headroom engine

How loud can a speaker play before it stops being clean, and is the amplifier or the driver the one that gives up? This engine
answers both from one distortion measurement: the levels of the second to fifth harmonic (H2 to H5). It calculates THD, looks at
the balance of odd and even harmonics, and offers a CamillaDSP configuration that **only cuts**. The code is in
`garage_audio/distortion_headroom_engine.py` (standard library only).

It is read-only: it plays nothing, applies nothing, writes no file and opens no audio device. The result is an estimate from the
numbers you type in. Read the [limits of the model](#limits-of-the-model) before you rely on a cut.

## Why a clipped amplifier kills tweeters

A small amplifier driven into clipping is often more dangerous for a tweeter than a larger one that stays clean:

- **New high frequencies.** Clipping flattens the tops of the waveform. Symmetric clipping adds odd harmonics: H3, H5 and up. The
  ones from the midrange land above the crossover, so a passive crossover sends them to the tweeter.
- **More average power.** Pushing the level further cannot raise the peaks, only the quiet parts between them. The high
  frequencies of the music are turned up along with the rest, and the tweeter gets far more average power than in clean music.
- **Heat, not volume.** A tweeter voice coil is tiny and is rated for the small high-frequency share of normal music. It burns
  out without ever sounding very loud.

A clean amplifier with headroom reproduces the peaks and leaves the average low. It is still able to destroy a driver, so power
alone is not a protection: keep the high-pass, the limiter and a sensible level.

## Reading H2 against H3

Measure at a low level first, and look at the distortion plot of your measurement program at one frequency. Read how many dB each
harmonic is below the fundamental and enter that as a positive number.

| What you see | Likely cause | What to do |
|---|---|---|
| H2 highest, H3 well below | Asymmetry in the driver: suspension, magnetic field, an offset coil | Less excursion: lower level, higher high-pass |
| H2 and H3 both rise quickly in the bass | The driver leaves its linear excursion | Lower level; check the subsonic high-pass and the box tuning |
| H3 and H5 high, H2 and H4 low, and a sudden rise with level | An amplifier or an input stage clips | Turn down, then correct the [gain staging](gain-staging.md) |
| All harmonics high at every level | Noise, a rattle, or the microphone overloads | Fix the measurement first |

The balance is a strong hint, not proof. A driver with a symmetric suspension limit also makes H3, and an amplifier that clips on
one side only makes H2. To tell them apart, measure the output of the amplifier, or repeat with a more powerful one.

## Limits per band

| Band | Highest clean THD | In dB | Why |
|---|---|---|---|
| `subwoofer` | 10 % | -20.00 dB | The ear is insensitive to low bass distortion, and excursion is large |
| `woofer` | 3 % | -30.46 dB | Harmonics fall into the voice range |
| `midrange` | 1.5 % | -36.48 dB | The ear is most sensitive here |
| `tweeter` | 1 % | -40.00 dB | Little excursion, so more THD means trouble |

These are practical targets, not a standard. The dB values are rounded; the engine calculates with the exact ones. THD equal to the
limit is clean.

## Formulas

```text
a_k            = 10^(-h_k / 20)                       k = 2, 3, 4, 5;  40 dB below = 1 %
THD ratio      = sqrt(a_2^2 + a_3^2 + a_4^2 + a_5^2)
THD %          = 100 x THD ratio
THD dB         = 20 log10(THD ratio)
odd to even dB = 20 log10(sqrt(a_3^2 + a_5^2) / sqrt(a_2^2 + a_4^2))
cut dB         = -0.5 x (THD dB - limit dB), within -18 to -1;  0 when clean
clean SPL      = fundamental SPL + cut
drive at limit = drive level - 0.5 x (THD dB - limit dB)
```

| Condition | Classification |
|---|---|
| THD at or below the limit | `CLEAN_HEADROOM_VERIFIED` |
| THD above the limit, odd to even 6 dB or more | `AMP_CLIPPING_ODD_HARMONIC_HAZARD` |
| THD above the limit, odd to even below 6 dB | `DRIVER_EXCURSION_NONLINEARITY_WARN` |

Further flags: `CLEAN_CEILING_CUT_APPLIED` with a cut, and `MEASUREMENT_CEILING_VERIFIED` and `CUT_ONLY_NO_BOOST_VERIFIED` on every
result that is not refused.

## Presets

| Preset | Band | THD | Odd to even | Classification | Cut |
|---|---|---|---|---|---|
| `clean_12in_woofer_low_thd` | woofer | 0.57 % | -6.0 dB | `CLEAN_HEADROOM_VERIFIED` | 0.00 dB |
| `ported_15in_sub_excursion_thd_trimmed` | subwoofer | 22.11 % | -3.0 dB | `DRIVER_EXCURSION_NONLINEARITY_WARN` | -3.45 dB |
| `clipping_pa_amp_odd_harmonic_hazard` | woofer | 8.95 % | +18.3 dB | `AMP_CLIPPING_ODD_HARMONIC_HAZARD` | -4.75 dB |
| `horn_tweeter_protected_clean_headroom` | tweeter | 0.54 % | -8.0 dB | `CLEAN_HEADROOM_VERIFIED` | 0.00 dB |

Three more presets show a refusal and end with exit status 2: `unsafe_allow_amp_clipping`,
`unsafe_measurement_above_neg12_dbfs` and `unsafe_tweeter_hpf_below_800hz`.

## Command line

Run every command from the root of the checkout. Without arguments it evaluates all safe presets.

```sh
python3 -m garage_audio.distortion_headroom_engine --list-presets
```

```text
clean_12in_woofer_low_thd               12 inch woofer in a sealed box, well within its limits
ported_15in_sub_excursion_thd_trimmed   Ported 15 inch subwoofer driven past its linear excursion
clipping_pa_amp_odd_harmonic_hazard     PA woofer on an amplifier that clips
horn_tweeter_protected_clean_headroom   Horn tweeter behind a 1200 Hz high-pass
unsafe_allow_amp_clipping               Refused: asks to accept a clipping amplifier
unsafe_measurement_above_neg12_dbfs     Refused: measurement at -6 dBFS
unsafe_tweeter_hpf_below_800hz          Refused: 500 Hz high-pass on a tweeter
```

```sh
python3 -m garage_audio.distortion_headroom_engine --preset clipping_pa_amp_odd_harmonic_hazard
```

```text
clipping_pa_amp_odd_harmonic_hazard: warn, AMP_CLIPPING_ODD_HARMONIC_HAZARD
  Measured   woofer, 108 dB SPL at 200 Hz, drive -3 dBFS
  THD        8.95 % (-20.96 dB), limit 3 % (-30.46 dB)
  Odd/even   +18.33 dB
  Ceiling    103.25 dB SPL, cut -4.75 dB, limit reached near -7.7 dBFS drive (estimate)
  Protection high-pass none, limiter -1 dBFS
  DSP linter pass
  Flags      AMP_CLIPPING_ODD_HARMONIC_HAZARD, CLEAN_CEILING_CUT_APPLIED, MEASUREMENT_CEILING_VERIFIED, CUT_ONLY_NO_BOOST_VERIFIED
  Odd harmonics dominate, as when an amplifier clips. The added high-frequency energy can destroy tweeters: turn down, check the gain staging and measure again.
Calculated from entered values: repeat the measurement at low level after any change. Nothing was played or changed.
```

```sh
python3 -m garage_audio.distortion_headroom_engine --preset ported_15in_sub_excursion_thd_trimmed --emit-yaml
```

```yaml
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Stdin
    channels: 2
    format: F32_LE
  playback:
    type: Stdout
    channels: 2
    format: F32_LE
filters:
  subsonic_highpass:
    type: Biquad
    parameters:
      type: Highpass
      freq: 24.0
      q: 0.7071
  clean_headroom_ceiling:
    type: Gain
    parameters:
      gain: -3.445204
      inverted: false
      mute: false
  limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, clean_headroom_ceiling, limiter]
```

```sh
python3 -m garage_audio.distortion_headroom_engine --preset unsafe_tweeter_hpf_below_800hz
```

```text
refused: tweeter_hpf_hz: must be a finite number from 800 to 20000 Hz
```

For your own measurement, enter the values directly. With `--preset`, they replace those of the preset.

```sh
python3 -m garage_audio.distortion_headroom_engine --driver-band tweeter --tweeter-hpf-hz 1500 \
  --fundamental-spl-db 95 --test-freq-hz 4000 --drive-level-dbfs -18 \
  --h2-db-below-f1 48 --h3-db-below-f1 55 --h4-db-below-f1 66 --h5-db-below-f1 70 --json
```

| Exit status | Meaning |
|---|---|
| 0 | Evaluated: clean, or with a warning and a cut |
| 2 | Refused or invalid: one line on stderr, and with `--json` also an object with `code` and `message` on stdout |

## Safety bounds

A value outside a bound is refused, never moved into range.

| Bound | Limit |
|---|---|
| Filter gain | Cut only, at most 0 dB |
| Limiter | -12.0 to -0.1 dBFS, always the last filter |
| Measurement level | At most -12 dBFS, default -15 dBFS |
| Tweeter high-pass | Mandatory, at least 800 Hz |
| Subsonic high-pass of a ported box | At least max(18 Hz, 0.75 x Fb); that floor is the default |
| `--allow-amp-clipping`, `--allow-excessive-thd`, `--allow-positive-eq-boost` | Always refused |

800 Hz is the lowest value the engine accepts, not a recommendation. Use the crossover frequency from the data sheet of the
tweeter, which is usually much higher. The configuration has to pass the DSP linter without a violation or a warning, otherwise it
is not given out.

`drive_level_dbfs` describes a sweep that already exists and may be up to 0 dBFS. It is not permission to repeat one that loud:
new measurements stay at or below -12 dBFS.

## Limits of the model

- **The cut is an estimate.** It assumes that THD falls 2 dB for each dB less drive. That fits H3. H2 falls only about 1 dB, so with a
  dominant H2 the real need can be twice the calculated cut. Clipping can disappear much faster. Measure again after each change.
- **The cut is relative to the drive level of the sweep.** Music that peaks above that level is still louder than the clean
  ceiling after the cut. The report shows the estimated drive level at the limit; a limiter at that level or below, if it is within
  the allowed range, holds the peaks there. The default limiter at -1 dBFS does not.
- **The cut stops at 18 dB.** If that is not enough, `cut_reaches_band_limit_estimate` is `false`. Look for a fault instead.
- **A digital cut only helps upstream of the clipping.** It lowers the level into the amplifier. If you make up for it with the
  gain knob, the amplifier clips again.
- **One frequency, H2 to H5.** Rub, buzz and higher harmonics are not included, and a clean result says nothing about a higher
  level or another frequency.
- **The configuration is a template.** It reads from stdin and writes to stdout, with the same filters on two channels. Put its
  filters into the chain of the right driver only. A tweeter high-pass on a full-range output would remove the bass.

## Related guides

- [Gain staging](gain-staging.md)
- [Bi-amp crossover alignment](biamp-crossover-alignment-engine.md)
- [Thermal compression advisor](thermal-compression-advisor.md)
- [Port velocity advisor](port-velocity-advisor.md)
