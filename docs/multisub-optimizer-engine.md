# Multi-subwoofer spatial bass optimizer engine

One sub gives you thunder at the workbench and nothing at the lift. This engine takes the size of your room and the places of 2 to 4 subs, and
finds the delay, polarity and trim of each sub that make the bass from 20 to 120 Hz as alike as it can at 1 to 16 seats. Then it writes the
CamillaDSP configuration for them, and has it checked by the [DSP linter](dsp-linter.md). No measurement, no account and no package to
install: the code is `garage_audio/multisub_optimizer_engine.py`, standard library only.

**It only cuts, and it never boosts.** Settings that break a [safety rule](#hard-safety-bounds) are a `FAIL` with exit status 1, and get no
configuration.

It is read-only: it plays nothing, writes no file, opens no device and applies nothing. Every report is marked `"applied": false` and
`"live_sound_changed": false`. **It is a calculation for an ideal room, not a measurement.** Read the [model limits](#model-limits) too.

## Run in 10 seconds

From the root of the checkout:

```sh
python3 -m garage_audio.multisub_optimizer_engine optimize --preset dual_front_corners; echo "exit $?"
```

```text
dual_front_corners: PASS
                               before      after
  Between seats, std dB          5.67       4.52
  Mean, peak to peak dB         18.45      14.23
  Worst null, dB below          26.91      18.39
  Uniformity, 0 to 100          39.16      48.97
  Mean level, dB                 4.51       5.73
  Optimized settings:
    front_left              2.85 ms  normal      -2.25 dB
    front_right             0.00 ms  normal      +0.00 dB
  Seats:                   mean dB   peak at Hz   null dB below   at Hz
    workbench                 6.0         28.0            18.3    84.0
    lift_bay                  7.0         84.0             9.9   120.0
    tool_chest                5.0         28.0             8.0   118.0
    seating_left              5.5         28.0            18.4    48.0
    seating_right             3.0         28.0            11.9    72.0
    parts_shelf               7.8         30.0             9.7    80.0
  Checks:
    [PASS] delay: Every delay is from 0 to 20 ms.
    [PASS] cut_only: Every trim and EQ gain is a cut or 0 dB.
    [PASS] subsonic_highpass: No sub is ported.
    [PASS] limiter: The limiter ceiling is from -12 to -0.1 dBFS.
    [PASS] play_cap: The play time is at most 240 min.
    [PASS] dsp_linter: The configuration has no violation in dsp_linter.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
exit 0
```

Two subs in the front corners, six seats, and no new hardware: the seats differ less, the deepest null is 8.5 dB shallower, and the mean level
is even 1.2 dB higher. Only one sub is delayed and turned down.

**Now do it for your garage:** measure the room and the places of your subs with a tape, [put them into a file](#your-own-garage), and run
the same command with `--input`.

### How to read it

| Line | Field in JSON | Meaning | Better |
|---|---|---|---|
| Between seats, std | `spatial_std_db` | Standard deviation between the seats, averaged over the frequencies | Lower |
| Mean, peak to peak | `mean_peak_to_peak_db` | Highest minus lowest point of the average response of all seats | Lower |
| Worst null | `worst_seat_null_db` | How far the deepest point of any seat is below the mean level | Lower |
| Uniformity | `bass_uniformity_score` | The three together, [0 to 100](#score) | Higher |
| Mean level | `mean_level_db` | 0 dB is one sub in the free field at 1 m | Close to `before` |

`before` is the array without any delay, trim or inverted polarity, whatever the setup states.

## Which tool to use

| You have | Use |
|---|---|
| Room and places only, or you are still deciding where to put the subs | This engine |
| Measured responses of each sub at each seat | The [multi-subwoofer optimizer](multisub-optimizer.md), `garage-audio multisub`. It also calculates shared EQ cuts |
| No second sub yet | [Room modes, boundary nulls and placement](room-acoustics.md) |
| Subs that are aligned, but not with the main speakers | The [phase advisor](phase-advisor.md) |

The two optimizers have different limits: delays go up to 20 ms here and up to 25 ms there. [Add a second subwoofer](guides/multi-sub-walkthrough.md)
leads through the whole project, from the place to the check by measurement.

## Use cases

### An asymmetric garage shop with two subs

7.6 x 4.2 x 2.8 m, one sub in a front corner and one beside the back door, because that is where there was room. The five seats are the
workbench, the lift bay, the tool chest, the seating area and the doorway.

```sh
python3 -m garage_audio.multisub_optimizer_engine optimize --preset asymmetric_garage_two_sub; echo "exit $?"
```

```text
asymmetric_garage_two_sub: PASS
                               before      after
  Between seats, std dB          6.35       5.29
  Mean, peak to peak dB         21.23      20.42
  Worst null, dB below          37.56      17.43
  Uniformity, 0 to 100          32.89      43.47
  Mean level, dB                 3.22       4.83
  Optimized settings:
    front_corner           11.05 ms  normal      +0.00 dB
    back_door               0.00 ms  inverted    -1.50 dB
  Seats:                   mean dB   peak at Hz   null dB below   at Hz
    workbench                 2.5         22.0            16.7    96.0
    lift_bay                  3.0         44.0            17.4    60.0
    tool_chest                6.1         22.0            11.1    30.0
    seating_area              5.5         46.0            15.9   114.0
    doorway                   7.0         22.0            16.4   108.0
  Checks:
    [PASS] delay: Every delay is from 0 to 20 ms.
    [PASS] cut_only: Every trim and EQ gain is a cut or 0 dB.
    [PASS] subsonic_highpass: No sub is ported.
    [PASS] limiter: The limiter ceiling is from -12 to -0.1 dBFS.
    [PASS] play_cap: The play time is at most 240 min.
    [PASS] dsp_linter: The configuration has no violation in dsp_linter.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
exit 0
```

- **The worst null rises by 20 dB**, from 37.6 to 17.4 dB below the mean level. That is a bass note that was missing at one place.
- **The mean level rises by 1.6 dB**, although one sub is turned down: the two no longer work against each other.
- **The seats still differ by 5.3 dB.** Two subs in unlike places can do only so much. The average response also stays uneven, at 20.4 dB peak
  to peak. Shared EQ cuts can lower its peaks, but no EQ changes the difference between seats.

### Four subs in the corners

The array after Welti: one sealed sub in each corner of a 7.0 x 5.6 x 2.7 m garage. `compare` shows the unaligned array, the settings stated in
the setup, and the optimized ones. This preset states none, so the first two are the same.

```sh
python3 -m garage_audio.multisub_optimizer_engine compare --preset quad_corners_welti; echo "exit $?"
```

```text
quad_corners_welti: PASS
                            unaligned     stated  optimized
  Between seats, std dB          5.67       5.67       3.41
  Mean, peak to peak dB         19.04      19.04      10.70
  Worst null, dB below          28.78      28.78      10.72
  Uniformity, 0 to 100          38.29      38.29      60.34
  Mean level, dB                 6.66       6.66       9.36
  Stated settings:
    front_left              0.00 ms  normal      +0.00 dB
    front_right             0.00 ms  normal      +0.00 dB
    rear_left               0.00 ms  normal      +0.00 dB
    rear_right              0.00 ms  normal      +0.00 dB
  Optimized settings:
    front_left             17.65 ms  normal      -2.00 dB
    front_right             0.00 ms  inverted    +0.00 dB
    rear_left              13.85 ms  normal      +0.00 dB
    rear_right              2.95 ms  inverted    +0.00 dB
  Checks:
    [PASS] delay: Every delay is from 0 to 20 ms.
    [PASS] cut_only: Every trim and EQ gain is a cut or 0 dB.
    [PASS] subsonic_highpass: No sub is ported.
    [PASS] limiter: The limiter ceiling is from -12 to -0.1 dBFS.
    [PASS] play_cap: The play time is at most 240 min.
    [PASS] dsp_linter: The configuration has no violation in dsp_linter.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
exit 0
```

Four subs give the search the most to work with: the spread between seats falls from 5.7 to 3.4 dB, the worst null from 28.8 to 10.7 dB, and the
score rises from 38 to 60, the best of all presets.

The delays look unlike a symmetrical array, and that is right: these six seats are not placed symmetrically. Enter your own seats before you
use such numbers.

### A double bass array from front to back

Two subs at the front wall and two at the back wall of a 6.0 m long room. The back pair is inverted and later by the travel time from
wall to wall, so that it takes up the wave instead of reflecting it. Over 5.6 m, that is 5.6 / 343 = 16.3 ms.

```sh
python3 -m garage_audio.multisub_optimizer_engine optimize --preset front_back_dba_cancel; echo "exit $?"
```

```text
front_back_dba_cancel: PASS
                               before      after
  Between seats, std dB          2.48       2.17
  Mean, peak to peak dB         24.94      19.93
  Worst null, dB below          14.06      15.99
  Uniformity, 0 to 100          55.81      58.57
  Mean level, dB                 7.30       4.76
  Optimized settings:
    front_left             16.30 ms  normal      -2.25 dB
    front_right            16.35 ms  normal      -2.25 dB
    rear_left               0.00 ms  inverted    +0.00 dB
    rear_right              0.00 ms  inverted    +0.00 dB
  Seats:                   mean dB   peak at Hz   null dB below   at Hz
    lift_bay                  4.7         20.0            16.0   120.0
    workbench                 4.5         20.0            12.6    92.0
    tool_chest                4.5         20.0            12.4    92.0
    seating_left              5.1         28.0            13.9    58.0
    seating_right             5.0         28.0            13.9    58.0
  Checks:
    [PASS] delay: Every delay is from 0 to 20 ms.
    [PASS] cut_only: Every trim and EQ gain is a cut or 0 dB.
    [PASS] subsonic_highpass: No sub is ported.
    [PASS] limiter: The limiter ceiling is from -12 to -0.1 dBFS.
    [PASS] play_cap: The play time is at most 240 min.
    [PASS] dsp_linter: The configuration has no violation in dsp_linter.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
exit 0
```

The search found that array by itself: one pair is inverted, and the other is 16.30 to 16.35 ms later. It chose the mirror image, with the wave
running from back to front. To see what happens to the modes along the length, look at the mean level next to 28.6, 57.2, 85.8 and 114.3 Hz:

```sh
python3 -m garage_audio.multisub_optimizer_engine optimize --preset front_back_dba_cancel --json | python3 -c '
import json, sys
report = json.load(sys.stdin)
before, after = (report[key]["frequencies"] for key in ("before", "after"))
print("   Hz  before   after")
for hz, old, new in zip(before["freqs_hz"], before["spatial_mean_db"], after["spatial_mean_db"]):
    if hz in (28, 58, 86, 114):
        print(f"{hz:5.0f} {old:7.2f} {new:7.2f}")'
```

```text
   Hz  before   after
   28   10.46   11.70
   58   18.57    1.93
   86    6.28    8.56
  114   16.50    9.54
```

- **The second mode drops by 16.6 dB and the fourth by 7.0 dB.** With all four subs in phase, the even modes along the length get double the drive.
  The array takes it away.
- **The first and third do not drop**, but rise by 1.2 and 2.3 dB. Four equal subs in phase, two at each end, already cancel the odd modes.
- **It has a price.** The mean level falls by 2.5 dB, and the worst null gets 1.9 dB deeper. The score still rises, by 2.8 points only, as
  this array was even to begin with. If you need the output more than the last bit of evenness, leave it unaligned.

### Ported subs: subsonic high-pass and CamillaDSP export

Below the tuning of its port, a ported cabinet no longer holds the cone. So every ported sub needs a high-pass at or above max(18 Hz, 0.7 x
tuning). At a tuning of 30 Hz that is 21 Hz. This prints the configuration of two such subs:

```sh
python3 -m garage_audio.multisub_optimizer_engine emit-yaml --preset ported_sub_safety_check
```

```yaml
# Subwoofer array: ported_sub_safety_check
#   Output 0  front_ported (ported)
#   Output 1  rear_ported (ported)
# Replace both device names, and set the format and channel counts of your interface.
# Only the subs are routed here: add the main speakers with their own crossover and limiter.
# Play cap: 180 min. CamillaDSP does not enforce it.
# Never boost, and never remove the limiter or a subsonic high-pass.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  sub_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 80.0
      order: 4
  sub_1_subsonic:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 21.0
      order: 4
  sub_1_gain:
    type: Gain
    parameters:
      gain: 0.0
      inverted: false
      mute: false
  sub_1_delay:
    type: Delay
    parameters:
      delay: 0.0
      unit: ms
      subsample: true
  sub_2_subsonic:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 21.0
      order: 4
  sub_2_gain:
    type: Gain
    parameters:
      gain: -2.75
      inverted: true
      mute: false
  sub_2_delay:
    type: Delay
    parameters:
      delay: 16.95
      unit: ms
      subsample: true
  sub_limiter:
    type: Limiter
    parameters:
      clip_limit: -3.0
      soft_clip: false
mixers:
  stereo_to_subs:
    channels:
      in: 2
      out: 2
    labels: [front_ported, rear_ported]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: -6.0206
            inverted: false
          - channel: 1
            gain: -6.0206
            inverted: false
      - dest: 1
        sources:
          - channel: 0
            gain: -6.0206
            inverted: false
          - channel: 1
            gain: -6.0206
            inverted: false
pipeline:
  - type: Mixer
    name: stereo_to_subs
  - type: Filter
    channels: [0]
    names: [sub_1_subsonic, sub_lowpass, sub_1_gain, sub_1_delay, sub_limiter]
  - type: Filter
    channels: [1]
    names: [sub_2_subsonic, sub_lowpass, sub_2_gain, sub_2_delay, sub_limiter]
```

The exit status is 0. The high-pass is the first filter of each sub, and the limiter the last. Continue with [use it in CamillaDSP](#use-it-in-camilladsp).

The rule holds for each ported sub on its own, also next to sealed ones. A ported sub without `port_tuning_hz` fails too, since nobody can say what it needs.

### When it says no

25 ms of delay is more than the limit of 20 ms:

```sh
python3 -m garage_audio.multisub_optimizer_engine evaluate --preset unsafe_delay_fail; echo "exit $?"
```

```text
unsafe_delay_fail: FAIL
                               stated
  Between seats, std dB         10.30
  Mean, peak to peak dB         50.70
  Worst null, dB below         243.65
  Uniformity, 0 to 100          12.02
  Mean level, dB                 3.65
  Settings:
    front_left              0.00 ms  normal      +0.00 dB
    rear_right             25.00 ms  normal      +0.00 dB
  Seats:                   mean dB   peak at Hz   null dB below   at Hz
    workbench                 5.3         42.0            11.8   102.0
    lift_bay                 -8.7         84.0           243.7    20.0
    tool_chest                6.9         30.0            16.5   120.0
    seating_left              4.2         42.0            15.0   116.0
    seating_right             7.4         28.0             8.4   112.0
    parts_shelf               6.8         28.0            18.6    82.0
  Checks:
    [FAIL] delay: rear_right: the delay of 25 ms is outside 0 to 20 ms.
    [PASS] cut_only: Every trim and EQ gain is a cut or 0 dB.
    [PASS] subsonic_highpass: No sub is ported.
    [PASS] limiter: The limiter ceiling is from -12 to -0.1 dBFS.
    [PASS] play_cap: The play time is at most 240 min.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
exit 1
```

The metrics are there so that you can see what the settings would do. The null of 243.7 dB is a perfect cancellation in the model: the lift bay is
as far from one sub as from the other, and 25 ms is half a period at 20 Hz. In a real room it is a deep null, but not that deep.

A boost of 3 dB on one sub:

```sh
python3 -m garage_audio.multisub_optimizer_engine optimize --preset positive_gain_fail; echo "exit $?"
```

```text
positive_gain_fail: FAIL
                               before      after
  Between seats, std dB          5.67       4.52
  Mean, peak to peak dB         18.45      14.23
  Worst null, dB below          26.91      18.39
  Uniformity, 0 to 100          39.16      48.97
  Mean level, dB                 4.51       5.73
  Optimized settings:
    front_left              2.85 ms  normal      -2.25 dB
    front_right             0.00 ms  normal      +0.00 dB
  Seats:                   mean dB   peak at Hz   null dB below   at Hz
    workbench                 6.0         28.0            18.3    84.0
    lift_bay                  7.0         84.0             9.9   120.0
    tool_chest                5.0         28.0             8.0   118.0
    seating_left              5.5         28.0            18.4    48.0
    seating_right             3.0         28.0            11.9    72.0
    parts_shelf               7.8         30.0             9.7    80.0
  No configuration: correct what the failed checks say first.
  Checks:
    [PASS] delay: Every delay is from 0 to 20 ms.
    [FAIL] cut_only: front_left: the gain of +3 dB is outside -12 to 0 dB.
    [PASS] subsonic_highpass: No sub is ported.
    [PASS] limiter: The limiter ceiling is from -12 to -0.1 dBFS.
    [PASS] play_cap: The play time is at most 240 min.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
exit 1
```

The verdict is about **the settings that the setup states**. The optimized ones shown are within the limits, but there is no configuration until
the setup is corrected. In the output of `emit-yaml`, a `FAIL` is only comments, so that a redirected file is no configuration:

```sh
python3 -m garage_audio.multisub_optimizer_engine emit-yaml --preset unsafe_delay_fail; echo "exit $?"
```

```text
# unsafe_delay_fail: FAIL, no configuration
#   rear_right: the delay of 25 ms is outside 0 to 20 ms.
exit 1
```

## Your own garage

Measure in meters from one corner of the room: x along the length, y along the width, z up. Save this as `garage.json` and change the numbers.
It has one sealed and one ported sub:

```json
{
  "name": "my_garage",
  "room": {"dimensions_m": [6.5, 5.8, 2.7], "rt60_s": 0.6},
  "subs": [
    {"name": "corner_sealed", "position_m": [0.4, 0.4, 0.3]},
    {"name": "side_ported", "position_m": [4.8, 5.4, 0.4], "enclosure": "ported", "port_tuning_hz": 32,
     "subsonic_hpf": {"freq_hz": 23}}
  ],
  "seats": [
    {"name": "workbench", "position_m": [5.6, 1.5, 1.5]},
    {"name": "lift", "position_m": [3.2, 2.9, 1.5]},
    {"name": "sofa", "position_m": [2.0, 4.2, 1.1]}
  ],
  "crossover_hz": 80,
  "limiter_dbfs": -3
}
```

```sh
python3 -m garage_audio.multisub_optimizer_engine optimize --input garage.json; echo "exit $?"
```

```text
my_garage: PASS
                               before      after
  Between seats, std dB          4.89       3.84
  Mean, peak to peak dB         13.76      11.41
  Worst null, dB below          13.59      12.15
  Uniformity, 0 to 100          50.41      56.99
  Mean level, dB                 3.06       5.94
  Optimized settings:
    corner_sealed           1.00 ms  normal      +0.00 dB
    side_ported             0.00 ms  inverted    +0.00 dB
  Seats:                   mean dB   peak at Hz   null dB below   at Hz
    workbench                 5.9         40.0             9.5    92.0
    lift                      5.5        120.0            10.5    96.0
    sofa                      6.4         84.0            12.2    50.0
  Checks:
    [PASS] delay: Every delay is from 0 to 20 ms.
    [PASS] cut_only: Every trim and EQ gain is a cut or 0 dB.
    [PASS] subsonic_highpass: Every ported sub has its subsonic high-pass.
    [PASS] limiter: The limiter ceiling is from -12 to -0.1 dBFS.
    [PASS] play_cap: The play time is at most 240 min.
    [PASS] dsp_linter: The configuration has no violation in dsp_linter.
Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
exit 0
```

**Try a place before you carry a sub there.** Change `position_m` and run it again. A better place often does more than any setting.

| Field | Values | Default |
|---|---|---|
| `room.dimensions_m` | Length and width 1.5 to 20 m, height 1.5 to 8 m | Required |
| `room.rt60_s` | Reverberation time in the bass, 0.05 to 10 s | 0.5 |
| `room.zeta` | Damping ratio of all modes, 0.001 to 0.5, instead of `rt60_s` | |
| `subs` | 2 to 4 | Required |
| `subs[].position_m` | Inside the room | Required |
| `subs[].delay_ms`, `polarity`, `gain_db` | The settings that you have now. Polarity is 1, -1, `normal` or `inverted` | 0, 1, 0 |
| `subs[].enclosure` | `sealed` or `ported` | `sealed` |
| `subs[].port_tuning_hz` | 10 to 80 Hz, only for a ported sub, where it is needed | |
| `subs[].subsonic_hpf` | `freq_hz` up to 200 Hz, `type`, `order` and `enabled` | Type `ButterworthHighpass`, order 4 |
| `seats` | 1 to 16 with `position_m` | Six usual places of a garage |
| `peq` | Up to 8 peaking filters for all subs, with `freq_hz` (10 to 500), `q` (0.1 to 20) and `gain_db` | None |
| `crossover_hz` | Low-pass of all subs, 40 to 200 Hz, fourth-order Linkwitz-Riley. Only for the configuration, not in the model | None |
| `limiter_dbfs` | -12 to -0.1 dBFS | -1 |
| `play_minutes` | Above 0, up to 240 | 240 |
| `freq_step_hz` | 0.5 to 5 Hz | 2 |

`name` is optional for the setup, a sub and a seat: 1 to 64 letters, digits, spaces or `_.()-`. The names of the subs must differ, and so must
those of the seats. The types of high-pass are `ButterworthHighpass` of order 1 to 4 and `LinkwitzRileyHighpass` of order 2 or 4.

A file is a JSON object of at most 256 KB, nested at most 16 levels deep. An unknown field, a field given twice, `NaN`, an infinity, a text or `true` in
place of a number are refused with exit status 2, and nothing is guessed.

## Hard safety bounds

No option relaxes these. The limits themselves are allowed.

| Check | Limit | Otherwise |
|---|---|---|
| `delay` | Each delay 0 to 20 ms | `FAIL` |
| `cut_only` | Each trim -12 to 0 dB, each EQ gain at most 0 dB | `FAIL` |
| `subsonic_highpass` | Every ported sub: known tuning, high-pass on, at or above max(18 Hz, 0.7 x tuning), of order 2 or more | `FAIL` |
| `limiter` | Ceiling from -12 to -0.1 dBFS | `FAIL` |
| `play_cap` | Above 0 and at most 240 min | `FAIL` |
| `dsp_linter` | The finished configuration has no violation in the [DSP linter](dsp-linter.md) | `FAIL` |

- The linter sees what single limits cannot. A crossover at 40 Hz on a ported sub tuned to 80 Hz, with a third-order high-pass at 56 Hz,
  leaves the port unprotected, although each filter is allowed.
- `dsp_linter` appears only when the other checks have passed, as there is no configuration to check before that.
- The mixer adds left and right with -6.0206 dB each, so the same bass in both channels stays just below 0 dB. `volume_limit` is 0 dB.
- **The play cap is only a number here.** Neither this engine nor CamillaDSP stops the music after 240 minutes.

[Safety invariants](guides/safety-invariants.md) has the rules of the whole project, and
[subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md) explains why a ported sub unloads.

## Presets

```sh
python3 -m garage_audio.multisub_optimizer_engine presets; echo "exit $?"
```

```text
dual_front_corners           PASS  2 subs, 6 seats. Two sealed subs in the front corners of a two-car garage
dual_midwall_opposing        PASS  2 subs, 4 seats. Two sealed subs halfway along the opposite side walls of a workshop
quad_corners_welti           PASS  4 subs, 6 seats. Four sealed subs in all corners, after Welti
front_back_dba_cancel        PASS  4 subs, 5 seats. Double bass array: two subs in front, two at the back wall that take up the wave
asymmetric_garage_two_sub    PASS  2 subs, 5 seats. Two unlike places in a long garage: a front corner and beside the back door
ported_sub_safety_check      PASS  2 subs, 6 seats. Two ported subs tuned to 30 Hz with the subsonic high-pass they need, at 21 Hz
unsafe_delay_fail            FAIL  2 subs, 6 seats. FAIL: one delay above 20 ms
positive_gain_fail           FAIL  2 subs, 6 seats. FAIL: one sub is boosted by 3 dB
exit 0
```

What `optimize` does for each of them, before and after:

| Preset | Between seats | Worst null | Uniformity | Change of level | Verdict |
|---|---|---|---|---|---|
| `dual_front_corners` | 5.67 to 4.52 dB | 26.9 to 18.4 dB | 39.2 to 49.0 | +1.2 dB | `PASS` |
| `dual_midwall_opposing` | 5.65 to 4.32 dB | 19.7 to 14.9 dB | 43.6 to 53.9 | +1.2 dB | `PASS` |
| `quad_corners_welti` | 5.67 to 3.41 dB | 28.8 to 10.7 dB | 38.3 to 60.3 | +2.7 dB | `PASS` |
| `front_back_dba_cancel` | 2.48 to 2.17 dB | 14.1 to 16.0 dB | 55.8 to 58.6 | -2.5 dB | `PASS` |
| `asymmetric_garage_two_sub` | 6.35 to 5.29 dB | 37.6 to 17.4 dB | 32.9 to 43.5 | +1.6 dB | `PASS` |
| `ported_sub_safety_check` | 5.23 to 3.78 dB | 31.4 to 20.0 dB | 37.9 to 49.6 | -1.1 dB | `PASS` |
| `unsafe_delay_fail` | 5.01 to 3.32 dB | 38.1 to 18.5 dB | 41.5 to 55.1 | -0.9 dB | `FAIL` |
| `positive_gain_fail` | 5.67 to 4.52 dB | 26.9 to 18.4 dB | 39.2 to 49.0 | +1.2 dB | `FAIL` |

Change of level is `improvement.mean_level_db`. For the two that fail, the figures are those of the array with the unsafe settings replaced.

## Commands

| Command | What it does |
|---|---|
| `optimize` | Searches the best settings and compares them with the unaligned array |
| `evaluate` | Judges the settings stated in the setup, without a search |
| `compare` | Unaligned, stated and optimized settings next to each other |
| `emit-yaml` | Prints the CamillaDSP configuration with the optimized settings |
| `presets` | Lists the presets |

| Option | Command | Meaning |
|---|---|---|
| `--preset NAME` | All but `presets` | A setup from the list above |
| `--input PATH` | All but `presets` | Your own setup |
| `--all` | All but `presets` | Every preset. The exit status is 1, as two are made to fail |
| `--as-stated` | `emit-yaml` | Use the settings of the setup instead of optimized ones |
| `--json` | All | Print JSON |
| `--help` | All | Show the options |

Every command but `presets` needs exactly one of `--preset`, `--input` and `--all`.

| Exit status | Meaning |
|---|---|
| 0 | `PASS`, or a list or help was printed |
| 1 | `FAIL`: a safety check failed |
| 2 | Invalid values, wrong arguments, an unreadable file, or an output that cannot be written, as on a full disk |

An error is one line on the standard error. With `--json`, a refused setup is also JSON on the standard output, with a stable `error.code`; a wrong
argument is not. When a reader like `head` stops early, that is no error, and the exit status still tells the verdict.

## Use it in CamillaDSP

**Nothing here loads the configuration.** It is for CamillaDSP 4.1, and for a CamillaDSP of your own.

1. **Write it to a file**, and go on only if the exit status is 0:

   ```sh
   python3 -m garage_audio.multisub_optimizer_engine emit-yaml --input garage.json > subs.yml
   ```

2. **Replace `hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER`** with your devices, and set the formats and channel counts of your interface.
3. **Add the main speakers** with their own crossover and limiter. Only the subs are routed here.
4. **Lint what you changed.** The engine checked its own output, not your edits. The linter reads JSON, which you get without the wrapping report like this:

   ```sh
   python3 -m garage_audio.multisub_optimizer_engine emit-yaml --input garage.json --json | python3 -c '
   import json, sys
   print(json.dumps(json.load(sys.stdin)["camilladsp"]["config"]))' > subs.json
   python3 -m garage_audio.cli lint-dsp check subs.json --ported-sub-channel 1 --port-tuning-hz 32; echo "exit $?"
   ```

   ```text
   CamillaDSP configuration at 48000 Hz
     Output 0 (corner_sealed): peak +0.00 dB at 0 Hz, limiter -3 dBFS
     Output 1 (side_ported): peak -0.46 dB at 34.85 Hz, limiter -3 dBFS, high-pass 23 Hz
   Verdict: PASS
     pass     structure: The configuration can be evaluated.
     pass     filters: Every filter is finite and stable.
     pass     delays: No delay is negative.
     pass     cut_only: No output is above 0 dB at any frequency.
     pass     limiter: Every routed output has a limiter at 0 dBFS or below.
     skipped  tweeter_highpass: No output was said to feed a tweeter alone.
     pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
   Read-only: nothing was changed and no sound was played.
   exit 0
   ```

   Name every ported output with `--ported-sub-channel`, counted from 0. Without it, the linter cannot check the subsonic high-pass and skips it.
   Subs with different tunings need one run each. If you edit the YAML file, convert it to JSON first.
5. **Check the file** with `camilladsp --check subs.yml`.
6. **Turn the amplifiers down**, load it, and raise the volume slowly.
7. **Measure at the seats, before and after.** The [measurement workflow](measurement-workflow.md) shows how. With those responses, the
   [multi-subwoofer optimizer](multisub-optimizer.md) refines the settings.

[CamillaDSP safety linting](guides/camilladsp-safety-linting-guide.md) explains the findings of the linter.

## From Python

```python
from garage_audio.multisub_optimizer_engine import optimize_multisub_array, preset_setup

setup = preset_setup('asymmetric_garage_two_sub')
for x in (6.1, 5.0, 3.8):                       # three places for the second sub, along the wall
    setup['subs'][1]['position_m'][0] = x
    report = optimize_multisub_array(setup)
    after = report['after']['metrics']
    print(x, report['verdict'], after['bass_uniformity_score'], after['spatial_std_db'])
```

```text
6.1 PASS 43.4688 5.2924
5.0 PASS 49.7919 4.2532
3.8 PASS 47.2974 4.3808
```

| Function | Result |
|---|---|
| `optimize_multisub_array(setup)` | Report with `before`, `after`, `improvement` and `camilladsp` |
| `evaluate_multisub_array(setup, settings=None)` | Report with `evaluation` |
| `compare_multisub_array(setup)` | Report with `unaligned`, `stated` and `optimized` |
| `emit_yaml_report(setup, as_stated=False)` | Report with `camilladsp` |
| `check_safety(setup, settings=None)` | The checks, without `dsp_linter` |
| `build_camilladsp_config(setup, settings=None)`, `emit_camilladsp_yaml(setup, settings=None)` | The configuration as a dict or as text. Unsafe settings raise `UnsafeSetupError` |
| `lint_config(setup, config)` | What the linter finds, with every ported sub and its tuning |

A setup is a dict as in the file, or the name of a preset. An unusable one raises `MultisubEngineError`, which has a `code`.

## How it works

### Room model

The pressure at a seat **r** is the sum over the subs, each with its trim and filters *A*, delay *τ* and polarity:

```text
P(r, f) = sum_i  A_i(f) · G(r, r_i, f) · exp(-j 2π f τ_i) · polarity_i
```

*G* is the Green's function of a box with rigid walls, a sum over its modes *n* = (nx, ny, nz):

```text
G(r, r_i, f) = c² / (π V) · sum_n  e_n · ψ_n(r) · ψ_n(r_i) / (f_n² - f² + j 2 ζ_n f_n f)

ψ_n(x, y, z) = cos(nx π x / Lx) · cos(ny π y / Ly) · cos(nz π z / Lz)
f_n          = c/2 · sqrt((nx/Lx)² + (ny/Ly)² + (nz/Lz)²)
e_n          = 2 for every index that is not 0, multiplied
```

- *c* is 343 m/s and *V* the volume. The factor makes 0 dB the free-field level at 1 m.
- **All three dimensions count**, with axial, tangential and oblique modes. The response is calculated from 20 to 120 Hz, but the sum has all modes up to
  300 Hz, as those above the band still act in it. A room of 6.0 x 5.0 x 2.6 m has 299 of them.
- **Direct sound and travel time are in the sum** already and are not added again.
- **Damping:** with a reverberation time, all modes decay alike, 2 ζ_n f_n = ln(1000) / (π RT60). With `zeta`, all have the same ζ.

### Score

| Metric | Share | Falls to 37% at |
|---|---|---|
| `spatial_std_db` | 50 | 6 dB |
| `mean_peak_to_peak_db` | 25 | 24 dB |
| `worst_seat_null_db` | 25 | 24 dB |

Each share shrinks as exp(-value / scale). 100 is the same level at every seat and frequency. Compare scores only for the same room, seats and
frequency step.

### Search

| | Range | Step |
|---|---|---|
| Delay | 0 to 20 ms | 1 ms, then down to 0.05 ms |
| Polarity | Normal, inverted | |
| Trim | -12 to 0 dB | 2 to 3 dB, then down to 0.25 dB |

1. **Starts:** the unaligned array, equal arrival at the seats, both with all polarities, and a wave along each axis, which is the double bass array.
2. **Rough search** from the six best starts, changing one sub at a time. **Fine search** from the three best results.
3. **Costs:** lost level, turned-down subs and long delays count against a result. A larger spread between seats costs so much that it is hardly ever worth it.
4. **Normal form:** the earliest sub is at 0 ms, the loudest at 0 dB, and the first one in the list has normal polarity.
   Only the differences between subs matter for evenness.
5. **Last check** at all frequencies: a result must have a higher score and no larger spread between seats than the unaligned array. Otherwise the subs stay
   unaligned, and the report says that you should move one instead.

There are no random numbers: the same input gives the same result. It is a good alignment, not provably the best. The search does not change
EQ, high-pass, crossover or limiter.

## Model limits

- **An empty box with rigid walls.** Garage doors, thin walls, cars and openings shift and damp the modes. Take the settings as a start and measure.
- **Equal subs.** All are taken as flat and equally loud. A ported and a sealed sub differ in phase near and below the tuning, which is not in the model, so mix
  them only with a measurement.
- **Close to a sub**, within about half a meter, the direct sound is blurred.
- **Evenness is not output.** The model knows no excursion, power, distortion or port noise. The [driver excursion advisor](driver-excursion-advisor.md)
  and the [limiter advisor](limiter-advisor.md) do.
- **The main speakers are not in it.** Align the subs with each other first, then as a group with the mains.
- **A `PASS` is not a permission to play loud.** It says that the settings keep the limits above, not that the level is safe for ears, neighbors or drivers.

## Run the tests

```sh
python3 -m unittest tests/multisub_optimizer_engine.py
```

## Where next

- [Add a second subwoofer](guides/multi-sub-walkthrough.md): from the place to the last check.
- [Room modes and standing waves](guides/room-modes-and-standing-waves-guide.md): why one seat booms and the next is empty.
- [Measure, improve, verify](guides/measure-improve-verify.md): how to know that it really got better.

**Two subs and a tape measure are enough to start.** Run your garage through it before you move, buy or boost anything.
