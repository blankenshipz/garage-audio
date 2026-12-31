# Align an active bi-amp or tri-amp speaker

With one amplifier channel per driver, the DSP has to do what a passive crossover did: split the bands, match the levels,
and make both drivers arrive together. This engine calculates the delays, level pads and polarity from a tape measure and
two data sheets, shows what the drivers add up to at the crossover, and writes a CamillaDSP configuration that only cuts.

You need Python 3 and nothing else. Nothing is played or changed. The result is **calculated from the values you enter**:
the drivers' own phase, their directivity and the room are not in it. Measure before you play loud.

To choose a crossover frequency, start with the [crossover advisor](crossover-advisor.md). For a speaker with one amplifier
and a crossover of coils and capacitors, use the
[passive crossover network engine](passive-crossover-network-engine.md).

## Quick start

From the repository root:

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine analyze --preset pa-12in-horn-biamp-lr4
PASS: pa-12in-horn-biamp-lr4 (bi-amp-2way)
  Speed of sound 340.28 m/s at 15 C
  Driver    Path m  Delay ms  Pad dB  Polarity
  woofer    4.0621    0.2579    0.00  normal
  tweeter   4.1498    0.0000  -11.00  normal
  LR4 woofer-tweeter at 1200 Hz, recommended polarity normal, used normal
    In phase 0.0 dB, inverted -60.0 dB, reverse null 60.0 dB deep
    Without delays: in phase -5.0 dB, inverted -1.7 dB, reverse null -3.3 dB deep
    Ripple within an octave 0.00 dB
  Lobing woofer-tweeter at 1200 Hz: spacing 330 mm, 1.16 wavelengths
    Lobe tilt 0.0 deg, null above 24.0 deg, null below -27.4 deg
Checks:
  pass  alignment woofer-tweeter: 0.000 ms left between the arrivals, 0.0 degrees at 1200 Hz
  pass  summation woofer-tweeter: normal polarity adds up to 0.0 dB, 0.0 dB lost to phase
  pass  reverse-null woofer-tweeter: inverted polarity is 60.0 dB quieter than normal
  pass  lobing woofer-tweeter: lobe tilt 0.0 degrees, first null 24.0 degrees
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

The throat of the horn is 85 mm farther back than the voice coil of the woofer, so the woofer waits 0.26 ms. Without that
delay the sum would be 5 dB down at the crossover, and the wrong polarity would even be louder than the right one.

