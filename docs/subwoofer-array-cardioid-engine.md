# Subwoofer array: cardioid and end-fire

One subwoofer sends low bass in every direction, so as much goes through the house wall as into the garage. Two or three subwoofers in a line,
with the right delays and polarity, keep the level towards the listening bay and lower it behind the array. This engine models three such
arrays, warns about their costs and writes a matching CamillaDSP configuration. The code is in
`garage_audio/subwoofer_array_cardioid_engine.py` (standard library and repository modules only).

It is read-only: it opens no audio device, does not use the network, plays nothing, writes no file and applies nothing.

**It is a calculation, not a measurement.** It assumes free field and far field. A garage has walls close by, so measure at the listening bay
and behind the array before you believe any rejection number.

## Topologies

`d` is the distance between the centres of neighbouring subs, `c` the speed of sound at the given temperature.

| Topology | Subs | Delay and polarity | Forward | Behind |
|---|---|---|---|---|
| `gradient-cardioid` | 2 | Rear inverted, delayed by d/c, optional cut | `2 sin(2 pi f d / c)`, highest at c/(4d), first null at c/(2d) | Null at every frequency |
| `endfire-2` | 2 | Front delayed by d/c | Coherent, +6.02 dB over one sub | `2 cos(2 pi f d / c)`, null at c/(4d) |
| `endfire-3` | 3 | Rear 0, middle d/c, front 2d/c | Coherent, +9.54 dB over one sub | First null at c/(6d) |

The formulas are magnitudes relative to one sub. A rear trim makes the gradient null shallower.

A gradient pair gets its rejection by cancelling, and at low frequencies this cancels forward output too. At c/(6d) it is 1.25 dB below its
highest and it falls further below that. An end-fire array loses no forward output, but it rejects well only around its null.

## Placement and orientation

```
listening bay (0 degrees)                                      house wall (180 degrees)

              gradient-cardioid and endfire-2:   [front] <--- d ---> [rear]
              endfire-3:                [front] <- d -> [middle] <- d -> [rear]
```

- The subs stand in one line that points from the house wall to where you listen.
- **front** is the sub nearest the listening bay. **rear** is the sub nearest the house wall or the neighbor.
- The null or the reduced level faces the rear, past the rear sub. The side (90 degrees) is not nulled.
- `d` is measured along the line, centre to centre. The model treats each sub as a point that radiates in all directions, so it says nothing
  about which way a driver or port should face.
- A wall close behind the rear sub reflects sound back. The model leaves this out.
- Connect each sub to the output of the same name. Swapping front and rear turns the null towards you.

## Commands

Run them from the root of the checkout. Every subcommand takes `--json`. Every output below is real.

The array subcommands take these options; they replace the values of a `--preset`.

| Option | Default | Meaning |
|---|---|---|
| `--topology` | `gradient-cardioid` | One of the three topologies |
| `--spacing` | none, required | Metres between neighbouring subs |
| `--temperature` | 20 | Air temperature in C |
| `--delay-temperature` | as `--temperature` | Temperature for which the delays are set |
| `--rear-trim` | 0 | Cut of the rear sub in dB, gradient only |
| `--band-low`, `--band-high` | 35, 90 | Passband in Hz |
| `--enclosure`, `--port-tuning` | `sealed`, none | `ported` needs its port tuning |
| `--subsonic` | 20 sealed; ported: the lowest allowed | Subsonic high-pass in Hz |
| `--crossover` | 80 | Crossover to the mains in Hz |
| `--layout` | `2.3` for `endfire-3`, else `2.2` | `2.2`, `2.3` or `bi-amp-cardioid` |
| `--tweeter-hpf` | none | Mandatory for `bi-amp-cardioid` |
| `--limiter` | -1 | Limiter in dBFS |
| `--sweep-ceiling`, `--identify-ceiling`, `--play-cap` | -12, -20, 240 | Checked against the limits |
| `--eq FREQ:Q:GAIN_DB` | none | A cut on every sub, repeatable |
| `--shelf KIND:FREQ:Q:GAIN_DB` | none | A `low` or `high` shelf cut on every sub, repeatable |

### analyze

Levels at the front (0), side (90) and rear (180), the peak front-to-back ratio, the average rear rejection in the passband, the range where
the forward level is within 3 dB of its highest, and the output lost to cancellation.

