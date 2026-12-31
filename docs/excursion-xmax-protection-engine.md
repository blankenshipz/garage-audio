# Excursion and Xmax protection engine

This engine calculates how far the cone of a sealed or ported woofer moves from 15 to 120 Hz at full amplifier power, compares it with Xmax and
Xmech, and writes a CamillaDSP configuration that keeps it within Xmax. The [DSP linter](dsp-linter.md) checks every configuration. The code is
[garage_audio/excursion_xmax_protection_engine.py](../garage_audio/excursion_xmax_protection_engine.py), standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## Why a ported woofer destroys itself below Fb

At the tuning frequency Fb the air in the port resonates and its pressure holds the cone almost still. Below Fb the port is only a hole: the air goes
in and out, the box no longer acts as a spring, and just the suspension is left. The cone unloads. PA woofers suffer most, because they combine a high
Fb, a short Xmax and a lot of power. A kick drum, a dropped microphone or a synthesizer note below Fb can drive the coil against its stop within
seconds, and there is little to hear before it does, since the port produces hardly any level there.

The preset `pa_12in_ported_45hz_unloading_saved` (Fb 45 Hz, Xmax 8 mm, Xmech 18 mm, 300 W) shows it. Peak excursion in mm:

| Hz | No high-pass | 38 Hz, order 2 | 38 Hz, order 4 |
| ---: | ---: | ---: | ---: |
| 15 | 25.6 | 3.9 | 0.6 |
| 20 | 21.9 | 5.8 | 1.7 |
| 30 | 14.6 | 7.7 | 5.3 |
| 38 | 7.9 | 5.6 | 5.6 |
| 45 | 3.2 | 2.6 | 2.8 |
| 63 | 7.3 | 6.9 | 7.2 |
| 90 | 5.5 | 5.5 | 5.5 |

The dip is at Fb. A sealed box has no such spike, because its air spring works down to DC, but a small woofer can still be overpowered.

## Which high-pass

A Butterworth high-pass of order 2 falls at 12 dB per octave, one of order 4 at 24 dB per octave. Both are 3 dB down at the corner. One octave below
it, order 2 leaves 24 % of the excursion and order 4 leaves 6 %. Use order 4, the default, for ported boxes. Order 2 has less group delay and is often enough
for a sealed box. Neither helps against the excursion above the corner: that takes less power, which is what the ceiling trim does.

## Why excursion follows the square root of the power

The model is linear, so the excursion is proportional to the voltage, and the voltage to the square root of the power. Twice the power gives 1.41 times the
excursion; half the excursion needs a quarter of the power. So the power that just reaches Xmax is `P x (Xmax / x)^2`, and the trim in dB
is `20 log10(Xmax / x)`.

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.excursion_xmax_protection_engine --preset pa_12in_ported_45hz_unloading_saved
```

```text
pa_12in_ported_45hz_unloading_saved: warn, ported 70 L, Fb 45 Hz, 300 W
  Limits      Xmax 8 mm, Xmech 18 mm
  Unprotected 25.63 mm at 15 Hz
  Protected   7.23 mm at 63 Hz, 90.4 % of Xmax
  Controlled  7.23 mm after a trim of 0.00 dB
  Safe power  367 W for the excursion alone
  Protection  high-pass 38 Hz, order 4 (floor 33.75 Hz), limiter -1 dBFS
  DSP linter  pass
  Flags       EXCURSION_WITHIN_XMAX_SAFE, PORTED_UNLOADING_BELOW_FB_WARN, MECHANICAL_BOTTOMING_RISK_PREVENTED, PORTED_SUBSONIC_HPF_VERIFIED, CUT_ONLY_NO_BOOST_VERIFIED
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

A woofer that is overpowered gets a trim:

<!-- exit 0 -->
```sh
python3 -m garage_audio.excursion_xmax_protection_engine --preset bookshelf_6in_overpowered_cut_trimmed
```

```text
bookshelf_6in_overpowered_cut_trimmed: warn, sealed 10 L, 150 W
  Limits      Xmax 5 mm, Xmech 9 mm
  Unprotected 14.62 mm at 15 Hz
  Protected   12.22 mm at 46 Hz, 244.3 % of Xmax
  Controlled  5.00 mm after a trim of -7.76 dB
  Safe power  25 W for the excursion alone
  Protection  high-pass 30 Hz, order 2, limiter -1 dBFS
  DSP linter  pass
  Flags       EXCURSION_CEILING_CUT_APPLIED, MECHANICAL_BOTTOMING_RISK_PREVENTED, CUT_ONLY_NO_BOOST_VERIFIED
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

The configuration alone:

<!-- exit 0 -->
```sh
python3 -m garage_audio.excursion_xmax_protection_engine --preset bookshelf_6in_overpowered_cut_trimmed --emit-yaml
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
  subsonic_highpass_1:
    type: Biquad
    parameters:
      type: Highpass
      freq: 30.0
      q: 0.7071
  excursion_ceiling_cut:
    type: Gain
    parameters:
      gain: -7.7595
      inverted: false
      mute: false
  limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass_1, excursion_ceiling_cut, limiter]
