# Speaker toe-in and dispersion engine

In a workshop nobody sits still. You stand at the workbench on the left, then at the car bay on the right, and in both
places one speaker is much nearer than the other. This engine calculates how far left and right drift apart on that walk,
which toe-in keeps them together, and whether the woofer suits the tweeter. It writes a CamillaDSP configuration that
**only cuts**.

The code is `garage_audio/speaker_toe_in_dispersion_engine.py`, with the Python standard library only. It is read-only: it
plays nothing, opens no audio device and applies no setting. The results are estimates from the numbers you type in.

## Why the stereo image collapses

With both speakers straight ahead, a step toward the workbench hurts twice. The left speaker is nearer, so it is louder.
You are also on its axis and far off the axis of the right one, so the right one loses treble. Here that adds up to more
than 11 dB:

```sh
python3 -m garage_audio.speaker_toe_in_dispersion_engine --preset straight_ahead_0deg_stereo_collapse_warn
```

```text
straight_ahead_0deg_stereo_collapse_warn: warn
  Toe-in 0 deg, beamwidth 90 deg, spacing 3 m, distance 2.5 m, walk +/-1.5 m
  Spot            d_L m  d_R m  off_L  off_R  lvl_L  lvl_R  L/R dB  louder  delta ms
  left_workbench   2.50   3.91    0.0   50.2   -8.0  -19.3   11.34  left        4.10
  center           2.92   2.92   31.0   31.0  -12.1  -12.1    0.00  equal       0.00
  right_car_bay    3.91   2.50   50.2    0.0  -19.3   -8.0   11.34  right       4.10
  Worst off-center imbalance 11.34 dB, straight ahead 11.34 dB
  Recommended toe-in 38 deg: worst imbalance 0.04 dB, center rolloff 0.15 dB
  Woofer ka 2.14 at 1800 Hz, ka = 1 at 840 Hz
  Glare trim: none
  High-pass 20 Hz, limiter -1 dBFS
  OFF_CENTER_STEREO_COLLAPSE_WARN: Off center, one speaker is more than 4.5 dB louder: the stereo image collapses.
  NO_POSITIVE_OFF_AXIS_BOOST_VERIFIED: No filter of the configuration has a gain above 0 dB.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied. An estimate, not a measurement.
```

`off_L` and `off_R` are the angles to the axes of the speakers. `lvl_L` and `lvl_R` are relative to one speaker on its axis
at 1 m.

## Cross the axes in front of you

Turn both speakers so far inward that their axes cross in front of the center seat. At the bench you are now off the axis of
the near speaker and close to the axis of the far one. The near speaker wins by distance, the far one by its aim, and the
two nearly cancel:

```sh
python3 -m garage_audio.speaker_toe_in_dispersion_engine --preset cross_axis_45deg_time_intensity_workshop
```

```text
cross_axis_45deg_time_intensity_workshop: pass
  Toe-in 45 deg, beamwidth 90 deg, spacing 3 m, distance 2.5 m, walk +/-1.5 m
  Spot            d_L m  d_R m  off_L  off_R  lvl_L  lvl_R  L/R dB  louder  delta ms
  left_workbench   2.50   3.91   45.0    5.2  -14.0  -11.9    2.05  right       4.10
  center           2.92   2.92   14.0   14.0   -9.9   -9.9    0.00  equal       0.00
  right_car_bay    3.91   2.50    5.2   45.0  -11.9  -14.0    2.05  left        4.10
  Worst off-center imbalance 2.05 dB, straight ahead 11.34 dB
  Recommended toe-in 38 deg: worst imbalance 0.04 dB, center rolloff 0.15 dB
  Woofer ka 2.14 at 1800 Hz, ka = 1 at 840 Hz
  Glare trim: none
  High-pass 20 Hz, limiter -1 dBFS
  WORKSHOP_COVERAGE_UNIFORM: Left and right stay within 3 dB from the workbench to the car bay.
  TIME_INTENSITY_TRADING_ACTIVE: This toe-in improves the worst off-center balance by 1 dB or more over 0 degrees.
  NO_POSITIVE_OFF_AXIS_BOOST_VERIFIED: No filter of the configuration has a gain above 0 dB.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied. An estimate, not a measurement.
```

This is called time-intensity trading: more level from the far speaker works against the earlier sound of the near one.

