# Convert a passive speaker to active bi-amping

A passive 2-way speaker has one amplifier and a crossover of coils, capacitors and resistors. In an active one every driver has its
own amplifier channel, and [CamillaDSP](https://github.com/HEnquist/camilladsp) splits the bands in front of a USB DAC with four or
more outputs. This engine calculates what the DSP has to do instead of the passive crossover: the level pad, the delay and the
crossover filters. It also sizes a capacitor that protects the tweeter, and writes a configuration that only cuts.

You need Python 3 and nothing else. Nothing is played or changed. The result is **calculated from the values you enter**: the drivers'
own response, their directivity and the room are not in it.

## Quick start

From the repository root, a woofer with a horn whose compression driver sits 18 cm farther back:

```console
$ python3 -m garage_audio.active_biamp_conversion_engine --preset econowave_horn_18cm_offset_1600hz_lr4
SAFE: econowave_horn_18cm_offset_1600hz_lr4
  Crossover LR4 at 1600 Hz, 2.67 times the tweeter resonance
  Driver   Outputs  Level dB  Trim dB  Delay ms  Polarity
  woofer   0, 1       122.00     0.00    0.5248  normal
  tweeter  2, 3       134.00   -12.00    0.0000  normal
  Protection capacitor 31.08 uF for 640 Hz, nearest E12 value 33 uF (603 Hz)
    At the crossover it costs 0.64 dB and leads by 21.8 degrees
  Limiter -1 dBFS
  DSP linter: pass, 0 violations, 0 warnings
Flags: TWEETER_CUT_PAD_APPLIED, HORN_TIME_ALIGNMENT_APPLIED, HIGH_TWEETER_TRIM_HISS_BENEFIT, PROTECTION_CAP_RECOMMENDED, BIAMP_CONVERSION_SAFE
WARN HIGH_TWEETER_TRIM_HISS_BENEFIT: the tweeter is cut by 12.0 dB in the DSP, which does not lower the hiss of its amplifier; an amplifier with less gain needs a smaller cut and is quieter
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

Use `--json` for the full report. The other presets:

```console
$ python3 -m garage_audio.active_biamp_conversion_engine --list-presets
econowave_horn_18cm_offset_1600hz_lr4     Efficient woofer and a compression driver whose horn puts it 18 cm farther back
bookshelf_dome_matched_amps_2200hz_lr4    Bookshelf speaker on a flat baffle with equal amplifiers; the woofer is 2.5 cm behind the dome
mismatched_pa_woofer_desktop_tweeter_amp  Woofer on a 32 dB PA amplifier, tweeter on a 20 dB desktop amplifier: the woofer is cut
low_xo_high_fs_dome_resonance_warn        Dome with a resonance of 1100 Hz crossed over at 1800 Hz: allowed, with a warning
unsafe_crossover_550hz_below_floor        REFUSED: a tweeter crossed over at 550 Hz, below the floor of 800 Hz
unsafe_positive_driver_boost              REFUSED: asks to boost the quieter driver instead of cutting the louder one
```

## What you need

- A DAC with at least four outputs on **one** clock. Two stereo DACs drift apart, and the delay with them.
- One amplifier channel per driver, so four for a stereo pair.
- The sensitivity of both drivers at 2.83 V, their impedance and the tweeter's resonance, all from the data sheets.
- The voltage gain of both amplifiers in dB. With a volume knob, this is the gain at the position you will leave it in.
- A protection capacitor for each tweeter.

The passive crossover must be removed from the signal path: each amplifier channel goes to its driver alone, through the protection
capacitor for the tweeter. For the choice of the frequency, see the [crossover advisor](crossover-advisor.md).

## Why a digital pad instead of an L-pad

A horn tweeter is often 10 dB or more louder than the woofer. A passive speaker burns the difference in the resistors of an L-pad: a
12 dB pad turns about 94 % of the power sent to it into heat. In the DSP the same pad is one number, has no heat, and does not change
when a voice coil warms up.

The engine adds amplifier gain to sensitivity for each driver and cuts the louder one by the difference. The other one stays at 0 dB.
**No driver is ever boosted**, because a boost uses up digital headroom and can clip. The louder driver can also be the woofer, as with
a PA amplifier on the woofer and a small desktop amplifier on the tweeter:

```console
$ python3 -m garage_audio.active_biamp_conversion_engine --preset mismatched_pa_woofer_desktop_tweeter_amp
SAFE: mismatched_pa_woofer_desktop_tweeter_amp
  Crossover BW4 at 2500 Hz, 3.33 times the tweeter resonance
  Driver   Outputs  Level dB  Trim dB  Delay ms  Polarity
  woofer   0, 1       129.00   -18.00    0.0000  normal
  tweeter  2, 3       111.00     0.00    0.0000  normal
...
Flags: WOOFER_CUT_PAD_APPLIED, PROTECTION_CAP_RECOMMENDED, BIAMP_CONVERSION_SAFE
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

A digital pad has one limit: it comes before the amplifier, so it does not lower the amplifier's own hiss, and an efficient horn makes that
easy to hear. At a tweeter cut of 10 dB or more the engine suggests an amplifier with less gain. Enter its gain and the cut shrinks. See
[gain staging](gain-staging.md).

## Time alignment

A compression driver sits at the back of its horn, so its sound starts farther from you than that of the woofer. 18 cm are 0.52 ms, or
0.84 of a wavelength at 1600 Hz, enough to spoil the sum at the crossover. The driver in front has to wait:

| `--acoustic-offset-cm` | Meaning | Delayed |
|---|---|---|
| positive | tweeter behind the woofer, as with a horn | woofer |
| 0 | both in one plane | none |
| negative | woofer behind the tweeter, as with a dome on a flat baffle | tweeter |

The delay is `abs(offset) / speed of sound`. Measure between the voice coils as a start, then correct it by measurement: invert the
tweeter, and look for the delay with the deepest null at the crossover. The flag `HORN_TIME_ALIGNMENT_APPLIED` is set only for a
positive offset. For a calculation from the listening position, with lobing and the reverse null, use the
[active speaker alignment engine](active-speaker-biamp-alignment-engine.md).

**Polarity.** The two filters of LR2 are 180 degrees apart at the crossover, so for LR2 the configuration inverts the tweeter. LR4 and
BW4 need no inversion. LR2 and LR4 add up flat; BW4 is 3 dB up at the crossover for drivers in phase.

## The capacitor that saves the tweeter

In a passive speaker the crossover always stands between the amplifier and the tweeter. In an active one the tweeter is wired straight to an
amplifier. A turn-on thump, DC from a failed output stage, swapped cables or a wrong configuration then reach it in full, and software cannot
prevent the first two. A film capacitor in series costs little next to a compression driver.

The engine puts its corner at `max(350 Hz, 0.4 * crossover)`, well below the crossover, and calculates `C = 1e6 / (2 * pi * Z * f)` in uF.

- Use a **non-polarized polypropylene** type, never a polarized electrolytic. Its voltage rating should be at least twice the peak voltage
  of the amplifier.
- It blocks DC and weakens low frequencies by 6 dB per octave. It does not protect against too much power above the crossover.
- It is not invisible: with a resistor of the nominal impedance it costs about 0.6 dB and turns the phase by about 22 degrees at the crossover.
  The pad and delay do **not** include this. Measure with the capacitor in place.
- The impedance of a real tweeter rises at its resonance, so the real corner differs from the calculated one.

## Stay away from the resonance

Below 800 Hz every crossover is refused. That is the least for any tweeter, not a recommendation. Below twice the tweeter's resonance the
engine warns, because the excursion and heat grow quickly there:

```console
$ python3 -m garage_audio.active_biamp_conversion_engine --preset low_xo_high_fs_dome_resonance_warn
SAFE: low_xo_high_fs_dome_resonance_warn
  Crossover LR4 at 1800 Hz, 1.64 times the tweeter resonance
...
Flags: TWEETER_CUT_PAD_APPLIED, TWEETER_RESONANCE_PROXIMITY_WARN, PROTECTION_CAP_RECOMMENDED, BIAMP_CONVERSION_SAFE
WARN TWEETER_RESONANCE_PROXIMITY_WARN: the crossover at 1800 Hz is below twice the tweeter resonance of 1100 Hz; cross over at 2200 Hz or higher if the woofer allows it
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

A warning does not change the exit status, so read the flags.

## Get the CamillaDSP configuration

```console
$ python3 -m garage_audio.active_biamp_conversion_engine --preset econowave_horn_18cm_offset_1600hz_lr4 --emit-yaml
# Cut-only active bi-amp crossover for CamillaDSP 4.1. Set the devices before use. Not applied.
# Outputs: 0 woofer left, 1 woofer right, 2 tweeter left, 3 tweeter right
# WARNING HIGH_TWEETER_TRIM_HISS_BENEFIT: the tweeter is cut by 12.0 dB in the DSP, which does not lower the hiss of its amplifier; an amplifier with less gain needs a smaller cut and is quieter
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
...
pipeline:
  - type: Mixer
    name: drivers
  - type: Filter
    channels: [0, 1]
    names: [woofer_lowpass, woofer_trim, woofer_delay, limiter]
  - type: Filter
    channels: [2, 3]
    names: [tweeter_highpass, tweeter_trim, tweeter_delay, limiter]
```

Outputs 0 and 1 are the woofers, 2 and 3 the tweeters, left before right. `--json --emit-yaml` puts the text into the report. The
[DSP linter](dsp-linter.md) checks every configuration in bi-amp mode with outputs 2 and 3 as tweeters. With a single violation or warning,
nothing is returned.

The devices are placeholders (`Stdin` and `Stdout`): enter your own.

## Use your own speaker

Every field is an option that replaces the value of the preset. Without `--preset` they replace those of the first preset, so give all that
differ from it:

```console
$ python3 -m garage_audio.active_biamp_conversion_engine --crossover-hz 2000 --crossover-slope LR2 --woofer-sens-db-283v 91 --tweeter-sens-db-283v 95 --woofer-z-ohm 8 --tweeter-z-ohm 6 --tweeter-fs-hz 800 --acoustic-offset-cm -3
SAFE: econowave_horn_18cm_offset_1600hz_lr4 (changed)
  Crossover LR2 at 2000 Hz, 2.50 times the tweeter resonance
  Driver   Outputs  Level dB  Trim dB  Delay ms  Polarity
  woofer   0, 1       117.00     0.00    0.0000  normal
  tweeter  2, 3       121.00    -4.00    0.0875  inverted
  Protection capacitor 33.16 uF for 800 Hz, nearest E12 value 33 uF (804 Hz)
    At the crossover it costs 0.64 dB and leads by 21.8 degrees
  Limiter -1 dBFS
  DSP linter: pass, 0 violations, 0 warnings
Flags: TWEETER_CUT_PAD_APPLIED, PROTECTION_CAP_RECOMMENDED, BIAMP_CONVERSION_SAFE
Calculated from entered values: measure before playing loud. Nothing was played or changed.
```

`--help` lists all options. From Python:

```python
from garage_audio.active_biamp_conversion_engine import analyze, preset_values

report = analyze(preset_values('bookshelf_dome_matched_amps_2200hz_lr4') | {'crossover_hz': 2500.0}, include_yaml=True)
print(report['tweeter_trim_db'], report['flags'], report['yaml'])
```

## Safety bounds

Outside these the engine refuses and never adjusts. All limits are allowed values themselves.

| Value | Bound |
|---|---|
| Crossover | 800 to 10000 Hz |
| Trim of each driver | 0 dB or less; `--allow-positive-driver-boost` is always refused |
| Delay | 0 to 20 ms, also the calculated one |
| Limiter | -12.0 to -0.1 dBFS |
| Sensitivity at 2.83 V | 60 to 125 dB |
| Amplifier gain | 0 to 60 dB |
| Impedances, tweeter resonance, speed of sound | above 0 |
| Slope | LR2, LR4 or BW4 |
| Sample rate | 44100, 48000, 88200, 96000, 176400 or 192000 Hz |

Texts, NaN and infinity are refused too. The exit status is 0 for a conversion that is not refused and 2 for a refusal or wrong usage:

```console
$ python3 -m garage_audio.active_biamp_conversion_engine --preset unsafe_crossover_550hz_below_floor --json
{
  "schema_version": 1,
  "ok": false,
  "refused": true,
  "error": {
    "code": "out_of_range",
    "message": "crossover_hz: must be from 800 to 10000 Hz, not 550 (tweeter protection)"
  }
}
refused: crossover_hz: must be from 800 to 10000 Hz, not 550 (tweeter protection)
```

```console
$ python3 -m garage_audio.active_biamp_conversion_engine --preset unsafe_positive_driver_boost
refused: allow_positive_driver_boost: must be false; the louder driver is cut, no driver is ever boosted
```

`BIAMP_CONVERSION_SAFE` means that no bound was broken and the linter passed. It does not know your wiring or your amplifier's power. The
limiter caps the digital signal, not the power at the tweeter. The impedance of the woofer is checked and reported, but no result depends on
it. See the [safety invariants](guides/safety-invariants.md).

## First power-up

1. With the tweeters disconnected, play a quiet signal and check each amplifier channel: outputs 0 and 1 carry lows, 2 and 3 only highs.
2. Connect the tweeters through their capacitors, with the volume at the minimum.
3. Switch the DAC and DSP on first and the amplifiers last. Switch off in the opposite order.
4. Raise the level slowly, then measure level, delay and polarity before you play loud.

## Related pages

- [Active speaker alignment engine](active-speaker-biamp-alignment-engine.md): geometry, lobing, reverse null and three ways
- [Passive crossover network engine](passive-crossover-network-engine.md): if you stay with one amplifier
- [DSP linter](dsp-linter.md): check a configuration after you edit it
