# Crossover power split engine

An active crossover decides how much of the amplifier power ends up in the smallest voice coil of the speaker. This engine calculates the
split between sub, woofer and tweeter for a program spectrum, compares it with the ratings, and gives a cut-only protection trim and a
CamillaDSP configuration. The code is in `garage_audio/crossover_power_split_engine.py` (standard library only).

It is read-only: it opens no file or device, does not use the network, and plays, writes and applies nothing. **It is a calculation from the
values you type in, not a measurement.**

Related pages: the [crossover designer engine](crossover-designer-engine.md) for the filters themselves, the
[bi-amp alignment engine](active-speaker-biamp-alignment-engine.md) for delay and polarity, the
[thermal compression advisor](thermal-compression-advisor.md) for the coil temperature, and the [DSP linter](dsp-linter.md) that checks the
configuration.

## Frequency controls heat

A tweeter gets everything above its crossover. Lower the crossover, and it takes over octaves that hold much more power than the top ones.
These are the shares of a 2-way speaker, calculated with this engine:

| Spectrum | Topology | Tweeter at 2500 Hz | Tweeter at 1200 Hz | Ratio |
|---|---|---|---|---|
| `pink_noise` | LR2 | 26.9 % | 39.2 % | 1.46 |
| `pink_noise` | LR4 | 28.6 % | 40.0 % | 1.40 |
| `iec_268_1_music` | LR2 | 9.4 % | 22.8 % | 2.42 |
| `iec_268_1_music` | LR4 | 9.6 % | 23.5 % | 2.46 |
| `bass_heavy_edm` | LR2 | 3.1 % | 6.7 % | 2.12 |
| `bass_heavy_edm` | LR4 | 3.5 % | 7.4 % | 2.14 |

So with music, going from 2500 Hz to 1200 Hz **more than doubles** the tweeter power: 2.46 times with LR4, which is 3.9 dB. With pink noise it
is only 1.40 times, because the tweeter already gets a large share at 2500 Hz.

## Slope controls excursion

A steeper slope removes power *below* the crossover, where the cone or dome moves most. It does **not** make the tweeter cooler. An LR2
high-pass also loses more than LR4 just above the corner, and that outweighs what it leaks below. In the table above, LR4 gives the tweeter
slightly more power than LR2. Go from LR2 to LR4 for excursion and distortion. For heat, raise the crossover or lower the level.

## Protection rules

| Rule | What happens |
|---|---|
| Tweeter high-pass at 800 Hz or higher | Refused below it, without exception |
| At least 2 × Fs of the tweeter | `TWEETER_RESONANCE_PROXIMITY_WARN` below it |
| At least 2.5 × Fs with LR2 or BW2 | `SHALLOW_SLOPE_TWEETER_EXCURSION_WARN` below it |
| Average power within the rating | `TWEETER_`, `WOOFER_` or `SUB_THERMAL_OVERLOAD` above it |
| None of these flags | `CROSSOVER_POWER_SPLIT_SAFE` |

800 Hz is a floor and no recommendation. Most dome tweeters need 2 × Fs, which is higher. Follow the data sheet if it asks for more.

## Examples

### A safe 3-way speaker

This is the default preset.

```console
$ python3 -m garage_audio.crossover_power_split_engine
3-way LR4 at 80 Hz and 2400 Hz, iec_268_1_music, 100 W
Flags: CROSSOVER_POWER_SPLIT_SAFE

Driver    Share %   Power W  Rating W   Used %  Headroom dB
sub          9.03      9.03     300.0      3.0        15.22
woofer      79.86     79.86     100.0     79.9         0.98
tweeter     11.12     11.12      25.0     44.5         3.52

Tweeter crossover / resonance: 2.67
Tweeter power from below the crossover: 1.03 W
Protection trim: 0.00 dB
DSP linter: pass, 0 violations, 0 warnings
Read-only: nothing was applied. This is a calculation from stated values and not a measurement. The limiter catches peaks, it is no thermal protection. Check any configuration before you load it.
```

### A tweeter crossed too low

