# Subwoofer excursion protection guide

Below its tuning, a ported subwoofer loses the air spring that holds its cone. One deep synth note or a dropped microphone
can then drive the cone into its mechanical stop, at a power far below the rating. This engine calculates how far the cone
moves, how fast the air in the port gets and how much power is safe, answers with PASS, WARN or FAIL, and writes a
CamillaDSP configuration with the protection in it.

The code is `garage_audio/subwoofer_excursion_protection_engine.py`. It needs Python 3 and nothing else. It is read-only: it
opens no audio device and no network connection, plays nothing and changes no setting. It calculates from the values you
type in and measures nothing.

## Quick start

Run these from the top folder of the repository:

```sh
python3 -m garage_audio.subwoofer_excursion_protection_engine presets
python3 -m garage_audio.subwoofer_excursion_protection_engine analyze --preset 12in-ported-shop
python3 -m garage_audio.subwoofer_excursion_protection_engine sweep --preset 12in-ported-shop
python3 -m garage_audio.subwoofer_excursion_protection_engine dsp-config --preset 12in-ported-shop
python3 -m garage_audio.subwoofer_excursion_protection_engine thresholds
```

| Command | Question it answers |
|---|---|
| `analyze` | Is this subwoofer safe with this amplifier and this protection? |
| `sweep` | What happens at each frequency from 10 to 120 Hz? |
| `dsp-config` | What is the CamillaDSP configuration for it? |
| `presets` | Which examples are there? |
| `thresholds` | Which limits are used? |

`analyze`, `sweep` and `dsp-config` take `--preset NAME`, `--all` or `--input FILE`, and an option for every field, which
replaces the value of the preset. `--json` prints JSON. The exit status is 0 for PASS and WARN, 1 for FAIL, and 2 for
values that are invalid or refused as unsafe.

## The garage presets

```console
$ python3 -m garage_audio.subwoofer_excursion_protection_engine presets
PASS  10in-sealed-compact-garage        10 inch driver in a small sealed box under the bench.
PASS  12in-ported-shop                  12 inch ported shop subwoofer with a generous port.
PASS  15in-ported-high-output           15 inch ported subwoofer for a big garage, with a low shelf cut.
PASS  12in-passive-radiator             12 inch driver with a 15 inch passive radiator: no port noise.
WARN  12in-ported-small-port-warn       The shop subwoofer with a narrow slot port of 60 cm^2, which chuffs.
FAIL  unsafe-ported-hpf-below-floor     Subsonic high-pass at 15 Hz, below the floor. It is refused.
FAIL  unsafe-ported-hpf-disabled        Ported box with the subsonic high-pass off. It is refused.
FAIL  unsafe-positive-eq                Bass boost of +6 dB at 30 Hz. It is refused.
FAIL  unsafe-shelf-q                    Low shelf with a Q of 1.2, which overshoots. It is refused.
FAIL  unsafe-limiter                    Limiter at 0 dBFS, which protects nothing. It is refused.
```

Exit status: `0`

The drivers are typical ones of their size, not products. The last five show what is refused.

## Why a ported box unloads

At the tuning Fb the air in the port resonates. It moves a lot, the pressure in the box is high, and the cone hardly moves:
this is the dip in the table below. Below Fb the port turns into a hole. The air that the cone pushes in goes straight out
again, the box has no spring left, and only the suspension of the driver holds the cone. A passive radiator does the same.
A sealed box never unloads: its excursion levels off at the bottom.

