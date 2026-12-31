# Equal-loudness contour engine guide

Turn the music down and the bass seems to go first. This engine calculates how much of that is your hearing, after
ISO 226:2023, and writes CamillaDSP filters that restore the balance **without boosting anything**.

The code is `garage_audio/equal_loudness_contour_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens
no audio device, plays nothing and changes no setting. It calculates from the values you type in and measures nothing.

## Quick start

Run these from the top folder of the repository:

```sh
python3 -m garage_audio.equal_loudness_contour_engine --list-presets
python3 -m garage_audio.equal_loudness_contour_engine --ladder
python3 -m garage_audio.equal_loudness_contour_engine --preset late-night --port-tuning-hz 35
python3 -m garage_audio.equal_loudness_contour_engine --listening-spl-db 60 --reference-spl-db 80 --json
python3 -m garage_audio.equal_loudness_contour_engine --preset late-night --yaml
```

| Option | Meaning | Range | Default |
|---|---|---|---|
| `--preset` | A step of the volume ladder | see below | none |
| `--listening-spl-db` | Level at your seat. Replaces the one of a preset | 45 to 90 | required without a preset |
| `--reference-spl-db` | Level at which the system was calibrated | 75 to 90 | 82 |
| `--port-tuning-hz` | Tuning Fb of a ported speaker | 10 to 120 | not judged |
| `--subsonic-hpf-hz` | High-pass that the speaker has or shall get | 10 to 120 | the required one, if ported |
| `--low-edge-hz` | Lowest frequency that is compensated | 20 to 80 | the port tuning within this range, or 31.5 |
| `--limiter-dbfs` | Limiter at the end of the chain | -12 to -0.1 | -1 |
| `--program-peak-dbfs` | Peaks of the program at the reference level | -40 to 0 | -6 |
| `--sample-rate-hz` | Sample rate of CamillaDSP | 44100, 48000, 88200, 96000, 192000 | 48000 |

`--ladder`, `--yaml` and `--list-presets` exclude each other. `--json` prints JSON, also for errors.

Exit status: `0` for pass or warn, `1` for fail, `2` for invalid values.

## The model

ISO 226:2023 gives the level L_f of a tone that is as loud as a 1000 Hz tone of L_N phon:

```text
L_f = 10/alpha_f * log10( (4e-10)^(0.3 - alpha_f) * (10^(0.03 L_N) - 10^0.072)
                          + 10^(alpha_f (T_f + L_U) / 10) ) - L_U
