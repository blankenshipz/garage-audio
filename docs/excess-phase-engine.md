# Excess-phase engine

There is a deep hole in the bass, so you boost it by 6 dB. The hole is still there, but the amplifier now works four times as hard at that
frequency, the voice coil heats up, and the filter adds ringing of its own. **This is the most common mistake in garage room EQ**, and a level
curve alone cannot warn you, because a hole that EQ may touch and one that it may not can look the same.

The phase tells them apart. This engine splits a measured response into the part that follows from the level (**minimum phase**) and the part that
does not (**excess phase**), and says for each peak and dip what to do:

| What it finds | Class | What to do |
|---|---|---|
| A room mode that booms | `MINIMUM_PHASE_CUT_EQ_SAFE` | Cut it. The level and the ringing go down together |
| A cancellation, or sound that is late | `EXCESS_PHASE_DO_NOT_EQ` | Move, absorb or align. **Never boost** |
| A port that rings on | `PORTED_SUB_GD_RINGING_WARN` | Check the subsonic high-pass and the tuning |
| Subwoofer and mains that do not arrive together | `CROSSOVER_EXCESS_GD_WARN` | Delay the early side, by 0 to 20 ms |

The code is in `garage_audio/excess_phase_engine.py` (standard library only) and is used as a [command](#quickstart) or [from Python](#from-python).
It is read-only: it opens no device, does not use the network, plays nothing and applies nothing. The only file it reads is the one named with
`--input`. Every report is marked `"applied": false` and `"live_sound_changed": false`.

Related pages:

- The [SBIR and reflection advisor](sbir-reflection-advisor.md) and the [placement advisor](placement-advisor.md) help once you know that a null comes from a wall.
- The [group delay advisor](group-delay-advisor.md) calculates the delay of filters and box from typed values. This engine judges a measurement, and is
  stricter in the bass.
- The [phase advisor](phase-advisor.md) and the [phase and crossover alignment guide](guides/phase-and-crossover-alignment-guide.md) help to align a crossover.
- The [measurement workflow](measurement-workflow.md) covers how to measure.

## Quickstart

Run every command from the root of the checkout, in `bash`. The outputs on this page are complete and unchanged. The presets are calculated
responses and not measurements of a real room.

```sh
python3 -m garage_audio.excess_phase_engine presets; echo "exit $?"
```

```text
Presets:
  clean_sealed_room_min_phase               PASS  -                          sealed subwoofer in a well damped room, 1 m away
  concrete_garage_modal_peak_eq_safe        PASS  MINIMUM_PHASE_CUT_EQ_SAFE  bare concrete garage with three strong room modes
  sbir_wall_null_excess_phase_warn          WARN  EXCESS_PHASE_DO_NOT_EQ     speaker 0.9 m in front of a concrete wall, the reflection louder than the direct bass
  ported_sub_high_gd_28hz_warn              WARN  PORTED_SUB_GD_RINGING_WARN ported subwoofer tuned to 28 Hz, lightly damped, with a subsonic high-pass at 14 Hz
  misaligned_sub_crossover_excess_gd_warn   WARN  CROSSOVER_EXCESS_GD_WARN   subwoofer 9 ms behind the mains at an 80 Hz LR4 crossover
  comb_filter_workbench_reflection_warn     WARN  EXCESS_PHASE_DO_NOT_EQ     speaker behind a workbench whose reflection is louder than the shadowed direct sound
  positive_eq_boost_fail                    FAIL  EXCESS_PHASE_DO_NOT_EQ     the wall null again, with a proposed boost of 6 dB into it
  excessive_delay_fail                      FAIL  CROSSOVER_EXCESS_GD_WARN   subwoofer 27.5 ms behind the mains, with all of it put into the delay of the mains
exit 0
```

`eligibility` gives the short answer for one of them and `analyze` the full one with curves. For your own room, go to
[your own measurement](#your-own-measurement).

## Five garage problems

### 1. A 54 Hz boom between concrete walls: cut it

One bass note is much louder than the others and hangs on. This calculates a room mode of 10 dB at 54 Hz, 2 m from the speaker, and pipes it in as if
it were measured:

```sh
python3 - <<'EOF' | python3 -m garage_audio.excess_phase_engine eligibility --input -; echo "exit $?"
import cmath, json, math
points = []
for k in range(479):
    f = 20 * 2 ** (k / 48)
    s, a = 1j * f / 54, 10 ** (10 / 40)
    h = (s * s + s * a / 7 + 1) / (s * s + s / a / 7 + 1) * cmath.exp(-2j * math.pi * f * 0.0058)
    points.append([f, 20 * math.log10(abs(h)), math.degrees(cmath.phase(h))])
print(json.dumps({'name': 'garage 54 Hz mode', 'points': points}))
EOF
```

```text
EQ eligibility: PASS
  Measurement      garage 54 Hz mode
  Points           479, 20 to 19897 Hz
  Time of flight   5.80 ms, removed
Safety:
  [PASS] SAFETY_BOUNDS_OK: All gains, delays, levels and the play cap are within the safe bounds.
Anomalies:
  [PASS] MINIMUM_PHASE_CUT_EQ_SAFE: peak at 54.17 Hz, +9.5 dB, excess phase turn 0 deg, excess delay 0.9 ms
         The phase follows from the level, so a cut corrects the level and the ringing together.
Recommended cuts:
  - 54.2 Hz, Q 7.33, -9.5 dB
Read-only: nothing was changed. Recommended filters only cut. Turn the volume down before you change a filter or a delay, and measure again afterwards.
exit 0
```

The excess phase does not turn, so the boom is minimum phase: the cut that flattens the level also takes away the ringing. The cut is a little
smaller than the mode, as the height is counted from the smoothed level around it. Apply it, measure again, and only then decide about more. A
long room often has several modes, as in this preset, shown in full:

```sh
python3 -m garage_audio.excess_phase_engine analyze --preset concrete_garage_modal_peak_eq_safe; echo "exit $?"
```

```text
Excess phase: PASS
  Measurement      concrete_garage_modal_peak_eq_safe
  Points           479, 20 to 19897 Hz
  Time of flight   7.31 ms, removed
  Excess delay     1.17 ms at 57.39 Hz, 0.09 of the threshold; above it in 0 % of the octaves
  Total delay      43.84 ms at 57.39 Hz, 3.41 of the threshold; above it in 4 % of the octaves
    32.21 to 35.64 Hz: up to 54.70 ms
    54.96 to 59.07 Hz: up to 43.84 ms
    85.99 to 91.1 Hz: up to 21.86 ms
       Hz       dB  min deg  exc deg total ms   min ms   exc ms limit ms
     20.0    -7.79   112.71    12.99     5.57     2.97     2.60    20.00
     24.8    -4.91   108.46     9.98     2.43     1.16     1.26    19.06
     31.3     0.64   110.20     7.76     4.94     4.25     0.69    18.06
     40.0     0.15    55.66     5.99    -3.31    -3.74     0.43    17.00
     49.7     1.49    69.38     4.79    -4.45    -4.72     0.27    14.52
     62.6     3.41    10.14     3.78    -2.65    -2.81     0.15    11.87
     80.0     2.27    33.18     2.96    -3.04    -3.13     0.10     9.06
     99.3     1.47    -5.82     2.39    -2.12    -2.19     0.06     6.57
    125.2     0.15     3.23     1.90    -0.26    -0.30     0.04     5.69
    160.0     0.02     4.53     1.49     0.02    -0.01     0.03     4.81
    198.7     0.00     4.26     1.21     0.05     0.03     0.02     4.03
    250.3     0.00     3.64     0.97     0.04     0.03     0.01     3.20
    315.4     0.00     2.98     0.78     0.03     0.02     0.01     2.80
    397.4     0.00     2.37     0.64     0.02     0.02     0.00     2.40
    500.7     0.00     1.84     0.53     0.01     0.01     0.00     2.00
    630.8     0.00     1.39     0.45     0.01     0.01     0.00     1.83
    794.8     0.00     1.00     0.39     0.01     0.01     0.00     1.67
   1001.4     0.00     0.66     0.35     0.00     0.00     0.00     1.50
   1243.6     0.00     0.37     0.33     0.00     0.00     0.00     1.50
   1589.6     0.00     0.07     0.33     0.00     0.00     0.00     1.50
   2002.7     0.00    -0.22     0.35     0.00     0.00     0.00     1.50
   2487.1     0.00    -0.50     0.38     0.00     0.00     0.00     1.50
   3133.6     0.00    -0.84     0.43     0.00     0.00     0.00     1.50
   4005.5     0.00    -1.25     0.51     0.00     0.00     0.00     1.50
   4974.2     0.00    -1.68     0.60     0.00     0.00     0.00     1.66
   6267.2    -0.01    -2.27     0.70     0.00     0.00     0.00     1.82
   8011.0    -0.02    -3.07     0.82     0.00     0.00     0.00     2.00
   9948.5    -0.04    -4.02     0.90     0.00     0.00     0.00     2.00
  12534.3    -0.10    -5.38     0.88     0.00     0.00     0.00     2.00
  16021.9    -0.26    -7.27     0.53     0.00     0.00     0.00     2.00
  19897.0    -0.60    -8.87    -0.77     0.00     0.00     0.00     2.00
Safety:
  [PASS] SAFETY_BOUNDS_OK: All gains, delays, levels and the play cap are within the safe bounds.
Anomalies:
  [PASS] MINIMUM_PHASE_CUT_EQ_SAFE: peak at 34.13 Hz, +4.7 dB, excess phase turn 0 deg, excess delay 1.3 ms
         The phase follows from the level, so a cut corrects the level and the ringing together.
  [PASS] MINIMUM_PHASE_CUT_EQ_SAFE: peak at 57.39 Hz, +7.9 dB, excess phase turn 0 deg, excess delay 1.2 ms
         The phase follows from the level, so a cut corrects the level and the ringing together.
  [PASS] MINIMUM_PHASE_CUT_EQ_SAFE: peak at 88.51 Hz, +5.7 dB, excess phase turn 0 deg, excess delay 0.6 ms
         The phase follows from the level, so a cut corrects the level and the ringing together.
Recommended cuts:
  - 34.1 Hz, Q 9.37, -4.7 dB
  - 57.4 Hz, Q 8.62, -7.9 dB
  - 88.5 Hz, Q 9.46, -5.7 dB
Assumptions:
  - The thresholds are a rule of thumb. For the bass they are extrapolated from tests at higher frequencies.
  - The response outside of the measured band is extrapolated, so the outermost 1/6 octave at both ends is not judged.
  - One measurement is one position. A cut that is safe here can be wrong one seat further; measure several.
  - The distances are estimates for a single boundary at 343 m/s.
Read-only: nothing was changed. Recommended filters only cut. Turn the volume down before you change a filter or a delay, and measure again afterwards.
exit 0
```

The **total** delay is 3.41 times the threshold, but the **excess** delay only 0.09 of it. All of that ringing belongs to the modes, and EQ can treat it.

### 2. A null from the wall behind the speaker: move it

The speaker is 0.9 m in front of bare concrete. At about 90 Hz the reflection comes back half a period late and cancels the direct sound:

```sh
python3 -m garage_audio.excess_phase_engine eligibility --preset sbir_wall_null_excess_phase_warn; echo "exit $?"
```

```text
EQ eligibility: WARN
  Measurement      sbir_wall_null_excess_phase_warn
  Points           479, 20 to 19897 Hz
  Time of flight   8.71 ms, removed
Safety:
  [PASS] SAFETY_BOUNDS_OK: All gains, delays, levels and the play cap are within the safe bounds.
Anomalies:
  [WARN] EXCESS_PHASE_DO_NOT_EQ: dip at 88.51 Hz, -20.5 dB, excess phase turn -287 deg, excess delay 111.0 ms
         The excess phase turns, so this is a cancellation: more level also makes the reflection louder. Never boost it.
  [PASS] MINIMUM_PHASE_CUT_EQ_SAFE: peak at 177 Hz, +4.2 dB, excess phase turn 9 deg, excess delay 0.5 ms
         The phase follows from the level, so a cut corrects the level and the ringing together.
Recommended cuts:
  - 177 Hz, Q 2.33, -4.2 dB
Remedies without EQ:
  - placement: A single boundary cancels 88.51 Hz from about 0.97 m away, a quarter of the wavelength. Move the speaker or the seat well away from that, by 0.48 m or more, or put the speaker flush to the wall.
  - absorption: Put broadband absorption at the point of reflection. It works fully from about 0.97 m of depth including the air gap, and partly with less.
  - delay_alignment: Only if two speakers with their own delays cancel here: they are half a period or 5.6 ms apart. Delay the one that is early and check its polarity.
Dips to leave alone:
  - 269.1 Hz, -27.5 dB
  - 452.5 Hz, -14.2 dB
  - 640 Hz, -9.3 dB
  - 818.1 Hz, -6.9 dB
  - 1016 Hz, -5.4 dB
  - 1208 Hz, -4.2 dB
  - 1396 Hz, -3.7 dB
Read-only: nothing was changed. Recommended filters only cut. Turn the volume down before you change a filter or a delay, and measure again afterwards.
exit 0
```

The excess phase turns by 287 degrees. A boost raises the direct sound **and** the reflection, so they still cancel. What helps is the
quarter-wave rule, `distance = 343 / (4 * f)`: at 88.51 Hz that is 0.97 m, close to the 0.9 m of the preset. Put the speaker flush to
the wall, which moves the null far up to where absorption works, or move it well away. The peak at 177 Hz is a separate matter and may be cut.

This is what happens if you try the boost all the same:

```sh
python3 -m garage_audio.excess_phase_engine eligibility --preset sbir_wall_null_excess_phase_warn --peq 88.5:4:6; echo "exit $?"
```

```text
EQ eligibility: FAIL
  Measurement      sbir_wall_null_excess_phase_warn
  Points           479, 20 to 19897 Hz
  Time of flight   8.71 ms, removed
Safety:
  [FAIL] POSITIVE_GAIN_FORBIDDEN: The filter at 88.5 Hz boosts by 6 dB. Only cuts are allowed, 0 dB at most. A boost cannot fill a cancellation, and it takes headroom and heats the voice coils.
Anomalies:
  [WARN] EXCESS_PHASE_DO_NOT_EQ: dip at 88.51 Hz, -20.5 dB, excess phase turn -287 deg, excess delay 111.0 ms
         The excess phase turns, so this is a cancellation: more level also makes the reflection louder. Never boost it.
  [PASS] MINIMUM_PHASE_CUT_EQ_SAFE: peak at 177 Hz, +4.2 dB, excess phase turn 9 deg, excess delay 0.5 ms
         The phase follows from the level, so a cut corrects the level and the ringing together.
Recommended cuts:
  - 177 Hz, Q 2.33, -4.2 dB
Remedies without EQ:
  - placement: A single boundary cancels 88.51 Hz from about 0.97 m away, a quarter of the wavelength. Move the speaker or the seat well away from that, by 0.48 m or more, or put the speaker flush to the wall.
  - absorption: Put broadband absorption at the point of reflection. It works fully from about 0.97 m of depth including the air gap, and partly with less.
  - delay_alignment: Only if two speakers with their own delays cancel here: they are half a period or 5.6 ms apart. Delay the one that is early and check its polarity.
Dips to leave alone:
  - 269.1 Hz, -27.5 dB
  - 452.5 Hz, -14.2 dB
  - 640 Hz, -9.3 dB
  - 818.1 Hz, -6.9 dB
  - 1016 Hz, -5.4 dB
  - 1208 Hz, -4.2 dB
  - 1396 Hz, -3.7 dB
Read-only: nothing was changed. Recommended filters only cut. Turn the volume down before you change a filter or a delay, and measure again afterwards.
exit 1
```

### 3. A ported subwoofer that rings at 28 Hz: check the protection and the tuning

The box plays deep, but kick drums have a tail:

```sh
python3 -m garage_audio.excess_phase_engine eligibility --preset ported_sub_high_gd_28hz_warn; echo "exit $?"
```

```text
EQ eligibility: WARN
  Measurement      ported_sub_high_gd_28hz_warn
  Points           479, 20 to 19897 Hz
  Time of flight   5.81 ms, removed
Safety:
  [PASS] SAFETY_BOUNDS_OK: All gains, delays, levels and the play cap are within the safe bounds.
Anomalies:
  [WARN] PORTED_SUB_GD_RINGING_WARN: group_delay at 23.44 Hz, -6.0 dB, excess phase turn -19 deg, excess delay 7.4 ms
         30.7 ms of group delay near the port tuning of 28 Hz. The port rings on after the note.
Remedies without EQ:
  - subsonic_hpf: Use a subsonic high-pass at 21 Hz or a little below, of the lowest order that still protects the driver. One right at the tuning adds more delay.
  - tuning_check: Check the port tuning with an impedance or near-field measurement; it should be 28 Hz. A lower tuning moves the delay to where less music is.
  - sealed_comparison: Measure once with the port plugged, at low level. A sealed box has about half the delay.
Read-only: nothing was changed. Recommended filters only cut. Turn the volume down before you change a filter or a delay, and measure again afterwards.
exit 0
```

A box is minimum phase, so this class looks at the **total** delay. It is only judged with `--enclosure-type ported` and `--fb-hz`. **Never take the
subsonic high-pass out to improve the number**: below the tuning, nothing else holds the cone. See
[subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md).

### 4. A subwoofer that is late at the crossover: align it

Subwoofer and mains each sound fine alone, but together the bass is thin around 80 Hz:

```sh
python3 -m garage_audio.excess_phase_engine eligibility --preset misaligned_sub_crossover_excess_gd_warn; echo "exit $?"
```

```text
EQ eligibility: WARN
  Measurement      misaligned_sub_crossover_excess_gd_warn
  Points           479, 20 to 19897 Hz
  Time of flight   6.41 ms, removed
Safety:
  [PASS] SAFETY_BOUNDS_OK: All gains, delays, levels and the play cap are within the safe bounds.
Anomalies:
  [WARN] CROSSOVER_EXCESS_GD_WARN: dip at 67.27 Hz, -4.7 dB, excess phase turn -108 deg, excess delay 33.1 ms
         Subwoofer and mains do not arrive together at the crossover. Never boost this.
Remedies without EQ:
  - delay_alignment: The subwoofer is about 8.9 ms late, if this is an LR4 crossover. Delay the main branch, and measure the sum again.
  - crossover_check: Check that both sides use the same slope and corner, and measure once with the polarity of the subwoofer inverted. The one with less level at the crossover is wrong.
Read-only: nothing was changed. Recommended filters only cut. Turn the volume down before you change a filter or a delay, and measure again afterwards.
exit 0
```

The preset is 9 ms late and the engine finds 8.9 ms. Sound that is late cannot be made earlier, so the **mains** have to wait. The estimate
assumes an LR4 crossover; if the response does not fit one, no delay is suggested. Without `--crossover-hz` such a dip is treated as an
ordinary cancellation.

The runtime takes 0 to 20 ms of delay. For more than that, the suggestion is capped and says so, and a larger proposed delay fails:

```sh
python3 -m garage_audio.excess_phase_engine eligibility --preset excessive_delay_fail; echo "exit $?"
```

```text
EQ eligibility: FAIL
  Measurement      excessive_delay_fail
  Points           479, 20 to 19897 Hz
  Time of flight   6.41 ms, removed
Safety:
  [FAIL] UNSAFE_DELAY_OUT_OF_RANGE: main_delay_ms of 27.5 ms is outside of 0.0 to 20.0 ms.
Anomalies:
  [WARN] CROSSOVER_EXCESS_GD_WARN: group_delay at 58.23 Hz, -2.4 dB, excess phase turn -660 deg, excess delay 53.1 ms
         The excess delay is audible at the crossover of subwoofer and mains.
Remedies without EQ:
  - delay_alignment: The subwoofer is about 27.2 ms late, if this is an LR4 crossover. Delay the main branch, and measure the sum again. The full 27.2 ms exceed the 20.0 ms runtime cap, so the delay is capped at 20.0 ms; move the speakers for the rest.
  - crossover_check: Check that both sides use the same slope and corner, and measure once with the polarity of the subwoofer inverted. The one with less level at the crossover is wrong.
Dips to leave alone:
  - 89.8 Hz, -10.8 dB
Read-only: nothing was changed. Recommended filters only cut. Turn the volume down before you change a filter or a delay, and measure again afterwards.
exit 1
```

### 5. A comb filter from the workbench: change the geometry

The speaker stands behind a workbench. The bench shadows the direct sound, and what bounces off its top is louder:

```sh
python3 -m garage_audio.excess_phase_engine eligibility --preset comb_filter_workbench_reflection_warn; echo "exit $?"
```

```text
EQ eligibility: WARN
  Measurement      comb_filter_workbench_reflection_warn
  Points           479, 20 to 19897 Hz
  Time of flight   4.41 ms, removed
Safety:
  [PASS] SAFETY_BOUNDS_OK: All gains, delays, levels and the play cap are within the safe bounds.
Anomalies:
  [WARN] EXCESS_PHASE_DO_NOT_EQ: dip at 364.4 Hz, -15.4 dB, excess phase turn -259 deg, excess delay 15.3 ms
         The excess phase turns, so this is a cancellation: more level also makes the reflection louder. Never boost it.
  [WARN] EXCESS_PHASE_DO_NOT_EQ: peak at 718.4 Hz, +4.1 dB, excess phase turn 51 deg, excess delay 0.2 ms
         This peak is part of an interference pattern and moves with the position. Do not equalize it.
  [WARN] EXCESS_PHASE_DO_NOT_EQ: dip at 1092 Hz, -22.4 dB, excess phase turn -304 deg, excess delay 17.4 ms
         The excess phase turns, so this is a cancellation: more level also makes the reflection louder. Never boost it.
  [PASS] MINIMUM_PHASE_CUT_EQ_SAFE: peak at 1458 Hz, +3.0 dB, excess phase turn 4 deg, excess delay 0.1 ms
         The phase follows from the level, so a cut corrects the level and the ringing together. The runtime takes no peaking filter above 1000 Hz.
  [PASS] MINIMUM_PHASE_CUT_EQ_SAFE: peak at 2184 Hz, +3.4 dB, excess phase turn 3 deg, excess delay 0.0 ms
         The phase follows from the level, so a cut corrects the level and the ringing together. The runtime takes no peaking filter above 1000 Hz.
  [PASS] MINIMUM_PHASE_CUT_EQ_SAFE: peak at 2915 Hz, +3.2 dB, excess phase turn 0 deg, excess delay 0.0 ms
         The phase follows from the level, so a cut corrects the level and the ringing together. The runtime takes no peaking filter above 1000 Hz.
  [PASS] MINIMUM_PHASE_CUT_EQ_SAFE: peak at 3673 Hz, +3.1 dB, excess phase turn 0 deg, excess delay 0.0 ms
         The phase follows from the level, so a cut corrects the level and the ringing together. The runtime takes no peaking filter above 1000 Hz.
Remedies without EQ:
  - placement: A single boundary cancels 364.4 Hz from about 0.24 m away, a quarter of the wavelength. Move the speaker or the seat well away from that, by 0.12 m or more, or put the speaker flush to the wall.
  - absorption: Put broadband absorption at the point of reflection. It works fully from about 0.24 m of depth including the air gap, and partly with less.
  - delay_alignment: Only if two speakers with their own delays cancel here: they are half a period or 1.4 ms apart. Delay the one that is early and check its polarity.
  - placement: A single boundary cancels 1092 Hz from about 0.08 m away, a quarter of the wavelength. Move the speaker or the seat well away from that, by 0.04 m or more, or put the speaker flush to the wall.
  - absorption: Put broadband absorption at the point of reflection. It works fully from about 0.08 m of depth including the air gap, and partly with less.
  - delay_alignment: Only if two speakers with their own delays cancel here: they are half a period or 0.5 ms apart. Delay the one that is early and check its polarity.
Dips to leave alone:
  - 1810 Hz, -25.5 dB
  - 2560 Hz, -18.0 dB
  - 3272 Hz, -11.5 dB
  - 4064 Hz, -8.1 dB
  - 4763 Hz, -6.4 dB
  - 5503 Hz, -4.8 dB
  - 6267 Hz, -3.9 dB
  - 7035 Hz, -3.2 dB
Read-only: nothing was changed. Recommended filters only cut. Turn the volume down before you change a filter or a delay, and measure again afterwards.
exit 0
```

Regular peaks and dips over many octaves are a comb. Raise the speaker, tilt it, or put absorption on the bench. Do not chase the teeth with
filters, not even those marked as safe: the classes judge one position, and the comb moves with your head. The runtime takes no peaking filter
above 1000 Hz anyway, so none is recommended here.

## Your own measurement

Export frequency, level and **phase** of one sweep at the listening position. The phase must come from a measurement with a fixed time reference; a
level curve alone is not enough. Write it as JSON:

```json
{
  "name": "left seat",
  "crossover_hz": 80,
  "enclosure_type": "ported",
  "fb_hz": 28,
  "points": [[20.0, -7.8, 112.7], [20.3, -7.6, 110.9]]
}
```

This shows only two points; a real file needs at least 16 over an octave, and about 48 per octave are good. Then:

```sh
python3 -m garage_audio.excess_phase_engine analyze --input measurement.json
```

1. Read `Safety` first. A `FAIL` there concerns settings that you proposed, not the room.
2. Treat everything marked `EXCESS_PHASE_DO_NOT_EQ` or `CROSSOVER_EXCESS_GD_WARN` by moving, absorbing or aligning, and measure again.
3. Apply the recommended cuts last, at low volume, and check them at a second and third position.

### Input fields

| Field | Values |
|---|---|
| `points` | List of `[freq_hz, mag_db, phase_deg]`, or of objects with these names |
| `freq_hz`, `mag_db`, `phase_deg` | Three lists of equal length instead of `points` |
| `name` | 1 to 64 printable ASCII characters |
| `crossover_hz` | 30 to 500 |
| `enclosure_type`, `fb_hz` | `sealed` or `ported`; the tuning, 10 to 120, is required for `ported` |
| `remove_propagation_delay` | `true` (default) or `false` |
| `eq_filters` | Up to 16 objects with `freq_hz`, `q` and `gain_db` |
| `delay_ms`, or any name that ends with `_delay_ms` | See the [bounds](#hard-electrical-and-acoustic-safety-bounds) |
| `limiter_dbfs`, `sweep_ceiling_dbfs`, `identify_ceiling_dbfs`, `play_cap_min` | See the [bounds](#hard-electrical-and-acoustic-safety-bounds) |

Frequencies go from 20 to 20000 Hz and must rise by at least one part in a million from point to point. There may be 16 to 8192 points, levels from
-200 to 200 dB, and wrapped or unwrapped phase. The JSON may have at most 1 MiB and 24 levels of nesting. `NaN`, infinite values, `true` or `false` in the place of a
number, unknown fields and double keys are refused with exit status 2.

## How it works

1. **Time of flight.** Sound needs about 2.9 ms per meter, which turns the phase many times and is inaudible. The delay common to the frequencies
   above 1 kHz is estimated and taken out. `--keep-propagation-delay` leaves it in the curves; the classes do not change.
2. **Unwrapping.** A measured phase jumps between -180 and 180 degrees. Whole turns are added so that no step is larger than half a turn. This is
   done without the time of flight, so that a coarse measurement does not lose turns.
3. **Minimum phase.** In a minimum-phase system the level determines the phase. Bode's gain-phase integral, a form of the Hilbert transform,
   calculates it from the slope of the level over log frequency.
4. **Excess phase.** This is the rest: `phi_total = phi_min + phi_excess`.
5. **Group delay.** Each part has its delay, `tau = -d(phi) / d(omega)`, and these add up too: `tau_total = tau_min + tau_excess`.
6. **Classes.** A peak or dip counts from 3 dB. If the excess phase turns by 45 degrees or more inside it, or by 20 degrees with an audible excess delay, it
   is no longer minimum phase.

A detail that surprises many: **a reflection that is weaker than the direct sound is still minimum phase**, however deep its dip looks. Only a stronger one
turns the excess phase. Weaker ones are listed under `Dips to leave alone`, because a system that only cuts does not fill dips. So the advice for a dip
is always the same: do not boost it.

### When delay becomes audible

```sh
python3 -m garage_audio.excess_phase_engine thresholds; echo "exit $?"
```

```text
Audibility threshold of group delay, rule of thumb after Blauert and Laws, and Flanagan; extrapolated below 500 Hz
       Hz       ms   cycles
       20    20.00     0.40
       25    19.03     0.48
     31.5    18.03     0.57
       40    17.00     0.68
       50    14.44     0.72
       63    11.79     0.74
       80     9.06     0.72
      100     6.50     0.65
      125     5.70     0.71
      160     4.81     0.77
      200     4.00     0.80
      250     3.20     0.80
      315     2.80     0.88
      400     2.39     0.95
      500     2.00     1.00
      630     1.83     1.15
      800     1.66     1.33
     1000     1.50     1.50
     1250     1.50     1.88
     1600     1.50     2.40
     2000     1.50     3.00
     2500     1.50     3.75
     3150     1.50     4.72
     4000     1.50     6.00
     5000     1.66     8.30
     6300     1.83    11.51
     8000     2.00    16.00
    10000     2.00    20.00
    12500     2.00    25.00
    16000     2.00    32.00
    20000     2.00    40.00
exit 0
```

The ear forgives much more delay in the bass than around 1 to 4 kHz, so 10 ms are fine at 40 Hz and far too much at 1 kHz. The values are a **rule of
thumb** after Blauert and Laws (1978) and Flanagan. Those tests were done mostly above 500 Hz; the bass is extrapolated. Read 0.95 and 1.05 of the
threshold as the same result.

## Hard electrical and acoustic safety bounds

No option relaxes these. All limits are inclusive, except that the play cap must be above 0.

| Setting | Allowed | Finding outside of it | Why |
|---|---|---|---|
| EQ gain | at most 0.0 dB | `POSITIVE_GAIN_FORBIDDEN` | A boost takes headroom and heats voice coils |
| Any delay | 0.0 to 20.0 ms | `UNSAFE_DELAY_OUT_OF_RANGE` | This is what the runtime takes |
| Limiter ceiling | -12.0 to -0.1 dBFS | `LIMITER_CEILING_OUT_OF_RANGE` | Above it, peaks can clip |
| Measurement sweep | at most -12.0 dBFS | `SWEEP_CEILING_EXCEEDED` | Protects tweeters and ears |
| Identify tone | at most -20.0 dBFS | `IDENTIFY_CEILING_EXCEEDED` | A test tone starts suddenly and should startle nobody |
| Play cap | above 0, up to 240 min | `PLAY_CAP_EXCEEDED` | Nothing plays on unattended |

If all hold, the finding is `SAFETY_BOUNDS_OK`. A setting that is not given is taken at a safe default and is **not checked on your system**. The engine
recommends at most 6 cuts, each from -12 to 0 dB, Q 0.5 to 10 and 20 to 1000 Hz.

### Exit status

| Status | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`: a safety bound is broken. With `--all`, at least one preset failed |
| 2 | Invalid values, an unreadable file or wrong arguments |

`WARN` is 0 on purpose: a null is a fact about the room and no error. Scripts that need the difference read `verdict` from the JSON.

The status stays the same if the reader stops early, as `head` does, and there is no traceback:

```sh
python3 -m garage_audio.excess_phase_engine analyze --preset positive_eq_boost_fail --json | head -n 1; echo "exit ${PIPESTATUS[0]}"
```

```text
{
exit 1
```

A refused value gives one line on stderr, and with `--json` also an object on stdout:

```sh
python3 -m garage_audio.excess_phase_engine analyze --preset clean_sealed_room_min_phase --delay-ms nan --json 2>/dev/null; echo "exit $?"
```

```text
{
  "ok": false,
  "error": {
    "code": "invalid_argument",
    "message": "delay_ms: must be a finite number"
  }
}
exit 2
```

## Commands

| Command | Prints |
|---|---|
| `analyze` | Phase and group delay with curves, safety and classes |
| `eligibility` | Only the safety findings, the classes and what to do |
| `thresholds` | The audibility threshold; `--freq HZ` for one frequency |
| `presets` | The presets with their expected verdict and class |

All of them take `--json` and `--help`. `analyze` and `eligibility` need exactly one of `--preset NAME`, `--all` and `--input PATH`, where `-` is stdin. Their
other options replace the values of the input:

```sh
python3 -m garage_audio.excess_phase_engine analyze --help; echo "exit $?"
```

```text
usage: python3 -m garage_audio.excess_phase_engine analyze [-h]
                                                           (--preset NAME |
                                                           --all |
                                                           --input PATH)
                                                           [--crossover-hz N]
                                                           [--fb-hz N]
                                                           [--delay-ms N]
                                                           [--sub-delay-ms N]
                                                           [--main-delay-ms N]
                                                           [--limiter-dbfs N]
                                                           [--sweep-ceiling-dbfs N]
                                                           [--identify-ceiling-dbfs N]
                                                           [--play-cap-min N]
                                                           [--enclosure-type NAME]
                                                           [--peq FREQ:Q:GAIN_DB]
                                                           [--keep-propagation-delay]
                                                           [--json]

phase and group delay in full, with safety and eligibility

options:
  -h, --help            show this help message and exit
  --preset NAME         clean_sealed_room_min_phase,
                        concrete_garage_modal_peak_eq_safe,
                        sbir_wall_null_excess_phase_warn,
                        ported_sub_high_gd_28hz_warn,
                        misaligned_sub_crossover_excess_gd_warn,
                        comb_filter_workbench_reflection_warn,
                        positive_eq_boost_fail, excessive_delay_fail
  --all                 all presets
  --input PATH          JSON file with the measurement, or - for stdin
  --crossover-hz N      crossover of subwoofer and mains
  --fb-hz N             port tuning
  --delay-ms N          proposed delay, 0 to 20
  --sub-delay-ms N      proposed delay of the subwoofer, 0 to 20
  --main-delay-ms N     proposed delay of the mains, 0 to 20
  --limiter-dbfs N      limiter ceiling, -12.0 to -0.1
  --sweep-ceiling-dbfs N
                        level of the measurement sweep, at most -12
  --identify-ceiling-dbfs N
                        level of the identify tone, at most -20
  --play-cap-min N      play cap, at most 240
  --enclosure-type NAME
                        sealed or ported
  --peq FREQ:Q:GAIN_DB  a proposed cut; repeat it for more, they replace those
                        of the input
  --keep-propagation-delay
                        leave the time of flight in the curves
  --json                print JSON

Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments. With
--all, 1 if any fails.
exit 0
```

## JSON report

```sh
python3 -m garage_audio.excess_phase_engine thresholds --freq 54 --json; echo "exit $?"
```

```text
{
  "schema_version": 1,
  "kind": "group_delay_thresholds",
  "basis": "rule of thumb after Blauert and Laws, and Flanagan; extrapolated below 500 Hz",
  "thresholds": [
    {
      "freq_hz": 54.0,
      "threshold_ms": 13.561028,
      "cycles": 0.732296
    }
  ]
}
exit 0
```

`analyze --json` and `eligibility --json` print these fields:

| Field | Content |
|---|---|
| `schema_version`, `kind` | `1`, and `excess_phase` or `eq_eligibility` |
| `applied`, `live_sound_changed` | Always `false` |
| `name`, `verdict`, `ok` | The label, `PASS`, `WARN` or `FAIL`, and whether nothing failed |
| `summary` | Points, time of flight, the worst excess and total delay with frequency and ratio to the threshold, and the number in each class |
| `findings` | `code`, `severity`, `message`, `field` and `value` of each safety check |
| `eligibility.anomalies` | `classification`, `severity`, `kind`, frequencies, level, Q, excess turn, delays, `reason`, `peq` and `remedies` |
| `eligibility.minimum_phase_dips` | Dips to leave alone |
| `eligibility.peq_recommendations` | `freq_hz`, `q` and `gain_db`, never above 0 dB |
| `eligibility.remedies`, `eligibility.notes` | What to do without EQ, and what was not judged |
| `max_eq_gain_db` | Always `0.0` |
| `audibility`, `curves` | Only with `analyze`: the bands above the threshold, and all phases and delays per point |
| `assumptions`, `safety_note` | What is taken for granted |

With `--all`, the `kind` is `all_presets` and the reports are in `reports`.

### From Python

```sh
python3 - <<'EOF'
from garage_audio.excess_phase_engine import analyze_excess_phase, preset_payload

report = analyze_excess_phase(preset_payload('sbir_wall_null_excess_phase_warn'))
print(report.verdict)
for item in report.eligibility.anomalies:
    print(f'{item.freq_hz:.1f} Hz', item.classification, item.peq)
EOF
```

```text
WARN
88.5 Hz EXCESS_PHASE_DO_NOT_EQ None
177.0 Hz MINIMUM_PHASE_CUT_EQ_SAFE PeqFilter(freq_hz=177.0, q=2.33, gain_db=-4.2)
```

A value that cannot be used raises `ExcessPhaseEngineError`, a `ValueError` with a stable `code`.

## Limits

- **One measurement is one position.** A cut that is right in one seat can be wrong in the next. Measure several before you decide.
- **The ends of the band are uncertain.** The level outside is extrapolated, so the outermost 1/6 octave at both ends is not judged for delay, and anomalies there are marked.
- **Distances are estimates** for a single boundary at 343 m/s. In a real garage floor, ceiling and door reflect as well.
- **Noise and coarse points hide things.** What is too narrow for the measurement is noted and not judged.
- **A `PASS` is no promise of good sound.** It means that no stated bound is broken, and that nothing was found that EQ cannot treat.