## Presets

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine presets
pass  pa-12in-horn-biamp-lr4             PA top, 12 inch woofer under a horn with a recessed compression driver
pass  bookshelf-6p5in-dome-biamp         Bookshelf speaker, 6.5 inch woofer and dome tweeter on a flat baffle
pass  garage-2way-plus-ported-sub        Two-way garage speakers with a ported subwoofer closer to the listener
pass  triamp-3way-shop-monitor           Shop monitor with a ported woofer, midrange and horn tweeter
warn  wide-spacing-vertical-lobing-warn  Horn on a stand far above its woofer: aligned, but with a null close to the ear
pass  lr2-polarity-invert-check          LR2 crossover, which is only flat with the tweeter inverted
fail  unsafe-tweeter-hpf-600hz-fail      Counterexample: a tweeter crossed over at 600 Hz, refused
fail  unsafe-positive-pad-fail           Counterexample: a +3 dB pad that boosts the woofer, refused
```

`compare` puts setups side by side. Its exit status is that of the worst one:

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine compare --preset bookshelf-6p5in-dome-biamp --preset wide-spacing-vertical-lobing-warn --preset unsafe-tweeter-hpf-600hz-fail
Name                               Verdict  Type  Delay ms  Pad dB  Sum dB  Null dB  Null deg
bookshelf-6p5in-dome-biamp         pass     LR4     0.1018    -4.0     0.0     60.0      24.4
wide-spacing-vertical-lobing-warn  warn     LR4     0.0870   -11.0     0.0     60.0       8.2
unsafe-tweeter-hpf-600hz-fail      fail     refused: crossover_hz: must be a finite number from 800 to 10000 Hz, not 600.0 (tweeter protection)
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

With `--topologies` it compares LR2, LR4, LR8, BW2 and BW4 for one setup:

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine compare --preset bookshelf-6p5in-dome-biamp --topologies
Name                            Verdict  Type  Delay ms  Pad dB  Sum dB  Null dB  Null deg
bookshelf-6p5in-dome-biamp LR2  pass     LR2     0.1018    -4.0     0.0     60.0      24.4
bookshelf-6p5in-dome-biamp LR4  pass     LR4     0.1018    -4.0     0.0     60.0      24.4
bookshelf-6p5in-dome-biamp LR8  pass     LR8     0.1018    -4.0     0.0     60.0      24.4
bookshelf-6p5in-dome-biamp BW2  pass     BW2     0.1018    -4.0     3.0     60.0      24.4
bookshelf-6p5in-dome-biamp BW4  pass     BW4     0.1018    -4.0     3.0     60.0      24.4
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

## Use your own speaker

Start from the closest preset and replace what differs, with options or with a JSON file (`--input FILE`, or `-` for
standard input). An option wins over the file, and the file over the preset. Or give every field yourself:

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine delay --crossover-hz 1800 --spacing-mm 250 --woofer-offset-mm 45 --tweeter-offset-mm 10 --woofer-sensitivity-db 90 --tweeter-sensitivity-db 96 --temperature-c 5
PASS: input (bi-amp-2way)
  Speed of sound 334.32 m/s at 5 C
  Driver    Path m  Delay ms  Pad dB  Polarity
  woofer    3.0552    0.0000    0.00  normal
  tweeter   3.0100    0.1353   -6.00  normal
Checks:
  pass  alignment woofer-tweeter: 0.000 ms left between the arrivals, 0.0 degrees at 1800 Hz
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

The options are the field names with dashes. `DRIVER` is `sub`, `woofer`, `mid` or `tweeter`.

| Field | Meaning | Range | Default |
|---|---|---|---|
| `layout` | `bi-amp-2way`, `bi-amp-2way-plus-sub` or `tri-amp-3way` | | `bi-amp-2way` |
| `topology` | LR2, LR4, LR8, BW2 or BW4, for every crossover | | LR4 |
| `crossover_hz` | Crossover to the tweeter, and its high-pass | 800 to 10000 | required |
| `lower_crossover_hz` | Crossover sub to woofer, or woofer to mid; an octave or more below the other | 30 to 5000 | required with three ways |
| `spacing_mm` | Vertical distance from the tweeter down to the next driver, center to center | 0 to 2000 | required |
| `lower_spacing_mm` | The same between the two lower drivers | 0 to 5000 | required with three ways |
| `DRIVER_sensitivity_db` | From the data sheet | 60 to 130 | required |
| `sensitivity_basis` | `2.83v`, or `1w` for dB at 1 W | | `2.83v` |
| `DRIVER_impedance_ohm` | Only used with `1w` | 1 to 32 | 8 |
| `DRIVER_offset_mm` | How far the acoustic center is behind the baffle; negative is in front | -15000 to 15000 | 0 |
| `temperature_c` | Air temperature | -30 to 60 | 20 |
| `speed_of_sound_mps` | Instead of the temperature | 300 to 370 | calculated |
| `listening_distance_m` | From the baffle to the ear, horizontally | 0.3 to 50 | 3 |
| `ear_height_m` | Above the floor | 0 to 5 | 1 |
| `tweeter_height_m` | Above the floor; the other drivers are below | 0 to 5 | 1 |
| `DRIVER_delay_ms` | The delay you have now, instead of the calculated one | 0 to 20 | calculated |
| `DRIVER_pad_db` | The level cut you have now, instead of the calculated one | -60 to 0 | calculated |
| `polarity` | Tweeter relative to the driver below: `auto`, `normal`, `inverted` | | `auto` |
| `lower_polarity` | The same for the lower crossover | | `auto` |
| `port_tuning_hz` | Tuning of a ported box of the lowest driver | 5 to 120 | none, sealed |
| `subsonic_hpf_hz` | Subsonic high-pass | 18 to 200 | the lowest allowed if ported |
| `eq_gain_db`, `eq_freq_hz`, `eq_q` | One peaking cut on every output | -40 to 0, 20 to 20000, 0.1 to 10 | 0, 100, 1 |
| `shelf_gain_db`, `shelf_freq_hz`, `shelf_q` | One low shelf cut on every output | -40 to 0, 20 to 500, 0.1 to 0.7071 | 0, 100, 0.7071 |
| `limiter_dbfs` | Limiter on every output | -12.0 to -0.1 | -1 |
| `sweep_dbfs` | Level you will measure with | -120 to -12 | -18 |
| `identify_dbfs` | Level you will identify drivers with | -120 to -20 | -30 |
| `play_cap_min` | Longest play time | 1 to 240 | 180 |
| `sample_rate_hz` | 44100, 48000, 88200, 96000, 176400 or 192000 | | 48000 |

`sweep_dbfs`, `identify_dbfs` and `play_cap_min` are only checked. They are not part of a CamillaDSP configuration.

**Where is the acoustic center?** For a cone it is near the voice coil, for a dome near the dome, and for a horn near the
throat with the compression driver. An error of 10 mm is 0.03 ms, or 26 degrees at 2500 Hz. The null test below finds it.

## Check the polarity with a reverse null

Invert one driver on purpose. If the drivers are aligned, the sum has a deep notch at the crossover; if not, it is
shallow. LR2 and BW2 need one driver inverted for normal use, so there the notch appears *without* the inversion:

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine null-check --preset lr2-polarity-invert-check
PASS: lr2-polarity-invert-check (bi-amp-2way)
  LR2 woofer-tweeter at 2800 Hz, recommended polarity inverted, used inverted
    In phase -60.0 dB, inverted 0.0 dB, reverse null 60.0 dB deep
    Without delays: in phase -3.1 dB, inverted -3.0 dB, reverse null 0.1 dB deep
    Ripple within an octave 0.00 dB
Checks:
  pass  summation woofer-tweeter: inverted polarity adds up to 0.0 dB, 0.0 dB lost to phase
  pass  reverse-null woofer-tweeter: normal polarity is 60.0 dB quieter than inverted
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

| Topology | Phase between the filters | Polarity for use | Sum at the crossover |
|---|---|---|---|
| LR2 | 180 degrees | inverted | 0 dB |
| LR4 | 0 (360) degrees | normal | 0 dB |
| LR8 | 0 (720) degrees | normal | 0 dB |
| BW2 | 180 degrees | inverted | +3 dB |
| BW4 | 0 (360) degrees | normal | +3 dB |

A real null is 20 to 40 dB deep; the engine stops counting at 60 dB. To see what your present delays do, enter them:

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine null-check --preset bookshelf-6p5in-dome-biamp --woofer-delay-ms 0 --tweeter-delay-ms 0
WARN: bookshelf-6p5in-dome-biamp (changed) (bi-amp-2way)
  LR4 woofer-tweeter at 2500 Hz, recommended polarity normal, used normal
    In phase -3.1 dB, inverted -2.9 dB, reverse null -0.2 dB deep
    Without delays: in phase -3.1 dB, inverted -2.9 dB, reverse null -0.2 dB deep
    Ripple within an octave 3.71 dB
Checks:
  warn  summation woofer-tweeter: normal polarity adds up to -3.1 dB, 3.1 dB lost to phase
  warn  reverse-null woofer-tweeter: inverted polarity is 0.2 dB louder than normal
Recommendations:
  - Use the calculated delays and pads.
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

## Look at the vertical lobes

Two drivers above each other only add up in the direction in which they arrive together. Farther up or down there are
nulls, and the closer they are to your ear, the more the sound changes when you stand up:

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine lobing --preset wide-spacing-vertical-lobing-warn
WARN: wide-spacing-vertical-lobing-warn (bi-amp-2way)
  Lobing woofer-tweeter at 2000 Hz: spacing 600 mm, 3.50 wavelengths
    Lobe tilt 0.0 deg, null above 8.3 deg, null below -8.2 deg
Checks:
  warn  lobing woofer-tweeter: lobe tilt 0.0 degrees, first null -8.2 degrees
Recommendations:
  - Move the woofer and tweeter closer together or lower the crossover, and keep the ear at the design height.
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

Angles are relative to the direction of the ear; positive is up. A delay tilts the lobe towards the driver that is late. It
cannot move the nulls apart. Only a smaller spacing or a lower crossover does.

## Get a CamillaDSP configuration

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine dsp-config --preset lr2-polarity-invert-check
# Cut-only bi-amp-2way crossover for CamillaDSP 4.1. Set the devices before use. Not applied.
# Outputs: woofer 0 and 1, tweeter 2 and 3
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
    channels: 4
    format: F32_LE
mixers:
  drivers:
    channels:
      in: 2
      out: 4
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: 0.0
      - dest: 3
        sources:
          - channel: 1
            gain: 0.0
filters:
  woofer_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 2800.0
      order: 2
  woofer_level:
    type: Gain
    parameters:
      gain: 0.0
      inverted: false
      mute: false
  woofer_delay:
    type: Delay
    parameters:
      delay: 0.0
      unit: ms
      subsample: true
  tweeter_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 2800.0
      order: 2
  tweeter_level:
    type: Gain
    parameters:
      gain: -3.0
      inverted: true
      mute: false
  tweeter_delay:
    type: Delay
    parameters:
      delay: 0.088699
      unit: ms
      subsample: true
  limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
pipeline:
  - type: Mixer
    name: drivers
  - type: Filter
    channels: [0, 1]
    names: [woofer_lowpass, woofer_level, woofer_delay, limiter]
  - type: Filter
    channels: [2, 3]
    names: [tweeter_highpass, tweeter_level, tweeter_delay, limiter]
```