```

The table of the standard has alpha_f, L_U and T_f for 29 frequencies from 20 Hz to 12.5 kHz. Between them the level is
interpolated linearly over the logarithm of the frequency. At 1000 Hz it is L_N by definition.

| Loudness | 20 Hz | 50 Hz | 100 Hz | 1 kHz | 4 kHz | 12.5 kHz |
|---|---|---|---|---|---|---|
| 40 phon | 99.74 | 77.77 | 64.24 | 40.00 | 36.72 | 51.31 |
| 60 phon | 109.37 | 89.93 | 78.50 | 60.00 | 57.65 | 68.58 |
| 80 phon | 118.86 | 101.81 | 92.46 | 80.00 | 78.45 | 85.61 |

From 40 to 80 phon, 1 kHz rises by 40 dB, but 20 Hz only by 19 dB. So if you turn everything down by the same amount, the
bass loses more loudness than the midrange.

Two parts go beyond the standard, and the report says so:

- **Above 12.5 kHz** the value of 12.5 kHz is held up to 20 kHz. The compensation does not grow there.
- **Above 80 phon** the standard ends at 4 kHz. The formula is used beyond that, for example for a reference of 82 dB.

ISO 226 describes pure tones in a free field and listeners with normal hearing. Music in a garage is neither. Take the
result as a starting point and trust your ears.

## Compensation by cuts only

```text
differential(f) = (L_f(f, listening) - listening) - (L_f(f, reference) - reference)
target(f)       = differential(f) - largest differential in the usable band
```

A classic loudness button boosts the bass. In a garage that is the wrong direction:

- **Excursion**: for the same level, a cone moves four times as far for each octave down. A 12 dB boost is four times the
  excursion on top.
- **Power**: 12 dB more is 16 times the power into the voice coil.
- **Clipping**: digital audio ends at 0 dBFS. A boost needs headroom that loud passages do not have.

So the largest value of the target is 0 dB, normally at the lowest bass, and everything else is cut. You turn the volume up
by the midrange cut to get back to your listening level. The volume then still stays below its reference setting, so
the bass gets no more level than at the reference. It does get more than without the filters: that is the purpose.

Below the usable band the target stays at 0 dB. Bass that the speaker cannot play never costs midrange.

The filters are two high shelves, three broad peaking cuts, a subsonic high-pass if one is needed, and one limiter. Their
gains are fitted by least squares. The report gives the RMS error for bass (up to 250 Hz), midrange (250 Hz to 4 kHz) and
treble.

## The volume ladder

One set of filters fits one listening level. The ladder has four, here for a reference of 82 dB:

| Preset | Listening level | Midrange cut | Fit error RMS | Volume | Headroom left |
|---|---|---|---|---|---|
| `late-night` | 55 dB | 12.64 dB | 0.30 dB | -14.2 dB | 19.3 dB |
| `background` | 65 dB | 7.99 dB | 0.19 dB | -8.9 dB | 14.0 dB |
| `workshop` | 75 dB | 3.30 dB | 0.08 dB | -3.7 dB | 8.7 dB |
| `reference` | 82 dB | 0 dB | 0 dB | 0 dB | 5.0 dB |

- **Volume** is relative to the setting at the reference level, with the turn-up for the midrange cut included.
- The quieter you listen, the deeper is the cut. At or above the reference level nothing is compensated.
- The levels stay the same with another `--reference-spl-db`. With 75 dB, `reference` is louder than the calibration and warns.

To use a step, measure the level at your seat, print the configuration with `--yaml`, set your device names and check it:

```sh
python3 -m garage_audio.equal_loudness_contour_engine --preset late-night --port-tuning-hz 35 --yaml > late-night.yml
camilladsp --check late-night.yml
```

Turn the volume **down** before you load or remove the filters. Without them everything but the bass is louder at once.
The configuration is for plain stereo. With a crossover, put the filters before it and keep a limiter on every output.

## Safety bounds

These always hold, and a set of filters that breaks one is refused:

- Every gain is 0 dB or below, and the sum of all filters is too, checked 48 times per octave from 5 Hz to 20 kHz.
- Every shelf has a Q of 0.7071 or below, so it has no overshoot. The engine uses 0.5.
- There is exactly one limiter. It is the last filter, at -12 to -0.1 dBFS.
- `volume_limit` is 0 dB.

### Ported speakers

Below its tuning Fb, a port no longer holds the cone. A high-pass at `max(18, 0.7 * Fb)` Hz or higher is required, for example
24.5 Hz for a tuning of 35 Hz. The filters get a Butterworth high-pass of 24 dB/octave there if you state none or one that is
too low. The verdict is about the one you stated.

### Verdicts

| Check | WARN | FAIL |
|---|---|---|
| Midrange cut | above 15 dB | above 20 dB |
| Fit error RMS | above 1 dB | above 2 dB |
| Headroom | below 0 dB | never |
| Stated high-pass, ported | below the required one, or above it and the tuning | below 0.7 of the required one |
| Listening level | above the reference | never |

A fail still prints the configuration, as its filters are safe on their own. Correct the cause first.

## Which loudness tool to use

The [loudness contour advisor](loudness-contour-advisor.md) came first and stays as it is.

| | This engine | Loudness contour advisor |
|---|---|---|
| Standard | ISO 226:2023 | ISO 226:2003 |
| Best for | Presets for several levels and a complete configuration | One level, with noise, SNR and session length judged |
| Output | Complete CamillaDSP configuration | Filters to merge into your own |
| High-pass for a ported box | at least max(18, 0.7 * Fb) Hz | 0.8 * f3 |

Use one of them, never both: the cuts would add up. To hear quiet passages at night, the
[late-night compressor](dynamic-range-compressor-engine.md) does a different job. The [DSP linter](dsp-linter.md) checks the
configuration again after you have edited it.

## Low-volume mode after ISO 226:2003

A second mode for quiet listening. It uses the older ISO 226:2003 contours and lets you set the strength of the
compensation and a limit for the deepest cut. Everything above stays as it is.

### Why quiet music sounds thin

Fletcher and Munson showed in 1933 that the ear is less sensitive to bass, and the more so the quieter it gets. ISO 226
is the modern version of their curves. Formula (1) of the 2003 edition:

```text
Af = 4.47e-3 * (10^(0.025 * phon) - 1.15) + (0.4 * 10^((Tf + Lu)/10 - 9))^af
Lp = (10/af) * log10(Af) - Lu + 94
```

The table has af, Lu and Tf for 29 frequencies from 20 Hz to 12.5 kHz. At 1000 Hz, Lp is the phon value by definition.
From 80 down to 58 dB, the band from 40 to 120 Hz loses 8 dB on average against 1000 Hz, the midrange next to nothing.

### Why the midrange is cut and the bass is not boosted

```text
deficit(f) = (Lp(f, listening) - listening) - (Lp(f, reference) - reference)
target(f)  = strength * (deficit(f) - largest deficit in the band)
```

A bass boost costs excursion, amplifier power and digital headroom, and it is still there when somebody turns the music up.
So the peak of the target is 0 dB and the midrange (300 to 4000 Hz) is lowered instead. Turn the volume up by the net
SPL reduction to get the midrange back, and **down again before you remove the filters**.

- The band goes from 40 Hz, or from `--sub-f3-hz` within 20 to 120 Hz, to 12.5 kHz.
- If the target is deeper than `--max-cut-db`, the whole curve is scaled so that its deepest cut is that value.
- From 2 dB below the reference level on, the compensation is bypassed and only the limiter is left.
- Below `--sub-f3-hz` the target is held at 0 dB, so it asks for nothing that the speaker cannot play. This is **not a
  high-pass**. Turning the volume up also turns up what is below, so a ported speaker needs a high-pass of its own.

### Commands

```sh
python3 -m garage_audio.equal_loudness_contour_engine --preset late_night_wrenching_58db_from_80db
```

```text
Low-volume compensation, ISO 226:2003: CUT-ONLY
  Listening 58 dB, reference 80 dB, strength 0.7, max cut -9 dB
  Net SPL reduction 6.56 dB, perceived bass restoration 5.15 dB, residual RMS 0.18 dB
  Flags: QUIET_LISTENING_COMPENSATION_ACTIVE, SAFE_CUT_ONLY_VERIFIED