```console
$ python3 -m garage_audio.subwoofer_excursion_protection_engine sweep --preset 12in-ported-shop
Subwoofer: PASS (12in-ported-shop)
  Enclosure    ported, 85 L, tuned to 27 Hz, port 200 cm^2
  Driver       Sd 480 cm^2, Xmax 14 mm, Xmech 22 mm, 300 W
  Drive        0 dBFS, amplifier 250 W at 0 dBFS
  Protection   high-pass 24 Hz order 4 (floor 18.9 Hz), limiter -2 dBFS
     Hz  no HPF mm  HPF mm  headroom dB  port m/s   Mach  safe W  limited by
   10.0       35.7     1.2         21.3       0.2  0.001      31  xmax
   12.6       30.5     2.6         14.7       0.6  0.002      42  xmax
   15.9       23.7     5.0          8.9       1.8  0.005      69  xmax
   20.0       15.2     7.4          5.5       4.8  0.014     168  xmax
   24.0        7.2     5.7          7.7       8.5  0.025     300  rated_power
   25.2        5.2     4.5          9.8       9.3  0.027     300  rated_power
   27.0        3.7     3.5         12.1       9.9  0.029     300  rated_power
   31.7        7.8     7.7          5.2       8.8  0.026     300  rated_power
   40.0       10.3    10.3          2.7       5.1  0.015     300  rated_power
   50.4        8.3     8.3          4.5       2.5  0.007     300  rated_power
   63.5        5.8     5.8          7.6       1.2  0.004     300  rated_power
   80.0        3.9     3.9         11.1       0.6  0.002     300  rated_power
  100.8        2.6     2.6         14.8       0.3  0.001     300  rated_power
  120.0        1.8     1.8         17.6       0.2  0.001     300  rated_power
The headroom is to Xmax with the high-pass. Safe W is a sine at the driver.
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

Read the column `no HPF mm`: at 27 Hz the cone moves 3.7 mm, and at 10 Hz 35.7 mm, which is far beyond the Xmech of 22 mm.
With the high-pass it is 1.2 mm. `safe W` is the highest power of a sine at the driver that keeps the cone within Xmax and
the driver within its rating: 31 W at 10 Hz for a driver that is rated 300 W. It does not count port noise.

The sealed box, for comparison, is nearly flat at the bottom:

```console
$ python3 -m garage_audio.subwoofer_excursion_protection_engine sweep --preset 10in-sealed-compact-garage --points-per-octave 2
Subwoofer: PASS (10in-sealed-compact-garage)
  Enclosure    sealed, 28 L, Fc 45.2 Hz, Qtc 0.73
  Driver       Sd 330 cm^2, Xmax 13 mm, Xmech 20 mm, 250 W
  Drive        0 dBFS, amplifier 150 W at 0 dBFS
  Protection   high-pass 18 Hz order 2, limiter -1.5 dBFS
     Hz  no HPF mm  HPF mm  headroom dB  safe W  limited by
   10.0       11.2     3.6         11.2     173  xmax
   14.1       11.2     6.3          6.2     174  xmax
   18.0       11.1     8.5          3.7     175  xmax
   20.0       11.1     9.3          2.9     177  xmax
   28.3       10.6    10.3          2.1     193  xmax
   40.0        9.0     9.0          3.2     250  rated_power
   56.6        6.2     6.2          6.5     250  rated_power
   80.0        3.5     3.5         11.5     250  rated_power
  113.1        1.8     1.8         17.3     250  rated_power
  120.0        1.6     1.6         18.3     250  rated_power
The headroom is to Xmax with the high-pass. Safe W is a sine at the driver.
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

## Port noise

The highest air speed is near the tuning. From Mach 0.05 (17 m/s) noise can start, from Mach 0.08 (27 m/s) the port chuffs,
and from Mach 0.10 (34 m/s) it compresses, which is a FAIL.