The devices are placeholders (standard input and output). Set yours and review it before use. It is checked with the
[DSP linter](../garage_audio/dsp_linter.py) first, and is not printed unless that passes without a warning. If you have
CamillaDSP, `camilladsp --check FILE` checks it as well.

- Every output ends with the limiter, and `volume_limit` keeps the volume control from boosting.
- A subwoofer gets both channels at -6.02 dB each, so the mono sum does not clip.
- With three ways the tweeter also passes the lower high-pass, and the lowest driver an all-pass with the phase of the
  upper crossover. This keeps the phase right at both. For Linkwitz-Riley it is exact; for
  Butterworth it is close if the crossovers are two octaves or more apart.
- A subsonic high-pass is on every output, because on one alone it would turn the phase at the crossover.
- A setup with the verdict warn is printed with a `# WARNING` line. One with the verdict fail is not printed.

## Verdicts and exit status

| Check | Warn | Fail |
|---|---|---|
| Phase left between the arrivals, at the crossover | above 15 degrees | above 120 degrees |
| Level lost to phase in the sum | above 1 dB | above 6 dB |
| Reverse null | less than 20 dB deep | |
| Lobe tilt | above 5 degrees | |
| Nearest vertical null | closer than 15 degrees | |

`delay`, `null-check` and `lobing` judge only their own part. `analyze`, `compare` and `dsp-config` judge everything.