Band            Hz         deficit dB  target dB  filters dB
bass       40-120                7.99      -1.21       -1.41
midrange   300-4000              0.24      -6.63       -6.56
air        6000-12500            0.99      -6.10       -6.01
Filters:
  loudness_shelf_1   Highshelf 89.4 Hz, Q 0.5, -3.29 dB
  loudness_shelf_2   Highshelf 380.7 Hz, Q 0.5, -0.68 dB
  loudness_mid       Peaking 700 Hz, Q 0.5, -2.27 dB
  loudness_presence  Peaking 3000 Hz, Q 0.5, -2.43 dB
  loudness_treble    Peaking 6500 Hz, Q 0.8, -1.61 dB
  output_limiter     -1 dBFS
```

With your own values:

```sh
python3 -m garage_audio.equal_loudness_contour_engine --mode iso226-2003 --listening-spl-db 55 --reference-spl-db 80 --compensation-strength 0.5 --max-cut-db -6 --sub-f3-hz 45
```

```text
Low-volume compensation, ISO 226:2003: CUT-ONLY
  Listening 55 dB, reference 80 dB, strength 0.5, max cut -6 dB
  Net SPL reduction 5.12 dB, perceived bass restoration 4.06 dB, residual RMS 0.14 dB
  Flags: QUIET_LISTENING_COMPENSATION_ACTIVE, SUB_ROLLOFF_PROTECTED, SAFE_CUT_ONLY_VERIFIED