- **It needs wide, even dispersion.** The trade works along the side of the pattern, so that has to fall off smoothly.
- **More is not always better.** At 45 degrees the far speaker is already 2 dB louder. The solver prefers 38.
- **It balances levels, not arrival times.** `delta ms` is the same in both reports. Beyond about 1 ms the ear tends to
  place a sound at the speaker that is heard first. So expect both speakers to stay audible across the walk, and not a
  sharp center image at the bench.

The solver tries 0 to 55 degrees in steps of 1. It takes the angle with the smallest worst off-center imbalance, as long as
the center loses no more than 3 dB. In a very wide and shallow room with narrow speakers there may be no such angle, and it
says so.

## Match the woofer to the waveguide

A cone beams when it is large compared to the wavelength. The measure is ka, its circumference in wavelengths:

- ka = 2π × crossover / 343 × radius in metres
- ka = 1 at 343 / (π × diameter in metres)

Above ka = 2.2 the woofer is already narrow where a wide tweeter takes over. Off the axis there is then a hole below the
crossover and too much above it, and no toe-in or EQ fixes that at all seats:

```sh
python3 -m garage_audio.speaker_toe_in_dispersion_engine --preset large_10in_woofer_beaming_mismatch_warn
```

```text
large_10in_woofer_beaming_mismatch_warn: warn
  Toe-in 45 deg, beamwidth 90 deg, spacing 3 m, distance 2.5 m, walk +/-1.5 m
  Spot            d_L m  d_R m  off_L  off_R  lvl_L  lvl_R  L/R dB  louder  delta ms
  left_workbench   2.50   3.91   45.0    5.2  -14.0  -11.9    2.05  right       4.10
  center           2.92   2.92   14.0   14.0   -9.9   -9.9    0.00  equal       0.00
  right_car_bay    3.91   2.50    5.2   45.0  -11.9  -14.0    2.05  left        4.10
  Worst off-center imbalance 2.05 dB, straight ahead 11.34 dB
  Recommended toe-in 38 deg: worst imbalance 0.04 dB, center rolloff 0.15 dB
  Woofer ka 5.82 at 2500 Hz, ka = 1 at 430 Hz
  Glare trim: none
  High-pass 20 Hz, limiter -1 dBFS
  WORKSHOP_COVERAGE_UNIFORM: Left and right stay within 3 dB from the workbench to the car bay.
  TIME_INTENSITY_TRADING_ACTIVE: This toe-in improves the worst off-center balance by 1 dB or more over 0 degrees.
  WOOFER_BEAMING_DIRECTIVITY_MISMATCH_WARN: The woofer beams at the crossover (ka above 2.2). Cross lower if the tweeter allows it, or use a smaller woofer.
  NO_POSITIVE_OFF_AXIS_BOOST_VERIFIED: No filter of the configuration has a gain above 0 dB.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied. An estimate, not a measurement.
```

Use a smaller woofer, a waveguide that is as narrow as the woofer at the crossover, or a lower crossover. Only go lower if
the tweeter is rated for it. **800 Hz is a hard floor here and not a recommendation**: most 1-inch domes need much more.

## Why treble is never boosted

Lost treble off the axis invites a boost. The filter cannot aim, though: it lifts the axis as much as the side, so the
center gets harsh, and 6 dB more takes four times the power from the tweeter. Turn the speaker instead. The request is
refused:

```sh
python3 -m garage_audio.speaker_toe_in_dispersion_engine --preset unsafe_boost_off_axis_treble
```

```text
error: boost_off_axis_treble: boosting is never allowed. It overheats the tweeter and makes the axis harsh. Turn the speakers instead.
```

The opposite is allowed. If a narrow speaker (70 degrees or less) points at the center seat within 5 degrees, a high shelf
takes away 1 to 3 dB of glare:

```sh
python3 -m garage_audio.speaker_toe_in_dispersion_engine --preset narrow_60deg_horn_on_axis_trimmed --emit-yaml
```

```text
# Cut-only toe-in configuration: narrow_60deg_horn_on_axis_trimmed
# Outputs: 0 left, 1 right, full range into the crossover of the speaker.
# Replace both device names, and set the format and channel counts of your interface.
# Never boost, and never remove the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  subsonic_highpass: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 20.0, "order": 4}}
  glare_trim: {"type": "Biquad", "parameters": {"type": "Highshelf", "freq": 4298.4, "q": 0.7071, "gain": -1.5}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["subsonic_highpass", "glare_trim", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["subsonic_highpass", "glare_trim", "limiter"]}
```

`dsp_linter` checks every configuration before it is printed. One violation or warning is enough to refuse it. The output is
full range, for a speaker with its own passive crossover. The crossover frequency is only judged, never set. **Do not
connect a bare tweeter to it.**

