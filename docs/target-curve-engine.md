# Target curve engine

Your garage turns every bass line into one long boom, or the neighbors feel your subwoofer at 11 pm. This tool shows you which few frequencies
are to blame and writes the equalizer that turns exactly those down. One command, no extra packages, and it **only ever cuts**: the equalizer
asks the amplifier and the drivers for less, never for more, and a limiter closes the chain.

- **Hear the music instead of the room.** A bass peak of 12 dB becomes one of less than 2 dB in the [garage example](#a-concrete-two-car-garage).
- **Choose a sound, not only a flat line.** Six [target curves](#target-curves), from a warm living-room bass to a quiet night, or your own.
- **Try it without risk.** No command plays sound, opens a device, uses the network, writes a file or changes a setting. You see the result
  first and decide then.
- **Honest about what EQ cannot do.** Holes in the response are [reported, not boosted](#why-nulls-are-not-boosted).

The code is in `garage_audio/target_curve_engine.py` (standard library only). It is a separate tool from `garage-audio target`, which
[stores named curves](target-curves.md) and has other built-in ones.

**No equalizer makes a system safe at any volume.** Cuts lower the load at the frequencies they cover, but a driver can still be destroyed by
turning up too far afterwards. Start low, and read the [limits](#what-it-does-not-do).

## 60-second quick start

Run every command from the root of the checkout. The built-in rooms are made up, so you can try everything without a microphone:

```sh
python3 -m garage_audio.target_curve_engine emit-yaml --preset concrete_two_car_garage --verify-lint > garage-eq.yml
```

`garage-eq.yml` now holds a complete [CamillaDSP configuration](#export-to-camilladsp) for that room: eight cuts and a limiter, checked by the
[DSP linter](dsp-linter.md). To see what it does and why, use `fit` instead, as in the [first example](#a-concrete-two-car-garage).

For your own room:

1. Measure at the listening position. The [measurement walkthrough](guides/measurement-walkthrough.md) shows how; REW and a USB microphone work too.
2. Save the response as a [measurement file](#measurement-file).
3. Look at the fit, then export it:

   ```sh
   python3 -m garage_audio.target_curve_engine fit --input measurement.json --curve garage_workshop_clarity
   python3 -m garage_audio.target_curve_engine emit-yaml --input measurement.json --curve garage_workshop_clarity --verify-lint > garage-eq.yml
   ```

4. Set your devices in the file, load it at a low volume, and **measure again**. The prediction is a model; the second measurement is the proof.

## Which one is for me?

| Where | What you hear | Curve | Example |
|---|---|---|---|
| Closed concrete garage | One bass note drowns the others | `garage_workshop_clarity`, or `harman_2018` for more bass | [Concrete garage](#a-concrete-two-car-garage) |
| Workshop with drywall | Boomy voices, podcasts hard to follow | `garage_workshop_clarity` | [Drywall workshop](#a-drywall-workshop) |
| Late at night | The neighbors hear the bass, you hardly hear the music | `quiet_hours_bass_tame` | [Quiet hours](#late-at-night) |
| Door open, driveway | Thin bass, some notes stick out | `outdoor_open_air` | [Open bay](#an-open-bay-or-driveway) |
| You do not know yet | | All of them | [Compare](#compare-curves-first) |

The outputs below are complete and unchanged. The last line is the exit status. All of them are predictions for a made-up room, not measurements.

### A concrete two-car garage

Hard parallel walls let a few bass notes ring, here near 60, 118 and 140 Hz. `garage_workshop_clarity` is the curve recommended for this preset:

```sh
python3 -m garage_audio.target_curve_engine fit --preset concrete_two_car_garage; echo "exit $?"
```

```text
Cut-only fit: PASS
  Target             garage_workshop_clarity, 0 dB at 82.14 dB SPL (band_median)
  RMS error          4.19 dB -> 2.69 dB
  RMS above target   3.52 dB -> 0.57 dB
  Highest peak       12.42 dB -> 1.58 dB
Filters (8, at 48000 Hz):
   #  type            Hz   gain dB       Q   peak before -> after dB
   1  Peaking      59.37    -12.00   4.893         12.42 -> 2.98
   2  Peaking     142.10     -7.68   3.570          7.66 -> 3.41
   3  Peaking    8633.32     -4.87   1.106          5.11 -> 0.28
   4  Peaking     118.53     -4.90  10.000          4.66 -> 1.13
   5  Peaking      65.62     -4.35  10.000          4.54 -> 1.69
   6  Peaking     185.34     -5.59  10.000          4.02 -> 1.05
   7  Peaking      51.95     -2.97  10.000          3.37 -> 0.47
   8  Peaking     358.58     -0.97  10.000          1.53 -> 0.56
Cancellation nulls, not corrected:
     88.43 Hz   12.0 dB below the target, Q about 6.7
    231.38 Hz   5.8 dB below the target, Q about 5.2
  Do not boost this null. The direct sound and a reflection cancel here, so added level cancels as well: a boost only uses up headroom and risks overheating the driver or clipping the amplifier. Move the speaker, the listener or absorption instead.
Safety checks:
  [PASS] max_gain_db: 0 dB is no boost.
  [PASS] min_gain_db: -12 dB is no boost.
  [PASS] limiter_ceiling_dbfs: -1 dBFS is inside -12 to -0.1 dBFS.
  [PASS] delay_ms: 0 ms is inside 0 to 20 ms.
  [PASS] sweep_ceiling_dbfs: -18 dBFS is not above -12 dBFS.
  [PASS] identify_ceiling_dbfs: -24 dBFS is not above -20 dBFS.
  [PASS] play_cap_minutes: 120 min is inside 1 to 240 min.
Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after applying it at a low level.
exit 0
```

How to read it:

- **Highest peak** is what you hear as boom: from 12.42 dB above the target down to 1.58 dB.
- **RMS above target** is all that is too loud, 3.52 dB before and 0.57 dB after. This is the part an equalizer can fix.
- **RMS error** also counts what is too quiet, so it stays higher: the two nulls are still there, on purpose.
- Filter 1 stops at -12 dB, the deepest cut allowed for one filter. Filter 5 next to it takes a part of the rest. Cuts that overlap add up.

If you like a fuller bass, take `harman_2018`. It wants 5 to 7 dB more up to 100 Hz, so it leaves more of the room's own bass standing:

```sh
python3 -m garage_audio.target_curve_engine fit --preset concrete_two_car_garage --curve harman_2018; echo "exit $?"
```

```text
Cut-only fit: PASS
  Target             harman_2018, 0 dB at 82.12 dB SPL (band_median)
  RMS error          4.73 dB -> 4.35 dB
  RMS above target   2.05 dB -> 0.53 dB
  Highest peak       5.26 dB -> 1.80 dB
Filters (8, at 48000 Hz):
   #  type            Hz   gain dB       Q   peak before -> after dB
   1  Peaking    8433.09     -4.60   0.668          5.26 -> 0.66
   2  Peaking      60.66     -4.47  10.000          5.14 -> 1.71
   3  Peaking     171.06     -4.66  10.000          3.14 -> 0.30
   4  Peaking      57.52     -0.76  10.000          2.56 -> 1.81
   5  Peaking     131.49     -2.44  10.000          2.42 -> 1.12
   6  Peaking     191.64     -0.54  10.000          2.13 -> 1.63
   7  Peaking    2785.22     -2.63  10.000          1.77 -> 0.19
   8  Peaking   19448.18     -1.86   1.711          1.55 -> 0.03
Cancellation nulls, not corrected:
     88.43 Hz   18.9 dB below the target, Q about 4.6
    231.38 Hz   7.8 dB below the target, Q about 4.5
  Do not boost this null. The direct sound and a reflection cancel here, so added level cancels as well: a boost only uses up headroom and risks overheating the driver or clipping the amplifier. Move the speaker, the listener or absorption instead.
Safety checks:
  [PASS] max_gain_db: 0 dB is no boost.
  [PASS] min_gain_db: -12 dB is no boost.
  [PASS] limiter_ceiling_dbfs: -1 dBFS is inside -12 to -0.1 dBFS.
  [PASS] delay_ms: 0 ms is inside 0 to 20 ms.
  [PASS] sweep_ceiling_dbfs: -18 dBFS is not above -12 dBFS.
  [PASS] identify_ceiling_dbfs: -24 dBFS is not above -20 dBFS.
  [PASS] play_cap_minutes: 120 min is inside 1 to 240 min.
Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after applying it at a low level.
exit 0
```

### A drywall workshop

Drywall on studs swallows some deep bass, but the upper bass still masks speech. Four filters already do most of the work, and fewer filters are
easier to check by ear:

```sh
python3 -m garage_audio.target_curve_engine fit --preset drywall_workshop --max-filters 4; echo "exit $?"
```

```text
Cut-only fit: PASS
  Target             garage_workshop_clarity, 0 dB at 80.42 dB SPL (band_median)
  RMS error          3.89 dB -> 3.39 dB
  RMS above target   2.23 dB -> 0.95 dB
  Highest peak       7.86 dB -> 2.71 dB
Filters (4, at 48000 Hz):
   #  type            Hz   gain dB       Q   peak before -> after dB
   1  Peaking     132.39    -10.24   6.397          7.86 -> 0.09
   2  Peaking      81.18     -9.77   7.690          6.83 -> -0.20
   3  Peaking     413.78     -3.13  10.000          3.11 -> 0.20
   4  Peaking      68.03     -4.04  10.000          2.83 -> 0.41
Cancellation nulls, not corrected:
    304.88 Hz   7.0 dB below the target, Q about 5.8
  Do not boost this null. The direct sound and a reflection cancel here, so added level cancels as well: a boost only uses up headroom and risks overheating the driver or clipping the amplifier. Move the speaker, the listener or absorption instead.
Safety checks:
  [PASS] max_gain_db: 0 dB is no boost.
  [PASS] min_gain_db: -12 dB is no boost.
  [PASS] limiter_ceiling_dbfs: -1 dBFS is inside -12 to -0.1 dBFS.
  [PASS] delay_ms: 0 ms is inside 0 to 20 ms.
  [PASS] sweep_ceiling_dbfs: -18 dBFS is not above -12 dBFS.
  [PASS] identify_ceiling_dbfs: -24 dBFS is not above -20 dBFS.
  [PASS] play_cap_minutes: 120 min is inside 1 to 240 min.
Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after applying it at a low level.
exit 0
```

The curve keeps 500 Hz to 4 kHz level, where consonants and detail are, and takes the bass and the glare of hard surfaces down around it. For how
well words are understood over a compressor or a fan, see the [speech clarity advisor](speech-clarity-advisor.md).

### Late at night

Deep bass goes through walls and doors far better than voices. `quiet_hours_bass_tame` lets the level fall below 80 Hz and leaves the rest nearly
alone, so you can still follow the music:

```sh
python3 -m garage_audio.target_curve_engine fit --preset quiet_hours_sub_boom; echo "exit $?"
```

```text
Cut-only fit: PASS
  Target             quiet_hours_bass_tame, 0 dB at 65.85 dB SPL (band_median)
  RMS error          6.23 dB -> 2.17 dB
  RMS above target   6.04 dB -> 0.45 dB
  Highest peak       17.70 dB -> 1.16 dB
Filters (8, at 48000 Hz):
   #  type            Hz   gain dB       Q   peak before -> after dB
   1  Peaking      32.16    -12.00   0.722         17.70 -> 6.07
   2  Peaking      36.24     -6.65   1.841          6.12 -> -0.06
   3  Peaking      56.97     -4.78  10.000          3.32 -> 0.14
   4  Peaking      63.61     -0.80  10.000          1.94 -> 1.17
   5  Peaking     141.89     -1.69  10.000          1.88 -> 0.95
   6  Peaking    3156.36     -1.65  10.000          1.58 -> 0.08
   7  Peaking    1011.40     -0.70  10.000          1.07 -> 0.41
   8  Peaking    2185.89     -1.10  10.000          1.06 -> 0.31
Cancellation nulls, not corrected:
     97.22 Hz   8.5 dB below the target, Q about 6.4
    263.94 Hz   6.9 dB below the target, Q about 5.9
  Do not boost this null. The direct sound and a reflection cancel here, so added level cancels as well: a boost only uses up headroom and risks overheating the driver or clipping the amplifier. Move the speaker, the listener or absorption instead.
Safety checks:
  [PASS] max_gain_db: 0 dB is no boost.
  [PASS] min_gain_db: -12 dB is no boost.
  [PASS] limiter_ceiling_dbfs: -1 dBFS is inside -12 to -0.1 dBFS.
  [PASS] delay_ms: 0 ms is inside 0 to 20 ms.
  [PASS] sweep_ceiling_dbfs: -18 dBFS is not above -12 dBFS.
  [PASS] identify_ceiling_dbfs: -24 dBFS is not above -20 dBFS.
  [PASS] play_cap_minutes: 120 min is inside 1 to 240 min.
Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after applying it at a low level.
exit 0
```

The first two filters take the wide boom around 38 Hz down. Whether that is enough for your neighbors depends on the walls and the volume; the
[open door advisor](open-door-advisor.md) estimates the level at the property line.

### An open bay or driveway

With the door open the walls no longer support the bass. A curve for a closed room would treat that as an error; `outdoor_open_air` expects less
bass and only removes what sticks out:

```sh
python3 -m garage_audio.target_curve_engine fit --preset open_bay_driveway; echo "exit $?"
```

```text
Cut-only fit: PASS
  Target             outdoor_open_air, 0 dB at 77.98 dB SPL (band_median)
  RMS error          2.75 dB -> 2.53 dB
  RMS above target   1.22 dB -> 0.37 dB
  Highest peak       3.15 dB -> 0.97 dB
Filters (8, at 48000 Hz):
   #  type            Hz   gain dB       Q   peak before -> after dB
   1  Peaking     871.88     -5.05  10.000          3.15 -> 0.47
   2  Peaking      77.29     -3.56   5.580          2.92 -> -0.13
   3  Peaking    5219.65     -2.61   2.144          2.49 -> 0.65
   4  Peaking    1143.49     -1.94  10.000          2.35 -> 0.50
   5  Peaking     136.23     -3.54  10.000          1.93 -> 0.33
   6  Peaking      65.85     -1.57  10.000          1.76 -> 0.31
   7  Peaking     293.10     -1.97  10.000          1.48 -> 0.56
   8  Peaking    1439.37     -0.41  10.000          1.33 -> 0.92
Cancellation nulls, not corrected:
    200.00 Hz   9.0 dB below the target, Q about 5.1
    598.72 Hz   4.0 dB below the target, Q about 4.3
  Do not boost this null. The direct sound and a reflection cancel here, so added level cancels as well: a boost only uses up headroom and risks overheating the driver or clipping the amplifier. Move the speaker, the listener or absorption instead.
Safety checks:
  [PASS] max_gain_db: 0 dB is no boost.
  [PASS] min_gain_db: -12 dB is no boost.
  [PASS] limiter_ceiling_dbfs: -1 dBFS is inside -12 to -0.1 dBFS.
  [PASS] delay_ms: 0 ms is inside 0 to 20 ms.
  [PASS] sweep_ceiling_dbfs: -18 dBFS is not above -12 dBFS.
  [PASS] identify_ceiling_dbfs: -24 dBFS is not above -20 dBFS.
  [PASS] play_cap_minutes: 120 min is inside 1 to 240 min.
Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after applying it at a low level.
exit 0
```

The gain is small, and that is a result too: the RMS error only falls from 2.75 to 2.53 dB, because most of it is missing level, which cuts cannot
add. More or closer speakers help there; see the [outdoor zone advisor](outdoor-zone-advisor.md).

### Compare curves first

`compare` fits one room to several curves. Without `--curves` it takes all six:

```sh
python3 -m garage_audio.target_curve_engine compare --preset concrete_two_car_garage; echo "exit $?"
```

```text
Target curves: PASS
  curve                     filters  RMS before -> after dB  highest peak before -> after dB  deepest cut dB
  harman_2018                     8        4.73 -> 4.35                     5.26 -> 1.80              -4.66
  bk_room_tilt                    8        4.09 -> 3.41                     8.39 -> 2.38             -12.00
  flat_studio                     8        3.69 -> 2.91                    10.45 -> 1.84             -12.00
  garage_workshop_clarity         8        4.19 -> 2.69                    12.42 -> 1.58             -12.00
  quiet_hours_bass_tame           8        4.79 -> 3.02                    12.88 -> 2.41             -11.11
  outdoor_open_air                8        4.00 -> 2.65                    11.75 -> 2.21             -12.00
Every error is relative to its own curve, so a smaller one means an easier target, not a better sound.
Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after applying it at a low level.
exit 0
```

**The smallest number is not the best sound.** Every error is relative to its own curve. Use the table to see how much each curve has to cut: here
`harman_2018` never needs more than 4.66 dB, the others go to 11 or 12 dB. Then listen. The [listening test advisor](listening-test-advisor.md)
helps to do that at the same loudness.

A selection, for the night:

```sh
python3 -m garage_audio.target_curve_engine compare --preset quiet_hours_sub_boom --curves quiet_hours_bass_tame,flat_studio,harman_2018; echo "exit $?"
```

```text
Target curves: PASS
  curve                     filters  RMS before -> after dB  highest peak before -> after dB  deepest cut dB
  quiet_hours_bass_tame           8        6.23 -> 2.17                    17.70 -> 1.16             -12.00
  flat_studio                     8        3.78 -> 2.05                    10.31 -> 1.33             -10.95
  harman_2018                     8        2.96 -> 2.68                     4.44 -> 1.24              -5.11
Every error is relative to its own curve, so a smaller one means an easier target, not a better sound.
Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after applying it at a low level.
exit 0
```

### Export to CamillaDSP

`emit-yaml` makes the same fit and prints it as a configuration for CamillaDSP 4.1. With `--verify-lint`, the [DSP linter](dsp-linter.md) also
has to pass it, with 0 dB as the highest gain allowed:

```sh
python3 -m garage_audio.target_curve_engine emit-yaml --preset concrete_two_car_garage --verify-lint; echo "exit $?"
```

```text
# dsp_linter: pass
# CamillaDSP 4.1, cut-only room correction to the target curve garage_workshop_clarity.
# Set devices.capture and devices.playback for your system. Keep safety_limiter last.
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Stdin
    channels: 2
    format: F32_LE
  playback:
    type: Stdout
    channels: 2
    format: F32_LE
filters:
  peq_01:
    type: Biquad
    parameters:
      type: Peaking
      freq: 59.37
      q: 4.893
      gain: -12.0
  peq_02:
    type: Biquad
    parameters:
      type: Peaking
      freq: 142.1
      q: 3.57
      gain: -7.68
  peq_03:
    type: Biquad
    parameters:
      type: Peaking
      freq: 8633.32
      q: 1.106
      gain: -4.87
  peq_04:
    type: Biquad
    parameters:
      type: Peaking
      freq: 118.53
      q: 10.0
      gain: -4.9
  peq_05:
    type: Biquad
    parameters:
      type: Peaking
      freq: 65.62
      q: 10.0
      gain: -4.35
  peq_06:
    type: Biquad
    parameters:
      type: Peaking
      freq: 185.34
      q: 10.0
      gain: -5.59
  peq_07:
    type: Biquad
    parameters:
      type: Peaking
      freq: 51.95
      q: 10.0
      gain: -2.97
  peq_08:
    type: Biquad
    parameters:
      type: Peaking
      freq: 358.58
      q: 10.0
      gain: -0.97
  safety_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [peq_01, peq_02, peq_03, peq_04, peq_05, peq_06, peq_07, peq_08, safety_limiter]
exit 0
```

Before you use it:

- **Set `devices`.** `Stdin` and `Stdout` are placeholders, so the file does not name any of your hardware. Keep the sample rate, or make the fit
  again with `--sample-rate`.
- **Keep `safety_limiter` last**, and add no boost behind it.
- **It is for full-range stereo speakers.** The same filters go to both channels, and there is no crossover. **Never connect a tweeter of an active
  bi-amp system to it:** it would get full bass. See the [bi-amp crossover guide](guides/active-biamp-crossover-guide.md).
- With `--delay-ms`, an `alignment_delay` for both channels comes before the limiter.

A request that breaks a safety bound gives comments only. The saved file then holds no configuration that could be loaded by mistake:

```sh
python3 -m garage_audio.target_curve_engine emit-yaml --preset concrete_two_car_garage --limiter-ceiling 0 --verify-lint; echo "exit $?"
```

```text
# FAIL: no configuration was made.
# limiter_ceiling_dbfs: 0 dBFS is outside -12 to -0.1 dBFS. The limiter is the last protection of the speakers.
exit 1
```

## Target curves

A curve says how loud each frequency should be, relative to the midrange. Between two points it is linear in the logarithm of the frequency; outside
them it is level.

```sh
python3 -m garage_audio.target_curve_engine curves; echo "exit $?"
```

```text
harman_2018: Harman style 2018
  A warm bass shelf below about 100 Hz and a gentle downward tilt above it.
bk_room_tilt: Bruel & Kjaer 1974 room tilt
  Level to 200 Hz, then a steady fall of 3 dB per decade: 6 dB down at 20 kHz.
flat_studio: Flat studio
  The same level from 20 Hz to 20 kHz.
garage_workshop_clarity: Garage workshop clarity
  Holds back the 50-150 Hz boom of concrete and drywall, keeps 1-4 kHz level for speech and detail, and softens the 6-12 kHz glare of slap echo.
quiet_hours_bass_tame: Quiet hours, tamed bass
  Rolls off below 80 Hz, so that less bass reaches the neighbors at night.
outdoor_open_air: Outdoor, open bay
  Expects less bass, because an open door or driveway has fewer boundaries to support it, and a little less treble for the air on the way.
exit 0
```

| Curve | 20 Hz | 50 Hz | 100 Hz | 1 kHz | 10 kHz | 20 kHz |
|---|---|---|---|---|---|---|
| `harman_2018` | +6.0 | +5.8 | +3.9 | 0 | -3.0 | -4.5 |
| `bk_room_tilt` | +2.1 | +2.1 | +2.1 | 0 | -3.0 | -3.9 |
| `flat_studio` | 0 | 0 | 0 | 0 | 0 | 0 |
| `garage_workshop_clarity` | +1.0 | -1.5 | -2.5 | 0 | -2.8 | -4.0 |
| `quiet_hours_bass_tame` | -12.0 | -4.3 | 0 | 0 | -1.0 | -1.5 |
| `outdoor_open_air` | -9.0 | -2.0 | -0.2 | 0 | -0.8 | -2.0 |

A positive value is **not a boost**. It only means that this much extra bass may stay. The curves are approximations of published shapes or house
curves, not the published data itself. `curves --curve NAME` lists all points of one:

```sh
python3 -m garage_audio.target_curve_engine curves --curve garage_workshop_clarity; echo "exit $?"
```

```text
garage_workshop_clarity: Garage workshop clarity
  Holds back the 50-150 Hz boom of concrete and drywall, keeps 1-4 kHz level for speech and detail, and softens the 6-12 kHz glare of slap echo.
  Hz         dB
  20        +1.0
  35        +0.5
  50        -1.5
  80        -2.5
  120       -2.5
  150       -1.5
  250       -0.5
  500       +0.0
  4000      +0.0
  6000      -1.5
  8000      -2.5
  12000     -3.0
  20000     -4.0
exit 0
```

### Your own curve

Save this as `my-curve.json`:

```json
{"points": [
  {"freq_hz": 20, "rel_db": 3},
  {"freq_hz": 100, "rel_db": 2},
  {"freq_hz": 1000, "rel_db": 0},
  {"freq_hz": 20000, "rel_db": -4}
]}
```

```sh
python3 -m garage_audio.target_curve_engine fit --preset drywall_workshop --custom-curve my-curve.json --max-filters 2; echo "exit $?"
```

```text
Cut-only fit: PASS
  Target             custom, 0 dB at 80.42 dB SPL (band_median)
  RMS error          4.24 dB -> 4.09 dB
  RMS above target   1.37 dB -> 0.66 dB
  Highest peak       3.83 dB -> 2.44 dB
Filters (2, at 48000 Hz):
   #  type            Hz   gain dB       Q   peak before -> after dB
   1  Peaking     132.16     -4.55  10.000          3.83 -> 1.05
   2  Peaking    5410.47     -2.27   0.535          2.98 -> 1.03
Cancellation nulls, not corrected:
    104.55 Hz   7.5 dB below the target, Q about 8.5
    304.88 Hz   8.4 dB below the target, Q about 5.2
  Do not boost this null. The direct sound and a reflection cancel here, so added level cancels as well: a boost only uses up headroom and risks overheating the driver or clipping the amplifier. Move the speaker, the listener or absorption instead.
Safety checks:
  [PASS] max_gain_db: 0 dB is no boost.
  [PASS] min_gain_db: -12 dB is no boost.
  [PASS] limiter_ceiling_dbfs: -1 dBFS is inside -12 to -0.1 dBFS.
  [PASS] delay_ms: 0 ms is inside 0 to 20 ms.
  [PASS] sweep_ceiling_dbfs: -18 dBFS is not above -12 dBFS.
  [PASS] identify_ceiling_dbfs: -24 dBFS is not above -20 dBFS.
  [PASS] play_cap_minutes: 120 min is inside 1 to 240 min.
Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after applying it at a low level.
exit 0
```

- 2 to 256 points, with frequencies from 20 Hz to 20 kHz in rising order and levels from -24 to +12 dB.
- The list alone works too, and so do pairs: `[[20, 3], [100, 2], [1000, 0], [20000, -4]]`.
- Other fields next to `points` are ignored. In a report the curve is called `custom`.

## Room presets

Made-up measurements for trying things out. They are not measurements of real rooms:

```sh
python3 -m garage_audio.target_curve_engine presets; echo "exit $?"
```

```text
concrete_two_car_garage: A closed 6.1 x 5.8 x 2.6 m garage of concrete: strong axial modes and a hard slap echo.
  80 points, recommended curve garage_workshop_clarity
drywall_workshop: A 7.3 x 4.3 x 2.7 m workshop with drywall on studs, which soaks up some deep bass.
  72 points, recommended curve garage_workshop_clarity
open_bay_driveway: The bay door is open towards the driveway: little bass support and a bounce from the ground.
  64 points, recommended curve outdoor_open_air
quiet_hours_sub_boom: A subwoofer near a wall late at night: a wide boom around 40 Hz that travels to the neighbors.
  84 points, recommended curve quiet_hours_bass_tame
corner_loaded_monitors: Bookshelf monitors in the corners on a bench: heavy boundary gain and early reflections.
  96 points, recommended curve harman_2018
bright_slap_echo_bay: A bare bay with steel doors and an epoxy floor: harsh from 5 to 12 kHz, with flutter echo.
  90 points, recommended curve bk_room_tilt
exit 0
```

`presets --preset NAME` also prints the points, and `--json` prints them in the form of a measurement file.

## Measurement file

A JSON file of at most 2 MiB, in the same forms as a curve but with `spl_db`. Save this as `measurement.json`:

```json
{"points": [
  {"freq_hz": 25, "spl_db": 74}, {"freq_hz": 40, "spl_db": 80}, {"freq_hz": 50, "spl_db": 84},
  {"freq_hz": 63, "spl_db": 91}, {"freq_hz": 80, "spl_db": 83}, {"freq_hz": 100, "spl_db": 80},
  {"freq_hz": 200, "spl_db": 81}, {"freq_hz": 500, "spl_db": 80}, {"freq_hz": 1000, "spl_db": 80},
  {"freq_hz": 2000, "spl_db": 80}, {"freq_hz": 5000, "spl_db": 79}, {"freq_hz": 12000, "spl_db": 76}
]}
```

```sh
python3 -m garage_audio.target_curve_engine fit --input measurement.json --curve garage_workshop_clarity; echo "exit $?"
```

```text
Cut-only fit: PASS
  Target             garage_workshop_clarity, 0 dB at 80.00 dB SPL (band_median)
  RMS error          3.46 dB -> 1.93 dB
  RMS above target   2.95 dB -> 0.18 dB
  Highest peak       12.99 dB -> 0.84 dB
Filters (4, at 48000 Hz):
   #  type            Hz   gain dB       Q   peak before -> after dB
   1  Peaking      64.61    -12.00   3.282         12.99 -> 1.41
   2  Peaking      50.91     -2.16  10.000          2.10 -> 0.19
   3  Peaking     163.39     -2.60   1.756          1.74 -> 0.03
   4  Peaking      64.90     -1.47  10.000          1.14 -> 0.05
Safety checks:
  [PASS] max_gain_db: 0 dB is no boost.
  [PASS] min_gain_db: -12 dB is no boost.
  [PASS] limiter_ceiling_dbfs: -1 dBFS is inside -12 to -0.1 dBFS.
  [PASS] delay_ms: 0 ms is inside 0 to 20 ms.
  [PASS] sweep_ceiling_dbfs: -18 dBFS is not above -12 dBFS.
  [PASS] identify_ceiling_dbfs: -24 dBFS is not above -20 dBFS.
  [PASS] play_cap_minutes: 120 min is inside 1 to 240 min.
Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after applying it at a low level.
exit 0
```

- 3 to 20000 points in rising order. Only 20 Hz to 20 kHz is used, and at least a third of an octave between 500 Hz and 2 kHz has to be covered,
  because the level of the curve is set there.
- Use a smoothed response, 1/12 or 1/24 octave. An unsmoothed one makes the filters chase spikes that move with your head.
- A real file should have more points than this one: about 10 or more per octave in the bass.

A text export with a frequency and a level in each line, as from REW, becomes such a file with:

```sh
python3 -c '
import json, sys
rows = [line.replace(",", " ").split() for line in sys.stdin if line[:1].isdigit()]
print(json.dumps([[float(row[0]), float(row[1])] for row in rows]))
' < export.txt > measurement.json
```

This needs a point as the decimal sign. More about both programs is in [REW and AutoEq](guides/rew-and-autoeq-interop.md).

## Commands

| Command | What it does | Options |
|---|---|---|
| `curves` | Lists the target curves | `--curve NAME` |
| `presets` | Lists the room presets | `--preset NAME` |
| `fit` | Fits filters and shows the prediction | A source, a target, the common and the fit options |
| `compare` | Fits one room to several curves | A source, `--curves NAME,NAME`, the common options |
| `emit-yaml` | Fits, and prints a CamillaDSP configuration | Those of `fit`, and `--verify-lint` |

Every command takes `--json` for a report in JSON, and `--help`.

| Option | Meaning |
|---|---|
| `--preset NAME` or `--input PATH` | The source: exactly one of them |
| `--curve NAME` or `--custom-curve PATH` | The target. Default: the curve recommended for the preset, or `harman_2018` with `--input` |
| `--max-filters N` | Common. 1 to 16, default 8 |
| `--sample-rate N` | Common. 44100, 48000 or 96000, default 48000 |
| `--min-gain-db X` | Deepest cut of one filter, -18 to -0.5, default -12 |
| `--max-gain-db X` | Smallest cut of one filter, default 0. Above 0 is refused |
| `--q-min X`, `--q-max X` | Range of Q within 0.5 to 12, default 0.5 to 10 |
| `--anchor-mode MODE` | How the curve is placed on the measurement from 500 Hz to 2 kHz: `band_median` (default), `band_mean` or `percentile` |
| `--anchor-percentile X` | For `percentile`: 25 to 75, default 50. A lower one cuts more |
| `--manual-filters PATH` | Evaluate your own filters instead of fitting |
| `--limiter-ceiling X`, `--delay-ms X` | See the [safety bounds](#safety-bounds). Both end up in the configuration |
| `--sweep-ceiling X`, `--identify-ceiling X`, `--play-cap-minutes X` | See the [safety bounds](#safety-bounds). These are only checked and reported |
| `--verify-lint` | Only `emit-yaml`: fail unless the DSP linter passes the configuration |

A file for `--manual-filters` is a list such as `[{"type": "Peaking", "freq_hz": 63, "gain_db": -6, "q": 4}]`. `type` can be `Peaking` (default),
`Lowshelf` or `Highshelf`.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | PASS. For `curves` and `presets`: listed |
| 1 | FAIL: a safety bound is broken, or the linter does not pass the configuration. No filters are given |
| 2 | Wrong arguments, or input that cannot be used. One line on stderr says why; with `--json` there is also an object with `code` and `message` |

The status stays the same if the reader of the output leaves early, as with `| head`.

```sh
python3 -m garage_audio.target_curve_engine curves --curve nope; echo "exit $?"
```

```text
error: curve: must be one of harman_2018, bk_room_tilt, flat_studio, garage_workshop_clarity, quiet_hours_bass_tame, outdoor_open_air
exit 2
```

### From Python

```python
from garage_audio.target_curve_engine import emit_camilladsp_yaml, fit_cut_only_peq, get_preset

fit = fit_cut_only_peq(get_preset('concrete_two_car_garage')['points'], 'garage_workshop_clarity', max_filters=6)
if fit['ok']:
    print(emit_camilladsp_yaml(fit))
```

Unusable input raises `TargetCurveEngineError` with a `code`. A fit that failed, or was changed so that it breaks a bound, raises `SafetyViolation`
when you try to export it.

## Safety bounds

These are fixed in the code. No option widens them, and a value outside is refused, not corrected:

| Bound | Allowed | Default | Why |
|---|---|---|---|
| Gain of every filter | At most 0 dB | Cuts to -12 dB | A boost costs amplifier power, heat in the voice coil and cone travel |
| Response of one filter alone, and of all together | At most 0 dB (0.005 dB for rounding) | | A steep shelf can boost next to its corner although its gain is negative |
| Limiter ceiling | -12.0 to -0.1 dBFS | -1 dBFS | Nothing leaves the DSP at full scale |
| Measurement sweep | At most -12 dBFS | -18 dBFS | A loud sweep can burn a tweeter |
| Speaker-identify tone | At most -20 dBFS | -24 dBFS | It comes unexpectedly |
| Playback cap | 1 to 240 minutes | 120 minutes | Playback must end by itself |
| Delay | 0.0 to 20.0 ms | 0 ms | A delay cannot be negative, and the runtime allows no more |

The tool plays nothing, so it does not enforce the sweep, the tone or the playback cap on a running system; it checks the values you plan to use.
The rules for the whole project are in the [safety invariants](guides/safety-invariants.md).

What happens if somebody asks for a boost anyway:

```sh
python3 -m garage_audio.target_curve_engine fit --preset quiet_hours_sub_boom --max-gain-db 3; echo "exit $?"
```

```text
Cut-only fit: FAIL
  Target             quiet_hours_bass_tame, 0 dB at 65.85 dB SPL (band_median)
  RMS error          6.23 dB -> 6.23 dB
  RMS above target   6.04 dB -> 6.04 dB
  Highest peak       17.70 dB -> 17.70 dB
Filters: none, because a safety check failed.
Cancellation nulls, not corrected:
     97.22 Hz   8.5 dB below the target, Q about 6.4
    263.94 Hz   6.9 dB below the target, Q about 5.9
  Do not boost this null. The direct sound and a reflection cancel here, so added level cancels as well: a boost only uses up headroom and risks overheating the driver or clipping the amplifier. Move the speaker, the listener or absorption instead.
Safety checks:
  [FAIL] max_gain_db: 3 dB is a boost. Only cuts are allowed.
  [PASS] min_gain_db: -12 dB is no boost.
  [PASS] limiter_ceiling_dbfs: -1 dBFS is inside -12 to -0.1 dBFS.
  [PASS] delay_ms: 0 ms is inside 0 to 20 ms.
  [PASS] sweep_ceiling_dbfs: -18 dBFS is not above -12 dBFS.
  [PASS] identify_ceiling_dbfs: -24 dBFS is not above -20 dBFS.
  [PASS] play_cap_minutes: 120 min is inside 1 to 240 min.
Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after applying it at a low level.
exit 1
```

Numbers have to be finite: `nan`, `inf` and, in JSON, `true` or `"3"` are refused with exit status 2. JSON files are limited to 2 MiB and 32 levels
of nesting.

## Why nulls are not boosted

A deep, narrow hole in the response is mostly not a weak speaker. The direct sound meets its own reflection from a wall, the floor or a bench half a
wavelength late, and the two cancel. This is called speaker-boundary interference (SBIR).

- **More level does not fill it.** The reflection gets louder by the same amount, and both still cancel.
- **It costs a lot.** 12 dB more takes about 16 times the power, and at bass frequencies four times the cone travel. That is how drivers die, for
  a hole that is still there.
- **It is only in one place.** Half a meter further the hole is gone, and the boost is a new boom.

So each narrow dip of 4 dB or more below the target is listed with its frequency, depth and Q. In JSON, `path_difference_m` in `sbir_nulls` says how
much longer the way of the reflection would be. In the concrete garage, the null at 88.43 Hz fits a detour of 1.94 m, so a wall about 1 m behind
the speaker would explain it. Look for a surface that fits and move the speaker, the seat or an absorber. The
[SBIR advisor](sbir-reflection-advisor.md) calculates where the nulls go, and the [SBIR guide](guides/sbir-and-workbench-reflection-guide.md)
explains the fixes.

## How the fit works

1. **Anchor.** The median of measurement minus curve from 500 Hz to 2 kHz sets the level of the curve, so a bass peak does not move it.
2. **Find** the most prominent peak above the target, of at least 1 dB.
3. **Search** the frequency, gain and Q with the least error. Level below the target counts double, so a filter does not trade a peak for a hole.
4. **Repeat** until the filters are used up or no further one helps. The same input always gives the same filters.

The filters are the RBJ cookbook biquads, as in CamillaDSP. The errors are weighted by the width of each point in log frequency.

## What it does not do

- **It does not measure and does not apply anything.** You bring the measurement and load the result yourself.
- **It does not know your speakers.** The limiter sets the highest digital level, not the power of the amplifier. The
  [limiter advisor](limiter-advisor.md) works out a ceiling from both, and [gain staging](gain-staging.md) sets the levels before it.
- **It adds no high-pass.** A ported subwoofer still needs its subsonic filter, and a tweeter its crossover.
- **It cannot prove that a dip is a cancellation.** It only sees the magnitude, so the advice on nulls is a likely explanation.
- **The prediction is for one position.** For several seats, measure each of them; what helps one can hurt another.
- **It does not shorten the ringing of the room itself** elsewhere in it. Bass traps do; see [room acoustics](room-acoustics.md).

## Tests

```sh
python3 -m unittest tests/target_curve_engine.py
```

The tests also run every command on this page that is shown with its exit status, and compare the output.