```

The end of the CamillaDSP configuration, with the limiter last:

```sh
python3 -m garage_audio.equal_loudness_contour_engine --preset late_night_wrenching_58db_from_80db --emit-yaml
```

```text
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [loudness_shelf_1, loudness_shelf_2, loudness_mid, loudness_presence, loudness_treble, output_limiter]
```

An unsafe request is refused with exit status 2:

```sh
python3 -m garage_audio.equal_loudness_contour_engine --preset unsafe_positive_bass_boost
```

```text
error: allow_positive_bass_boost: must be false, this engine only cuts
```

`--json` prints the whole report. `--emit-yaml` is the same as `--yaml` and works in both modes. A preset or an option of
this mode selects it, and `--mode iso226-2003` does so explicitly. Options that only one mode knows are refused in the
other one. `--list-presets` prints the volume ladder to stdout and the presets below to stderr; with `--json` both are in
the object, and with `--mode iso226-2003` only the ones below are printed, to stdout.

In Python, `low_volume_compensation_2003(58, 80)` returns the same report as a dict.

| Preset | Listening / reference | Result | Net SPL reduction | Bass restoration |
|---|---|---|---|---|
| `late_night_wrenching_58db_from_80db` | 58 / 80 dB | active | 6.56 dB | 5.15 dB |
| `early_morning_coffee_65db_from_82db` | 65 / 82 dB | active | 5.09 dB | 4.01 dB |
| `daytime_reference_80db_bypass` | 80 / 80 dB | bypassed | 0 dB | 0 dB |
| `ultra_quiet_50db_clamped_cut` | 50 / 80 dB, strength 1 | clamped from -14.3 to -9 dB | 8.01 dB | 6.27 dB |
| `unsafe_positive_bass_boost` | 58 / 80 dB | refused | | |
| `unsafe_shelf_q_1_1` | 58 / 80 dB | refused | | |

**Net SPL reduction** is the mean cut of the filters from 300 to 4000 Hz, as a positive number. **Bass restoration** is how
far their mean response in the bass is above that in the midrange. **Residual RMS** is filters minus target within the band.

### Flags

| Flag | Meaning |
|---|---|
| `QUIET_LISTENING_COMPENSATION_ACTIVE` | The filters cut something |
| `COMPENSATION_BYPASSED_NEAR_REF` | Listening level at most 2 dB below the reference, or above it |
| `DEEP_NIGHT_CUT_CLAMPED` | The curve was scaled to `max_cut_db`, so it is weaker than asked for |
| `SUB_ROLLOFF_PROTECTED` | `sub_f3_hz` was given, and the target is held at 0 dB below it |
| `SAFE_CUT_ONLY_VERIFIED` | All gains, shelf Q, the summed response and the [DSP linter](dsp-linter.md) were checked. Always there |

### Safety bounds of this mode

Everything outside of these is refused, with exit status 2 or an `EqualLoudnessContourError`. So are NaN, infinities and bools.

| Value | Accepted | Default |
|---|---|---|
| `allow_positive_bass_boost` | only false | false |
| `listening_spl_db` | above 20, up to 115 | required without a preset |
| `reference_spl_db` | above 20, up to 115 | 80 |
| `compensation_strength` | 0 to 1 | 0.7 |
| `max_cut_db` | -18 to 0, with a note below -12 | -9 |
| `shelf_q` | 0.1 to 0.7071 | 0.5 |
| `limiter_dbfs` | -12 to -0.1, always the last filter | -1 |
| `sub_f3_hz` | above 0 | none, the band begins at 40 Hz |

ISO 226:2003 ends at 90 phon, and at 4 kHz above 80 phon. The formula is used beyond that, and the report says so.