## Use your own numbers

Measure the spacing between the speakers, the distance from their line to where you stand, and how far you walk to each side.
Options replace the values of a preset, or the defaults:

```sh
python3 -m garage_audio.speaker_toe_in_dispersion_engine --spacing 4 --distance 3 --lateral-walk 1.8 --toe-in 40 --waveguide 100
python3 -m garage_audio.speaker_toe_in_dispersion_engine --enclosure ported --fb 35 --json
```

```sh
python3 -m garage_audio.speaker_toe_in_dispersion_engine --list-presets
```

```text
cross_axis_45deg_time_intensity_workshop   Wide 90 degree speakers crossed in front of the center.
straight_ahead_0deg_stereo_collapse_warn   The same speakers straight ahead: the image collapses at the bench.
narrow_60deg_horn_on_axis_trimmed          Narrow 60 degree horns aimed at the center seat.
large_10in_woofer_beaming_mismatch_warn    A 10-inch woofer crossed too high into a 1-inch dome.
ported_35hz_cross_axis_two_car_garage      Ported speakers, tuned to 35 Hz, across a two-car garage.
unsafe_boost_off_axis_treble               UNSAFE, always refused: asks to boost the treble off the axis.
unsafe_500hz_crossover_tweeter_risk        UNSAFE, always refused: a 500 Hz crossover can destroy the tweeter.
```

| Option | Meaning | Allowed | Default |
|---|---|---|---|
| `--spacing` | Between the centers of the speakers | 1 to 12 m | 3 |
| `--distance` | From the speaker line to the listening row | 1 to 12 m | 2.5 |
| `--lateral-walk` | From the center to the bench and to the car bay | 0 to 6 m | 1.5 |
| `--toe-in` | Inward turn of both speakers | 0 to 60 degrees | 0 |
| `--waveguide` | Horizontal -6 dB beamwidth | 30 to 160 degrees | 90 |
| `--tweeter-diameter` | Sets the corner of the glare trim | 12 to 75 mm | 25.4 |
| `--woofer-diameter` | For ka | 75 to 380 mm | 165 |
| `--crossover` | Crossover of the speaker | 800 to 5000 Hz | 1800 |
| `--limiter` | Limiter at the end of both outputs | -12 to -0.1 dBFS | -1 |
| `--enclosure` | `sealed` or `ported` | | `sealed` |
| `--fb` | Port tuning, required for `ported` only | 10 to 120 Hz | |
| `--sub-hpf` | Subsonic high-pass | 18 to 120 Hz; ported: at least 0.75 × tuning | 20; ported: the floor |
| `--shelf-q` | Q of the glare trim | above 0.1, up to 0.7071 | 0.7071 |

`--json`, `--emit-yaml` and `--list-presets` exclude each other. Exit status: **0** for an analysis, also one with warnings;
**2** for everything that is refused or invalid. A refusal prints a reason and never a configuration.

## Flags

| Flag | Meaning |
|---|---|
| `WORKSHOP_COVERAGE_UNIFORM` | Worst off-center imbalance of 3 dB or less |
| `TIME_INTENSITY_TRADING_ACTIVE` | This toe-in is at least 1 dB better off center than 0 degrees |
| `OFF_CENTER_STEREO_COLLAPSE_WARN` | Worst off-center imbalance above 4.5 dB |
| `WOOFER_BEAMING_DIRECTIVITY_MISMATCH_WARN` | ka of the woofer above 2.2 at the crossover |
| `ON_AXIS_BRIGHTNESS_TRIMMED` | The cut-only high shelf is in the configuration |
| `NO_POSITIVE_OFF_AXIS_BOOST_VERIFIED` | No filter has a gain above 0 dB. On every result |

## Limitations

The loss off the axis is one number per angle: -6 dB × (angle / half the beamwidth)², which levels out below -18 dB and never
passes -24 dB. Real speakers narrow with frequency, and the bass hardly narrows at all. Reflections, height and cars in the
way are not included. The exact formulas are at the top of the module.

Turn the volume down before you load a configuration, replace the device names, and raise the volume slowly. Then walk
from the bench to the car bay with a mono voice recording and correct the angle by ear.

## Related pages

- [Coverage advisor](coverage-advisor.md): aim, tilt and reverberation in a whole room
- [Imaging advisor](imaging-advisor.md): early reflections and stereo symmetry at one seat
- [Multi-mic spatial averaging](multi-mic-spatial-averaging-engine.md): measure several spots and cut what they share