The forward -3 dB range is one unbroken range between 20 and 160 Hz. A gradient pair has several, each around an odd multiple of c/(4d).
`analyze` and `compare` report the one that shares the most hertz with `--band-low` to `--band-high`, the lower one of equals; `spacing`
reports the one that contains `--frequency`. If there is none, the text says so, `forward_bandwidth_hz` is `null` and
`forward_bandwidth_note` gives the reason. The reported ends are points of the 0.5 Hz analysis grid.

A front-to-back ratio is 0 dB where the front and the rear level are both at or below the -60 dB floor.

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine analyze --preset gradient-cardioid-house-wall; echo "exit $?"
```

```text
Subwoofer array: PASS
  Topology           gradient-cardioid, 1.4 m spacing, 20 C (343.2 m/s)
  Sub front          0.000 ms, normal polarity, 0 dB
  Sub rear           4.079 ms, inverted polarity, 0 dB
  Peak front/back    60.00 dB at 20 Hz (ratios are capped at 60 dB)
  Rear rejection     60.00 dB average, 35 to 90 Hz
  Forward -3 dB      31 to 91.5 Hz (analysed 20 to 160 Hz)
  Cancellation loss  2.14 dB at 35 Hz, 6.19 dB at 20 Hz, 1.25 dB at c/(6d) = 40.86 Hz
  Modeled, dB relative to one sub:
  Hz       front 0  side 90  rear 180  front/back
  20         -0.17    -5.90    -60.00       60.00 (cap)
  25          1.55    -4.02    -60.00       60.00 (cap)
  31.5        3.20    -2.10    -60.00       60.00 (cap)
  35          3.88    -1.24    -60.00       60.00 (cap)
  50          5.65     1.55    -60.00       60.00 (cap)
  63          6.01     3.20    -60.00       60.00 (cap)
  80          4.98     4.66    -60.00       60.00 (cap)
  90          3.42     5.24    -60.00       60.00 (cap)
  100         0.78     5.65    -60.00       60.00 (cap)
  125       -18.12     6.02    -60.00       60.00 (cap)
  160         4.28     4.98    -60.00       60.00 (cap)
Assumptions:
  - Free field and far field with identical omnidirectional subwoofers; walls, room modes and reflections are not modeled.
  - Modeled rejection is not a measured in-room result. Measure at the listening bay and behind the array.
  - Crossover, subsonic high-pass, EQ and shelves are the same on every sub, so they leave the ratios unchanged.
  - The time alignment of the whole array against the mains is not calculated.
Read-only: nothing was applied and no sound was played.
exit 0
```

A perfect null would give an infinite ratio. Ratios stop at 60 dB and levels at -60 dB, and the output says `(cap)` where this applies. Read
such a number as "cancels in the model", not as 60 dB in your garage.

A warning gives exit 1:

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine analyze --preset compact-gradient-1m-warn | grep -E 'array:|WARN'; echo "exit ${PIPESTATUS[0]}"
```

```text
Subwoofer array: WARN
  [WARN] LOW_FREQUENCY_LOSS: 4.47 dB of output is lost to cancellation at 35 Hz (more than 4 dB); use a wider spacing.
exit 1
```

Delays are set once, but the speed of sound changes with temperature:

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine analyze --preset cold-winter-garage-detune-warn | grep -E 'array:|WARN'; echo "exit ${PIPESTATUS[0]}"
```

```text
Subwoofer array: WARN
  [WARN] TEMPERATURE_DETUNE: Delays set for 20 C are off by 0.310 ms at -20 C; calculate them again for this temperature.
exit 1
```

A refused value gives exit 2 and one line on standard error:

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine analyze --preset excessive-spacing-delay-fail; echo "exit $?"
```

```text
error: delay of the front sub: 23.309 ms is outside 0.0 to 20.0 ms; reduce the spacing
exit 2
```

With `--json` the refusal is also on standard output:

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine analyze --preset unsafe-positive-trim-fail --json; echo "exit $?"
```

```text
{
  "schema_version": 1,
  "ok": false,
  "status": "fail",
  "error": {
    "code": "out_of_range",
    "message": "rear_trim_db: must be from -24 to 0 dB, not 3.0"
  },
  "applied": false,
  "live_sound_changed": false
}
error: rear_trim_db: must be from -24 to 0 dB, not 3.0
exit 2
```

### polar

The level all around in steps of 15 degrees, relative to 0 degrees. `--frequency` is repeatable (default 40, 60 and 80 Hz).

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine polar --preset endfire-2sub-deep-bay --frequency 60; echo "exit $?"
```