| Exit status | Meaning |
|---|---|
| 0 | pass; also `presets` and `thresholds` |
| 1 | warn |
| 2 | fail, refused or invalid; a refusal is one line on standard error, and with `--json` also a JSON object |

With `dsp-config` a warning also ends with 1, although the configuration is complete. A reader that stops early, such as
`head`, does not change the exit status.

## Safety bounds

Outside of these nothing is calculated, and nothing is quietly corrected:

| Setting | Bound |
|---|---|
| Tweeter high-pass | at least 800 Hz |
| EQ, shelf and level pad | at most 0 dB |
| Shelf Q | at most 0.7071 |
| Limiter | -12.0 to -0.1 dBFS |
| Measurement sweep | at most -12 dBFS |
| Identify tone | at most -20 dBFS |
| Delay, entered or calculated | 0 to 20 ms |
| Subsonic high-pass | at least 18 Hz, and at least 0.7 times the port tuning |
| Playback | at most 240 minutes |

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine analyze --preset unsafe-tweeter-hpf-600hz-fail
refused: crossover_hz: must be a finite number from 800 to 10000 Hz, not 600.0 (tweeter protection)
```

```console
$ python3 -m garage_audio.active_speaker_biamp_alignment_engine analyze --preset unsafe-positive-pad-fail
refused: woofer_pad_db: must be a finite number from -60 to 0 dB, not 3.0
```

800 Hz is the least for any tweeter, not a recommendation: many need 2000 Hz or more. Stay above twice the resonance on
the data sheet. `thresholds` lists every bound, limit and input range.

## How it calculates

- Speed of sound: `c = 331.3 * sqrt(1 + T / 273.15)` in m/s.
- Path of a driver: `sqrt((distance + offset)^2 + (height - ear height)^2)`.
- Delay: `(longest path - path) / c`. The farthest driver gets none, so no delay is negative.
- Pad: lowest sensitivity less the driver's own. The louder driver is cut, the quieter one never boosted. Your amplifier
  channels must have the same gain.
- Sum: the complex responses of the filters, times the level, times `exp(-j 2 pi f t)` for the time that is left.
- Reverse null depth: the level with the right polarity less that with the opposite one.
- Lobe and nulls for drivers above each other: `asin(c t / d)` and `asin((c t ± wavelength / 2) / d)`, with the time `t`
  that is left and the spacing `d`. The engine also takes the different depths into account.

## Limitations

- Real drivers add their own phase and roll-off, most of all near the ends of their range. Expect to correct the delay by
  measurement.
- The delays are right for one ear position. The lobes are those of point sources far away.
- One topology is used for every crossover, and all drivers are taken to be on one vertical line.
- Preset values are plausible examples, not measurements of a product.

Corrections and better presets are welcome: see [Contributing](../CONTRIBUTING.md).