```console
$ python3 -m garage_audio.subwoofer_excursion_protection_engine analyze --preset 12in-ported-small-port-warn
Subwoofer: WARN (12in-ported-small-port-warn)
  Enclosure    ported, 85 L, tuned to 27 Hz, port 60 cm^2
  Driver       Sd 480 cm^2, Xmax 14 mm, Xmech 22 mm, 300 W
  Drive        0 dBFS, amplifier 200 W at 0 dBFS
  Protection   high-pass 24 Hz order 4 (floor 18.9 Hz), limiter -2 dBFS
  Unprotected  31.9 mm at 10.0 Hz, headroom -7.2 dB to Xmax, -3.2 dB to Xmech
  Protected    9.2 mm at 38.6 Hz, headroom 3.6 dB to Xmax, 7.5 dB to Xmech
  Amplifier    at most 377 W at 0 dBFS with this protection
Checks:
  [PASS] cone_excursion: The cone moves 9.2 mm one-way at 38.6 Hz, 65.9 % of Xmax (14 mm).
  [PASS] mechanical_limit: The cone stays 7.5 dB below Xmech (22 mm).
  [WARN] port_velocity: The air in the port reaches 29.5 m/s (Mach 0.086) at 27.5 Hz, and the port chuffs.
  [PASS] rated_power: The driver gets up to 159.0 W, 53.0 % of the rated 300 W.
  [PASS] driver_parameters: The sensitivity of 88 dB is 0.5 dB below the one that Fs, Vas and Qts imply.
Recommendations:
  - Use at least 104 cm^2 of port, made longer for the same tuning, or less power.
Assumed: drive_dbfs, eq_freq_hz, eq_q, eq_gain_db, shelf_freq_hz, shelf_gain_db, shelf_q, subsonic_hpf_order, output_channels, sample_rate_hz, sample_format
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

A larger port must also be longer for the same tuning. A passive radiator has no port noise, but its own excursion limit,
which the engine checks as `radiator_excursion`.

## Safety bounds

These are refused with exit status 2 and a message. The engine never moves a value to a safe one by itself.

| Setting | Field | Allowed |
|---|---|---|
| Subsonic high-pass, ported and passive radiator | `subsonic_hpf_hz` | Mandatory, at least the higher of 18 Hz and 0.7 Fb, at most 80 Hz |
| Subsonic high-pass, sealed | `subsonic_hpf_hz` | 10 to 80 Hz, or 0 for none |
| EQ gain | `eq_gain_db` | -40 to 0 dB, cuts only |
| Shelf gain | `shelf_gain_db` | -40 to 0 dB, cuts only |
| Shelf Q | `shelf_q` | 0.1 to 0.7071, so that it does not overshoot |
| Limiter | `limiter_dbfs` | -12 to -0.1 dBFS, mandatory |

```console
$ python3 -m garage_audio.subwoofer_excursion_protection_engine analyze --preset 12in-ported-shop --subsonic-hpf-hz 15
error: subsonic_hpf_hz: 15 Hz is refused, as it is below the floor of 18.9 Hz, the higher of 18 Hz and 0.7 of the tuning of 27 Hz
```

Exit status: `2`

```console
$ python3 -m garage_audio.subwoofer_excursion_protection_engine analyze --preset unsafe-positive-eq
error: eq_gain_db: must be a finite number from -40 to 0 dB; the EQ only cuts, as a boost multiplies the excursion
```

Exit status: `2`

The floor is the lowest corner that is accepted, not a recommendation. A corner nearer to Fb, such as the 24 Hz of the shop
preset, holds the cone better. `analyze` shows whether yours is enough.

The verdicts for values that are accepted:

| Check | WARN | FAIL |
|---|---|---|
| Cone and radiator excursion | From 80 % of Xmax | Above Xmax |
| Mechanical limit | Less than 3 dB below Xmech | Above Xmech |
| Port velocity | From Mach 0.05 and 0.08 | From Mach 0.10 |
| Power | From 80 % of the rating | Above the rating |
| Driver parameters | Sensitivity more than 3 dB from what Fs, Vas and Qts imply | |

## Your own subwoofer

Take the values from the data sheet of the driver and write them to a file:

```json
{
  "label": "my bench sub", "enclosure": "ported",
  "driver_diameter_in": 12, "xmax_mm": 14, "xmech_mm": 22,
  "fs_hz": 24, "qts": 0.38, "vas_liters": 120,
  "enclosure_volume_liters": 85, "port_tuning_hz": 27, "port_area_cm2": 200,
  "rated_rms_watts": 300, "sensitivity_db_1w1m": 88, "nominal_impedance_ohm": 4,
  "amp_power_watts": 200, "subsonic_hpf_hz": 24, "limiter_dbfs": -2
}
```

Then run `analyze --input my-sub.json`. Several go into one file as `{"runs": [{...}, {...}]}`.

* **Xmax and Xmech** are one-way. Halve a peak-to-peak value.
* **Sensitivity** is for 1 W. For a value at 2.83 V, subtract 3 dB for a 4 ohm driver and 6 dB for a 2 ohm one.
* **`amp_power_watts`** is what the amplifier gives into the driver at 0 dBFS. Without it, the rated power is assumed.
* **`sd_cm2`** is better than `driver_diameter_in`, from which it is estimated.
* **`radiator_fs_hz`** is the free-air resonance of a passive radiator with its added mass. Without it 0 Hz is assumed,
  the worst case for the cone.

An amplifier that is too large fails, and the message says what would pass:

```console
$ python3 -m garage_audio.subwoofer_excursion_protection_engine analyze --preset 12in-ported-shop --amp-power-watts 800
Subwoofer: FAIL (12in-ported-shop)
  Enclosure    ported, 85 L, tuned to 27 Hz, port 200 cm^2
  Driver       Sd 480 cm^2, Xmax 14 mm, Xmech 22 mm, 300 W
  Drive        0 dBFS, amplifier 800 W at 0 dBFS
  Protection   high-pass 24 Hz order 4 (floor 18.9 Hz), limiter -2 dBFS
  Unprotected  63.8 mm at 10.0 Hz, headroom -13.2 dB to Xmax, -9.3 dB to Xmech
  Protected    18.4 mm at 38.6 Hz, headroom -2.4 dB to Xmax, 1.5 dB to Xmech
  Amplifier    at most 377 W at 0 dBFS with this protection