```text
Polar, endfire-2, 1.4 m: PASS
  dB relative to 0 degrees (levels stop at -60 dB relative to one sub)
  angle     60 Hz
      0      0.00
     15     -0.00
     30     -0.05
     45     -0.22
     60     -0.66
     75     -1.49
     90     -2.87
    105     -4.93
    120     -7.84
    135    -11.86
    150    -17.35
    165    -24.56
    180    -29.63
    195    -24.56
    210    -17.35
    225    -11.86
    240     -7.84
    255     -4.93
    270     -2.87
    285     -1.49
    300     -0.66
    315     -0.22
    330     -0.05
    345     -0.00
Assumptions:
  - Free field and far field with identical omnidirectional subwoofers; walls, room modes and reflections are not modeled.
  - Modeled rejection is not a measured in-room result. Measure at the listening bay and behind the array.
  - Crossover, subsonic high-pass, EQ and shelves are the same on every sub, so they leave the ratios unchanged.
  - The time alignment of the whole array against the mains is not calculated.
Read-only: nothing was applied and no sound was played.
exit 0
```

### spacing

The spacing and delays for a target frequency (`--frequency`, default 60 Hz): c/(4f) for two subs, c/(6f) for three. It does not take
`--spacing`, `--layout` or `--tweeter-hpf`.

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine spacing --frequency 60; echo "exit $?"
```

```text
Spacing: PASS
  gradient-cardioid  1.43 m: PASS
    delays front 0.000 ms, rear 4.167 ms
    rear rejection 60.00 dB average, forward -3 dB 30 to 89.5 Hz, loss at band low 2.01 dB
  endfire-2          1.43 m: PASS
    delays front 4.167 ms, rear 0.000 ms
    rear rejection 11.75 dB average, forward -3 dB 20 to 160 Hz, loss at band low 0.00 dB
  endfire-3          0.953 m: PASS
    delays front 5.556 ms, middle 2.778 ms, rear 0.000 ms
    rear rejection 14.59 dB average, forward -3 dB 20 to 160 Hz, loss at band low 0.00 dB
Assumptions:
  - Free field and far field with identical omnidirectional subwoofers; walls, room modes and reflections are not modeled.
  - Modeled rejection is not a measured in-room result. Measure at the listening bay and behind the array.
  - Crossover, subsonic high-pass, EQ and shelves are the same on every sub, so they leave the ratios unchanged.
  - The time alignment of the whole array against the mains is not calculated.
Read-only: nothing was applied and no sound was played.
exit 0
```

### compare

All three topologies at one spacing. It does not take `--topology`, `--layout` or `--tweeter-hpf`. The status is the worst row. A row whose
delay would be too long is shown as refused.

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine compare --spacing 4 | head -n 14; echo "exit ${PIPESTATUS[0]}"
```

```text
Compare: FAIL
  gradient-cardioid  4 m: WARN
    delays front 0.000 ms, rear 11.655 ms
    rear rejection 60.00 dB average, forward -3 dB 54 to 75 Hz, loss at band low 5.24 dB
    [WARN] LOW_FREQUENCY_LOSS: 5.24 dB of output is lost to cancellation at 35 Hz (more than 4 dB); use a narrower spacing.
    [WARN] FORWARD_RESPONSE: The forward level falls 42.87 dB below its highest inside the passband.
  endfire-2          4 m: WARN
    delays front 11.655 ms, rear 0.000 ms
    rear rejection 4.71 dB average, forward -3 dB 20 to 160 Hz, loss at band low 0.00 dB
    [WARN] LOW_REJECTION: The average rear rejection is only 4.71 dB.
  endfire-3          4 m: FAIL
    refused: delay of the front sub: 23.309 ms is outside 0.0 to 20.0 ms; reduce the spacing
Assumptions:
  - Free field and far field with identical omnidirectional subwoofers; walls, room modes and reflections are not modeled.
exit 2
```

At 4 m the gradient pair has a forward null inside the passband, which the `FORWARD_RESPONSE` line shows.

### dsp-config

Writes CamillaDSP YAML to standard output. It never writes a file.

| Layout | Topology | Outputs |
|---|---|---|
| `2.2` | `gradient-cardioid` or `endfire-2` | 0 left, 1 right, 2 sub_front, 3 sub_rear |
| `2.3` | `endfire-3` | 0 left, 1 right, 2 sub_front, 3 sub_middle, 4 sub_rear |
| `bi-amp-cardioid` | `gradient-cardioid` | 0 left_woofer, 1 left_tweeter, 2 right_woofer, 3 right_tweeter, 4 sub_front, 5 sub_rear |