```console
$ python3 -m garage_audio.crossover_power_split_engine --preset two_way_low_1200hz_lr2_tweeter_overload
2-way LR2 at 1200 Hz, pink_noise, 80 W
Flags: TWEETER_THERMAL_OVERLOAD

Driver    Share %   Power W  Rating W   Used %  Headroom dB
woofer      60.81     48.64     100.0     48.6         3.13
tweeter     39.19     31.36      15.0    209.0        -3.20

Tweeter crossover / resonance: 2.67
Tweeter power from below the crossover: 1.30 W
Protection trim: -3.21 dB
DSP linter: pass, 0 violations, 0 warnings
Recommendations:
  - Lower the level of all ways by 3.21 dB (cut only). That brings every driver inside its rating and keeps the balance.
  - Or raise tweeter_hpf_hz from 1200 to 4150 Hz: the tweeter then gets 15.0 W of 15 W, and the woofer 65.0 W of 100 W.
  - Upgrade LR2 to LR4 against excursion below the crossover. It is no cure for heat: at 1200 Hz the tweeter would get 32.0 W instead of 31.4 W.
Read-only: nothing was applied. This is a calculation from stated values and not a measurement. The limiter catches peaks, it is no thermal protection. Check any configuration before you load it.
```

The trim lowers all ways together, so the tonal balance stays. `recommended_trim_db` in the JSON is the exact value,
-10 · log10(highest utilization). `applied_trim_db`, which is shown here and written to the YAML, is rounded down to 0.01 dB so that the driver
ends below its rating. The flags always describe the state before the trim.

### EDM with a large sub

```console
$ python3 -m garage_audio.crossover_power_split_engine --preset edm_three_way_sub_heavy_power_split
3-way LR4 at 100 Hz and 2500 Hz, bass_heavy_edm, 400 W
Flags: CROSSOVER_POWER_SPLIT_SAFE

Driver    Share %   Power W  Rating W   Used %  Headroom dB
sub         60.88    243.53     500.0     48.7         3.12
woofer      34.88    139.51     200.0     69.8         1.56
tweeter      4.24     16.95      40.0     42.4         3.73

Tweeter crossover / resonance: 2.50
Tweeter power from below the crossover: 1.32 W
Protection trim: 0.00 dB
DSP linter: pass, 0 violations, 0 warnings
Read-only: nothing was applied. This is a calculation from stated values and not a measurement. The limiter catches peaks, it is no thermal protection. Check any configuration before you load it.
```

### A horn too close to its resonance

```console
$ python3 -m garage_audio.crossover_power_split_engine --preset high_fs_horn_tweeter_resonance_warn
2-way LR4 at 2000 Hz, iec_268_1_music, 100 W
Flags: TWEETER_RESONANCE_PROXIMITY_WARN

Driver    Share %   Power W  Rating W   Used %  Headroom dB
woofer      86.95     86.95     200.0     43.5         3.62
tweeter     13.05     13.05      40.0     32.6         4.86

Tweeter crossover / resonance: 1.43
Tweeter power from below the crossover: 1.05 W
Protection trim: 0.00 dB
DSP linter: pass, 0 violations, 0 warnings
Recommendations:
  - Cross at 2800 Hz or higher, or use a tweeter with a lower resonance. The trim does not cure this.
Read-only: nothing was applied. This is a calculation from stated values and not a measurement. The limiter catches peaks, it is no thermal protection. Check any configuration before you load it.
```

### A refusal

The exit status is 2 and the message goes to the standard error.

```console
$ python3 -m garage_audio.crossover_power_split_engine --preset unsafe_tweeter_hpf_500hz
refused: tweeter_hpf_hz: 500 Hz is below the tweeter protection floor of 800 Hz
```

### The CamillaDSP configuration

```console
$ python3 -m garage_audio.crossover_power_split_engine --preset two_way_low_1200hz_lr2_tweeter_overload --emit-yaml
# Cut-only active crossover for CamillaDSP. Set the devices before use. Not applied.
# Outputs (left and right): woofer 0 and 1, tweeter 2 and 3
# Flags before the trim: TWEETER_THERMAL_OVERLOAD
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
  ways:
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
  tweeter_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 1200.0
      order: 2
  woofer_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 1200.0
      order: 2
  woofer_trim:
    type: Gain
    parameters:
      gain: -3.21
      scale: dB
      inverted: false
      mute: false
  tweeter_trim:
    type: Gain
    parameters:
      gain: -3.21
      scale: dB
      inverted: true
      mute: false
  limiter:
    type: Limiter
    parameters:
      clip_limit: -3.0
pipeline:
  - type: Mixer
    name: ways
  - type: Filter
    channels: [0, 1]
    names: [woofer_lowpass, woofer_trim, limiter]
  - type: Filter
    channels: [2, 3]
    names: [tweeter_highpass, tweeter_trim, limiter]
```