Checks:
  [FAIL] cone_excursion: The cone moves 18.4 mm one-way at 38.6 Hz, 131.8 % of Xmax (14 mm).
  [WARN] mechanical_limit: The cone stays 1.5 dB below Xmech (22 mm).
  [WARN] port_velocity: The air in the port reaches 17.7 m/s (Mach 0.052) at 27.5 Hz, where noise can start.
  [FAIL] rated_power: The driver gets up to 635.9 W, 212.0 % of the rated 300 W.
  [PASS] driver_parameters: The sensitivity of 88 dB is 0.5 dB below the one that Fs, Vas and Qts imply.
Recommendations:
  - Limit the amplifier to 294 W at 0 dBFS, lower the limiter, or raise the subsonic high-pass.
  - Turn down now: at Xmech the coil hits the back plate or the suspension tears.
  - Use at least 207 cm^2 of port, made longer for the same tuning, or less power.
  - Lower the limiter or use less amplifier power.
Assumed: drive_dbfs, eq_freq_hz, eq_q, eq_gain_db, shelf_freq_hz, shelf_gain_db, shelf_q, subsonic_hpf_order, output_channels, sample_rate_hz, sample_format
Read-only: nothing was changed and no sound was played.
```

Exit status: `1`

## Emit the configuration

```console
$ python3 -m garage_audio.subwoofer_excursion_protection_engine dsp-config --preset 15in-ported-high-output
# Subwoofer: PASS (15in-ported-high-output)
#   Enclosure    ported, 180 L, tuned to 25 Hz, port 450 cm^2
#   Driver       Sd 820 cm^2, Xmax 16 mm, Xmech 26 mm, 600 W
#   Drive        0 dBFS, amplifier 500 W at 0 dBFS
#   Protection   high-pass 22 Hz order 4 (floor 18.0 Hz), shelf -2 dB at 40 Hz, limiter -2 dBFS
# The DSP linter passes this configuration without violations and warnings.
# There is no crossover in it: set the low-pass of the subwoofer in the amplifier or before this.
# It protects only while the amplifier gives at most 500 W at 0 dBFS.
# Set the device names and check with camilladsp --check before use.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:Loopback,1"
    format: S32_LE
  playback:
    type: Alsa
    channels: 1
    device: "hw:0"
    format: S32_LE
filters:
  subsonic_highpass:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 22.0
      order: 4
  low_shelf_cut:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 40.0
      gain: -2.0
      q: 0.7071
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -2.0
      soft_clip: false
mixers:
  to_subwoofer:
    channels:
      in: 2
      out: 1
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: -6.0206
          - channel: 1
            gain: -6.0206
pipeline:
  - type: Mixer
    name: to_subwoofer
  - type: Filter
    channels: [0]
    names: [subsonic_highpass, low_shelf_cut, output_limiter]
```

Exit status: `0`

```sh
python3 -m garage_audio.subwoofer_excursion_protection_engine dsp-config --preset 12in-ported-shop > sub.yml
camilladsp --check sub.yml
```

Both inputs are mixed at -6.02 dB each, so that the sum cannot exceed 0 dB. `--output-channels 2` gives two outputs with the
same signal. The Limiter is the last step of every output. The engine checks the configuration with the
[DSP linter](../garage_audio/dsp_linter.py), and there is none for a FAIL. Set the device names to yours, and add the
crossover low-pass, which is not in it. Start at a low volume.

## What the model does not know

* It is a small-signal model. Near Xmax the suspension gets stiffer and the motor weaker, so real excursion differs.
* All losses of the box are one value, Q = 7 at the tuning. Compression in the port at high power is not modelled.
* The judgement is for a full-level sine at the worst frequency. Music is easier on the driver.
* A limiter that clips lets a fundamental through that is up to 2.1 dB above its ceiling. This is counted.
* Room gain and the heat of the voice coil over time are not counted.
* The protection works only in the DSP. A source that is connected past it has none.

See also [`driver_excursion_advisor.py`](../garage_audio/driver_excursion_advisor.py), which judges any driver for a target
level instead of a box model.

## Test

```sh
python3 scripts/run-synthetic-tests subwoofer_excursion_protection_engine.py
```