The subs get the left and right inputs at -6.0206 dB each, so equal bass on both sides adds up to full scale and not above it. Each output ends
in a limiter. The configuration is checked with the DSP linter before it is printed. Replace the placeholder device names, lint it again, and
start with the amplifiers turned down.

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine dsp-config --layout bi-amp-cardioid --spacing 1.4 --tweeter-hpf 2000 | head -n 5; echo "exit ${PIPESTATUS[0]}"
```

```text
# gradient-cardioid, layout bi-amp-cardioid, 1.4 m spacing, delays for 20 C
# Outputs: 0 left_woofer, 1 left_tweeter, 2 right_woofer, 3 right_tweeter, 4 sub_front, 5 sub_rear
# front = listening bay side, rear = house wall side.
# Replace the device names, then lint it again and start with the amplifiers turned down.
---
exit 0
```

The sweep ceiling, identify ceiling and play cap are checked, but they are not part of the YAML: a CamillaDSP configuration does not enforce
them.

### presets

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine presets; echo "exit $?"
```

```text
Presets:
  gradient-cardioid-house-wall     Two sealed subs, cardioid null towards the house wall
  endfire-2sub-deep-bay            Two subs in a line along a deep bay
  endfire-3sub-shop-floor          Three subs in a line on the shop floor
  compact-gradient-1m-warn         Cardioid pair only 1 m apart: loses too much deep bass
  cold-winter-garage-detune-warn   Delays set at 20 C, garage at -20 C
  ported-cardioid-subsonic         Ported cardioid pair tuned to 30 Hz, with its subsonic high-pass
  excessive-spacing-delay-fail     Three subs 4 m apart: the front one would need more than 20 ms
  unsafe-positive-trim-fail        Cardioid pair with a +3 dB boost on the rear sub
exit 0
```

### thresholds

The limits that are refused and the values that warn.

```sh
python3 -m garage_audio.subwoofer_array_cardioid_engine thresholds; echo "exit $?"
```

```text
Refused outside these limits:
  spacing_m                0.1 to 10 m
  temperature_c            -40 to 60 C
  delay_temperature_c      -40 to 60 C
  rear_trim_db             -24 to 0 dB
  band_low_hz              20 to 160 Hz
  band_high_hz             20 to 160 Hz
  port_tuning_hz           10 to 80 Hz
  subsonic_hz              10 to 120 Hz
  crossover_hz             40 to 160 Hz
  tweeter_hpf_hz           800 to 8000 Hz
  limiter_dbfs             -12 to -0.1 dBFS
  sweep_ceiling_dbfs       -60 to -12 dBFS
  identify_ceiling_dbfs    -60 to -20 dBFS
  play_cap_min             1 to 240 min
  delay_ms                 0 to 20 ms
  eq freq_hz               20 to 200 Hz
  eq q                     0.3 to 10
  eq gain_db               -24 to 0 dB
  shelf freq_hz            20 to 200 Hz
  shelf q                  0.1 to 0.7071
  shelf gain_db            -24 to 0 dB
  ported subsonic_hz       at least max(18, 0.7 * port_tuning_hz)
Warnings:
  low_frequency_loss_db_above        4
  forward_drop_db_above              6
  average_rear_rejection_db_below    6
  temperature_delay_error_ms_above   0.2
Ratios are capped at 60 dB. Exit: 0 pass, 1 warn, 2 fail or refused.
exit 0
```

## Limits and exit codes

| Exit | Meaning |
|---|---|
| 0 | Pass |
| 1 | Warning: the result is valid but has a cost worth reading |
| 2 | Refused or failed, including wrong command-line arguments. No configuration is printed |

Nothing is clamped: a value outside its limit is refused. Values that are not finite numbers are refused too. The 20 ms delay limit allows up
to about 6.8 m spacing for two subs and 3.4 m for three at 20 C. The warning values are conventions of this engine, not physical limits.

## Assumptions

- Free field and far field: the listener and the neighbor are far away compared with the length of the array.
- All subs are identical and radiate equally in all directions. Level differences from near-field coupling between subs are not modeled.
- Walls, floor, room modes and reflections are not modeled.
- Crossover, subsonic high-pass, EQ and shelves are the same on every sub, so they do not change the ratios. They do change the absolute level
  you hear, which the tables do not include.
- The time alignment of the whole array against the mains is not calculated.