```

An unsafe request gives no configuration:

<!-- exit 2 -->
```sh
python3 -m garage_audio.excursion_xmax_protection_engine --preset unsafe_subsonic_below_floor
```

```text
refused: subsonic_hpf_hz: 20 Hz is below 33.75 Hz, max(18, 0.75 x Fb) for this port
```

All presets:

<!-- exit 0 -->
```sh
python3 -m garage_audio.excursion_xmax_protection_engine --list-presets
```

```text
ported_15in_28hz_sub_hpf_protected      Ported 15 inch subwoofer tuned to 28 Hz, 500 W
pa_12in_ported_45hz_unloading_saved     Ported 12 inch PA woofer tuned to 45 Hz, 300 W
sealed_12in_sub_500w_xmax_safe          Sealed 12 inch subwoofer that stays within Xmax at 500 W
bookshelf_6in_overpowered_cut_trimmed   Sealed 6 inch bookshelf woofer on a 150 W amplifier
unsafe_exceed_xmax_override             Refused: asks to exceed Xmax
unsafe_ported_unprotected_unloading     Refused: ported woofer without a subsonic high-pass
unsafe_subsonic_below_floor             Refused: 20 Hz high-pass on a port tuned to 45 Hz
```

Your own woofer, as JSON with the whole curve:

<!-- exit 0 -->
```sh
python3 -m garage_audio.excursion_xmax_protection_engine --enclosure ported --fs 30 --qts 0.38 --vas 120 --sd 530 --xmax 10 --xmech 20 --re 5.6 --volume 80 --fb 34 --power 250 --json
```

Without arguments the four safe presets are evaluated. With `--preset`, every other option replaces a value of that preset. A new `--fb` also resets the
high-pass to the floor for that tuning, unless `--subsonic-hpf` is given. `--help` lists the options and their ranges.
Exit status 0 is a safe result, 2 a refused or invalid one.

## Presets

| Preset | Xmax / Xmech | Unprotected | High-pass | Protected | Trim | Safe power |
| --- | --- | ---: | --- | ---: | ---: | ---: |
| `ported_15in_28hz_sub_hpf_protected` | 14 / 26 mm | 30.8 mm | 24 Hz, order 4 | 11.9 mm | 0.00 dB | 694 W |
| `pa_12in_ported_45hz_unloading_saved` | 8 / 18 mm | 25.6 mm | 38 Hz, order 4 | 7.2 mm | 0.00 dB | 367 W |
| `sealed_12in_sub_500w_xmax_safe` | 18 / 28 mm | 15.1 mm | 18 Hz, order 4 | 14.4 mm | 0.00 dB | 777 W |
| `bookshelf_6in_overpowered_cut_trimmed` | 5 / 9 mm | 14.6 mm | 30 Hz, order 2 | 12.2 mm | -7.76 dB | 25 W |

`unsafe_exceed_xmax_override`, `unsafe_ported_unprotected_unloading` and `unsafe_subsonic_below_floor` are always refused.
The values are typical for such drivers and not those of a product: enter the data sheet of yours.

## The model

Air: rho = 1.204 kg/m3, c = 343 m/s. SI units, x is a peak value, s = j 2 pi f.

```text
Cms = Vas / (rho c^2 Sd^2)      Cmb = Vb / (rho c^2 Sd^2)      Cab = Vb / (rho c^2)
Mms = 1 / ((2 pi Fs)^2 Cms)     Qms = 1 / (1/Qts - 1/Qes)      Rms = sqrt(Mms / Cms) / Qms
Bl  = sqrt(2 pi Fs Mms Re / Qes)                               Vpeak = sqrt(2 P Re)

Sealed  (Mms s^2 + (Rms + Bl^2/Re) s + 1/Cms + 1/Cmb) X = Bl Vpeak / Re

Ported  p = (Sd X - Up) / Cab                                  Up = volume displaced by the port
        (Map s^2 + Rap s) Up = p                               Map = 1 / ((2 pi Fb)^2 Cab)
        (Mms s^2 + (Rms + Bl^2/Re) s + 1/Cms) X + Sd p = Bl Vpeak / Re
        Rap = 2 pi Fb Map / Qb, with a port loss of Qb = 7

High-pass  |H| = (f/fc)^n / sqrt(1 + (f/fc)^2n)
```

If Qes is not given, 1.1 x Qts is assumed.

What it leaves out:

- It is a small-signal model. Near Xmax the suspension stiffens and Bl falls, a hot coil takes less power, and voice coil inductance is ignored.
- Full scale is taken as the entered power into Re, and the limiter threshold is not credited. An amplifier that gives more, or EQ after this
  configuration, moves the cone further.
- The curve has 1 Hz steps from 15 to 120 Hz. Nothing is claimed outside that band.

## Flags

| Flag | Meaning |
| --- | --- |
| `EXCURSION_WITHIN_XMAX_SAFE` | With the high-pass alone the cone stays within Xmax |
| `PORTED_UNLOADING_BELOW_FB_WARN` | Without the high-pass it would pass Xmax below Fb |
| `EXCURSION_CEILING_CUT_APPLIED` | A trim below 0 dB was needed |
| `MECHANICAL_BOTTOMING_RISK_PREVENTED` | Without protection it would reach Xmech |
| `PORTED_SUBSONIC_HPF_VERIFIED` | The high-pass of the ported box is at or above its floor |
| `CUT_ONLY_NO_BOOST_VERIFIED` | Nothing in the configuration boosts |

The verdict is `warn` with the second or third flag, otherwise `pass`. Both have a safe configuration.

## Safety bounds

Values outside these are refused with exit status 2, never clamped:

- Gain is cut-only: 0 dB or less.
- The limiter is the last filter, with a threshold in [-12.0, -0.1] dBFS.
- A ported box needs `fb_hz` and has a high-pass at max(18 Hz, 0.75 x Fb) or above. That floor is also the default.
- A sealed box has a high-pass from 10 to 60 Hz, 18 Hz by default.
- The high-pass has order 2 or 4. Xmech is at least Xmax, and Qes more than Qts.
- `--allow-exceed-xmax`, `--allow-unprotected-ported-unloading` and `--allow-positive-bass-boost` exist only to be refused.

The capture and playback devices in the configuration are placeholders. See also the [port velocity advisor](port-velocity-advisor.md) and the
[thermal compression advisor](thermal-compression-advisor.md): a woofer within Xmax can still overload its port or its coil.