Set the devices, and check the outputs against your wiring **before** a tweeter is connected. Every way has a left and a right output. With LR2
and BW2 every other way is inverted, as these filters need. Every emitted configuration has passed the linter with 0 violations and 0 warnings,
otherwise the engine refuses to print it. The linter does not know Fs: a configuration with a resonance or slope warning passes too, and the
warning stays in its comments.

### Presets and options

```console
$ python3 -m garage_audio.crossover_power_split_engine --list-presets
three_way_80hz_2400hz_lr4_music_safe
    3-way garage speaker with music, 80 Hz and 2400 Hz LR4, everything inside its rating
two_way_low_1200hz_lr2_tweeter_overload
    2-way speaker with a dome tweeter crossed far too low at 1200 Hz with LR2, pink noise
edm_three_way_sub_heavy_power_split
    3-way party speaker with EDM, where the sub takes most of the power
high_fs_horn_tweeter_resonance_warn
    2-way horn whose tweeter resonates at 1400 Hz, crossed at 2000 Hz: too close
unsafe_tweeter_hpf_500hz
    refused: a tweeter high-pass at 500 Hz, below the floor of 800 Hz
unsafe_allow_tweeter_overload
    refused: asks to allow an overloaded tweeter
```

`--json` prints the whole report, including the YAML. Every input can replace the value of the preset: `--ways`, `--topology`, `--spectrum`,
`--sub-lpf-hz`, `--tweeter-hpf-hz`, `--total-system-watts`, `--sub-rms-w`, `--woofer-rms-w`, `--tweeter-rms-w`, `--tweeter-fs-hz`, `--gain-db`
and `--limiter-db`. Write negative values with an equals sign, such as `--limiter-db=-6`.

## Safety bounds

Anything outside is refused with exit status 2, and from Python with `CrossoverPowerSplitError`.

| Input | Accepted |
|---|---|
| `tweeter_hpf_hz` | 800 Hz to below 20 kHz |
| `sub_lpf_hz` (3-way) | above 20 Hz and below `tweeter_hpf_hz` |
| `total_system_watts`, every rating | above 0 W |
| `tweeter_fs_hz` | above 0 to 10000 Hz |
| `gain_db` | -60 to 0 dB, never a boost |
| `limiter_db` | -12.0 to -0.1 dBFS |
| `allow_unsafe_tweeter_overload` | only false |
| `ways`, `topology`, `spectrum` | 2 or 3; LR2, LR4, BW2 or BW4; the three spectra below |

NaN, infinities and unknown presets are refused as well. An exit status of 0 only means that there is a report: read its flags.

## Model and limits

- **Program.** `pink_noise` has equal power per octave. `iec_268_1_music` is a closed-form **approximation** of the simulated programme signal of
  IEC 60268-1 (formerly 268-1), and was not checked against the text of the standard: do not use it for a rating test. Its power per Hz peaks at
  69 Hz and its power per octave falls above 1 kHz. `bass_heavy_edm` is an assumed shape with 9 dB more bass below about 120 Hz. The formulas are
  at the top of the module.
- **Integration.** 20 Hz to 20 kHz, 2049 points evenly spaced in log frequency, trapezoidal rule.
- **Power.** `total_system_watts` is the average power of one complete speaker, not the peak power of the amplifier. All ways are assumed to
  have the same load, sensitivity and gain. A tweeter that is padded down gets less than calculated.
- **Ratings.** A tweeter rating often already assumes a certain crossover and IEC noise. Then the watts of the coil alone are lower than printed.
- **Not modelled.** Subsonic and other protection high-passes of the sub and woofer. The YAML does not contain them either: a ported sub needs
  one, see the [subwoofer excursion protection engine](subwoofer-excursion-protection-engine.md).
- **Limiter.** It catches peaks. It is no thermal protection, because a limited signal can still have a high average.
