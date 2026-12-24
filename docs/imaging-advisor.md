# Imaging advisor

The imaging advisor answers three questions about two speakers and a seat in a rectangular room: which early reflections
colour the sound and where to treat them, how alike both channels are at the seat, and whether a finished report can be
trusted. The code is in `garage_audio/imaging_advisor.py` (standard library only). There are four ways to use it:

- **Command:** `garage-audio imaging reflections`, `garage-audio imaging symmetry` and `garage-audio imaging audit`. Each
  reads one JSON object from a file, or from standard input with `-`, and prints a summary, or with `--json` the whole
  result. The exit status is 0 for a calculated report, whatever its verdict; 1 if the audit fails, or if the file cannot be
  read or is not JSON; and 2 for a usage error or a refused value.
- **Agent harness operations:** `imaging.early_reflections`, `imaging.stereo_symmetry` and `imaging.audit_plan`. MCP
  clients call them through `garage_operation`, with the name as `operation` and the arguments as `args`. They need an
  operator session. The [API contract](../API_CONTRACT.md#stereo-imaging-operations) lists the arguments and results.
- **Ops MCP tools:** `imaging_mirror_points` for the early reflections, `imaging_comb_filter` for the stereo symmetry, and
  `imaging_plan_audit` ([MCP guide](guides/mcp.md#speaker-coverage-stereo-imaging-and-phase)).
- **Python:** see [below](#from-python).

All of them are read-only.

To choose the positions in the first place, use the [placement advisor](placement-advisor.md); for treating the whole room,
the [treatment planner](treatment-planner.md); for room modes, [room acoustics](room-acoustics.md).

## Safety

- **Read-only.** It plays nothing, records nothing, opens no file, device or network connection and applies nothing. Every
  result has `"applied": false` and `"live_sound_changed": false`.
- **A comb filter null is never boosted.** The reflection grows with the direct sound, so an equalizer cannot fill the null;
  it only costs headroom. Move or treat something instead.
- **Level advice only turns down.** A trim is never above 0 dB.
- **Delays are never negative.** The earlier speaker is delayed; the later one is left alone.

It calculates from the dimensions you give it and measures nothing. Whether to act on the advice is up to you.

## Coordinates

All positions are in metres, seen from the seat, facing the speakers:

| Field | From | Runs along |
|---|---|---|
| `x_m` | The left wall | The width |
| `y_m` | The front wall, which is the wall **behind the speakers** | The length |
| `z_m` | The floor | The height |

A speaker position is its acoustic centre. The listener position is the middle of the head at ear height.

## Input

Both analysis functions take one object:

| Field | Limits |
|---|---|
| `room.length_m`, `room.width_m` | 1.5 to 30 m |
| `room.height_m` | 1.8 to 12 m |
| `speakers.left`, `speakers.right`, `listener` | An object with `x_m`, `y_m` and `z_m`, at least 0.05 m from every surface |
| `workbench_height_m` | Optional, from 0.05 m to 0.05 m below the ceiling. Height of the top of a workbench or desk. Only for `analyze_early_reflections` |
| `absorption` | Optional object: the absorption of any of the surfaces below, 0 (reflects all) to 1 (absorbs all) |
| `speed_of_sound_mps` | Optional, 300 to 400 m/s, default 343 |

The left speaker must have the smaller `x_m`, and the listener a larger `y_m` than both speakers. The speakers must be more
than 0.3 m apart, and the listener more than 0.3 m from each of them. A text, `true`, NaN, an infinity, a missing or an
unknown field is refused with an `ImagingAdvisorError`; `error_payload(error)` turns that into `code` and `message`.

Absorption is a share of the energy. Without a value, a bare garage is assumed:

| Surface | Default | Typical of |
|---|---|---|
| `left_wall` | 0.05 | Painted concrete or drywall |
| `right_wall` | 0.05 | Painted concrete or drywall |
| `front_wall` | 0.05 | Painted concrete or drywall |
| `back_wall` | 0.05 | Painted concrete or drywall |
| `floor` | 0.03 | Bare concrete |
| `ceiling` | 0.05 | Drywall |
| `workbench` | 0.10 | A wooden top |

## Early reflections

`analyze_early_reflections(payload)` finds the first reflection of each speaker at the four walls, the floor, the ceiling
and, if given, the workbench. The workbench is modelled only for a speaker that is above it, and only if the ears are above
it too; otherwise a warning says so. It is assumed to reach the mirror points.

| Output | Meaning |
|---|---|
| `reflections` | One entry for each speaker and surface, with the fields below |
| `prioritized` | The reflections worth treating, [loudest first](#prioritized-reflections), with `rank` and `recommendations` |
| `verdict` | `comb_filtering_risk`, `early_reflections_present` or `well_controlled` |
| `summary` | A text, the number of reflections, the number in each Haas zone and the `strongest` prioritized one |
| `inputs`, `absorption_used`, `speed_of_sound_mps` | What was calculated with |
| `warnings`, `notes`, `safety_rule` | Texts |

`comb_filtering_risk` means that a prioritized reflection arrives within less than 5 ms, `early_reflections_present` that
there are only later ones, `well_controlled` that there are none.

### Formulas

With the speed of sound `c` and the absorption `alpha` of the surface:

| Field | Formula |
|---|---|
| `d_direct_m` | Distance from the speaker to the listener |
| `d_ref_m` | Distance from the **image source** to the listener. The image source is the speaker mirrored at the surface: a coordinate `s` becomes `2 * plane - s` |
| `mirror_point` | Where the line from the image source to the listener crosses the surface. A mirror held there shows the speaker from the seat |
| `excess_path_m` | `d_ref - d_direct` |
| `delay_ms` | `1000 * excess_path / c` |
| `relative_level_db` | `20 * log10(d_direct / d_ref) + 10 * log10(1 - alpha)`, relative to the direct sound |
| `f_null_1_hz` | First comb filter null: `c / (2 * excess_path)`. More follow at 3, 5, 7... times that |
| `f_peak_1_hz` | First comb filter peak: `c / excess_path` |
| `cancellation_depth_db` | Level at the null: `20 * log10(1 - a)` with `a = 10 ^ (relative_level_db / 20)`, limited to -60 dB |
| `constructive_peak_db` | Level at the peak: `20 * log10(1 + a)`. A result of the reflection, not a gain to set |

At `alpha` 1 nothing is reflected: `relative_level_db` is `null` and `fully_absorbed` is `true`. With less than 1 mm of
excess path the first null is far above hearing, and `f_null_1_hz` and `f_peak_1_hz` are `null`.

### Haas zones

`haas_zone` says what a reflection with this delay does:

| Delay | `haas_zone` | Effect |
|---|---|---|
| Below 1 ms | `summing` | Merges with the direct sound: pulls the image and colours the sound |
| 1 ms to below 5 ms | `severe_comb_filtering` | Wide, clearly audible nulls in the low and middle range |
| 5 ms to below 20 ms | `early_image_shift` | Shifts or widens the image |
| 20 ms to 35 ms, both included | `spaciousness_haas_boundary` | Mostly heard as space |
| Above 35 ms | `discrete_echo` | Can be heard as an echo of its own |

The zone follows from the delay alone. The limits are rules of thumb; hearing changes gradually.

### Prioritized reflections

A reflection is listed if it arrives within 20 ms **and** has -15 dB or more, both limits included. The loudest comes first.
The recommendations are physical only: a rug, an absorber or a diffuser at the mirror point, a desk pad, or a change of
position. Treat the mirror points of both speakers alike, keep absorbers away from heaters, welding and hot exhausts, and
use fire-rated material.

## Stereo symmetry

`evaluate_stereo_symmetry(payload)` compares both channels in the middle of the head. These are differences between the
channels, not between the two ears.

| Output | Meaning |
|---|---|
| `direct_paths_m`, `delta_d_lr_m` | Both direct paths, and left minus right |
| `itd_ms` | `1000 * (left path - right path) / c`. **Positive: the right speaker arrives first** |
| `ild_db` | `20 * log10(right path / left path)`. **Positive: the left speaker is louder** |
| `earlier_speaker`, `louder_speaker` | `left`, `right` or `null` |
| `phantom_center` | `shift_direction`, towards the earlier speaker or `centre`, and `severity` |
| `stereo_angle_deg`, `angle_ok` | The angle between the speakers at the seat, seen from above. 60 degrees is ideal, 55 to 65 is fine |
| `sidewall_delays_ms`, `sidewall_levels_db` | The reflection of each speaker at its own side wall |
| `delta_t_sidewall_diff_ms`, `sidewall_level_diff_db` | Left minus right of these. The level is `null` if a side wall absorbs everything |
| `recommended_delay_ms` | 0 or more, on the earlier speaker only |
| `recommended_trim_db` | 0 or less, on the louder speaker only |
| `seat_offset_cm` | How far to move the seat sideways until both paths are equal, positive to the right. `null` if no such place is in the room |
| `verdict` | `symmetric`, `slightly_asymmetric` or `asymmetric` |

The stereo angle is the sum of `atan(sideways distance / forward distance)` of both speakers.

The worse of the two differences decides the severity:

| `severity` | From ITD | or from ILD | `verdict` |
|---|---|---|---|
| `negligible` | 0 | 0 | `symmetric` |
| `slight` | 0.1 ms | 0.5 dB | `slightly_asymmetric` |
| `moderate` | 0.3 ms | 1.5 dB | `asymmetric` |
| `severe` | 0.7 ms | 3 dB | `asymmetric` |

Side wall reflections more than 0.5 ms or 3 dB apart make the verdict at least `slightly_asymmetric`. The stereo angle gives
a warning but does not change the verdict.

**Move the seat, or use the delay and trim, not both.** They correct the same error. After moving anything, evaluate again.

## Audit

`audit_imaging_plan(payload)` calculates a report again from its `inputs` and compares every field. It takes a report, or an
object that holds one as `report`, `analysis`, `evaluation`, `early_reflections` or `stereo_symmetry`, optionally with the
common `inputs` next to it. It never raises: whatever cannot be confirmed is a violation.

The result has `ok` and `safe` (always the same), `checks`, `violations` and `warnings`. The warnings are those of the
confirmed report and do not make it unsafe.

| Check | Rejects |
|---|---|
| `structure` | Not an object, no report, missing or unknown fields, more than 50,000 values or 40 levels |
| `applied_flag` | `applied` missing or anything but `false` |
| `live_sound_flag` | `live_sound_changed` missing or anything but `false`, or a field that says something is played or written |
| `finite_numbers` | NaN, infinities and numbers beyond 1e9 |
| `eq_boosts` | A gain, boost or trim above 0 dB or that is not a number |
| `negative_delays` | A delay below 0 |
| `inputs` | Inputs that the analysis itself would refuse, or that differ from the common ones |
| `geometry` | Changed distances or mirror points |
| `reflection_delays` | Changed reflection delays |
| `reflection_levels` | Changed reflection levels |
| `comb_filter` | Changed nulls, peaks or depths |
| `haas_zones` | Changed zones or zone counts |
| `stereo_symmetry` | Changed ITD, ILD, angle or phantom centre |
| `recommendations` | Changed advice, priorities, delays, trims, seat offset or notes |
| `verdict` | A changed verdict, summary or warning |

Only rounding differences are tolerated. A passed audit means that the report is what the advisor calculates for these
inputs. It cannot tell whether the inputs describe your room. A stereo report does not depend on, for example, the length
of the room, so the audit cannot notice a wrong length there.

## Examples

The outputs are excerpts: fields are left out, and lists show only their first entries. The tests of the module compare them
with what it calculates.

### Bare garage

Two speakers 2 m apart and a seat in the middle of a garage of 6 by 4 m with nothing on the walls:

<!-- example: bare-garage input -->
```json
{
  "room": {"length_m": 6.0, "width_m": 4.0, "height_m": 2.5},
  "speakers": {"left": {"x_m": 1.0, "y_m": 0.8, "z_m": 1.2}, "right": {"x_m": 3.0, "y_m": 0.8, "z_m": 1.2}},
  "listener": {"x_m": 2.0, "y_m": 2.53, "z_m": 1.2}
}
```

Early reflections:

<!-- example: bare-garage early_reflections -->
```json
{
  "report_type": "early_reflections",
  "applied": false,
  "live_sound_changed": false,
  "verdict": "comb_filtering_risk",
  "summary": {
    "reflection_count": 12,
    "prioritized_count": 12,
    "zone_counts": {
      "summing": 0,
      "severe_comb_filtering": 8,
      "early_image_shift": 4,
      "spaciousness_haas_boundary": 0,
      "discrete_echo": 0
    },
    "strongest": {"speaker": "left", "surface": "floor"}
  },
  "prioritized": [
    {
      "rank": 1,
      "speaker": "left",
      "surface": "floor",
      "delay_ms": 3.2791,
      "relative_level_db": -4.011,
      "f_null_1_hz": 152.48,
      "haas_zone": "severe_comb_filtering",
      "mirror_point": {"x_m": 1.5, "y_m": 1.665, "z_m": 0.0},
      "recommendations": [
        "Lay a thick rug with a dense underlay, centred at x 1.50, y 1.67, z 0.00 m; it works at mid and high frequencies only",
        "Change the height of the left speaker or its distance to the seat to shift the floor null"
      ]
    }
  ],
  "reflections": [
    {
      "speaker": "left",
      "surface": "left_wall",
      "absorption": 0.05,
      "d_direct_m": 1.9982,
      "d_ref_m": 3.4631,
      "excess_path_m": 1.4649,
      "delay_ms": 4.2707,
      "mirror_point": {"x_m": 0.0, "y_m": 1.3767, "z_m": 1.2},
      "relative_level_db": -4.999,
      "fully_absorbed": false,
      "f_null_1_hz": 117.08,
      "f_peak_1_hz": 234.15,
      "cancellation_depth_db": -7.178,
      "constructive_peak_db": 3.876,
      "haas_zone": "severe_comb_filtering",
      "prioritized": true
    }
  ]
}
```

All 12 reflections are strong and early. The floor is the worst: its first null is near 152 Hz. Start with a rug, then
treat the ceiling and the side walls at the mirror points.

Stereo symmetry of the same input:

<!-- example: bare-garage stereo_symmetry -->
```json
{
  "report_type": "stereo_symmetry",
  "applied": false,
  "live_sound_changed": false,
  "itd_ms": 0.0,
  "ild_db": 0.0,
  "stereo_angle_deg": 60.06,
  "angle_ok": true,
  "phantom_center": {"shift_direction": "centre", "severity": "negligible"},
  "recommended_delay_ms": {"left": 0.0, "right": 0.0},
  "recommended_trim_db": {"left": 0.0, "right": 0.0},
  "seat_offset_cm": 0.0,
  "verdict": "symmetric"
}
```

The position is fine; only the surfaces need work.

### Workbench

Two small speakers on short stands on a workbench 0.9 m high, listened to from 1.2 m away, with a rubber mat on the floor:

<!-- example: workbench input -->
```json
{
  "room": {"length_m": 5.0, "width_m": 3.6, "height_m": 2.4},
  "speakers": {
    "left": {"x_m": 1.2, "y_m": 0.35, "z_m": 1.15},
    "right": {"x_m": 2.4, "y_m": 0.35, "z_m": 1.15}
  },
  "listener": {"x_m": 1.8, "y_m": 1.35, "z_m": 1.25},
  "workbench_height_m": 0.9,
  "absorption": {"floor": 0.3, "workbench": 0.1}
}
```

Early reflections:

<!-- example: workbench early_reflections -->
```json
{
  "report_type": "early_reflections",
  "applied": false,
  "live_sound_changed": false,
  "verdict": "comb_filtering_risk",
  "summary": {
    "reflection_count": 14,
    "prioritized_count": 12,
    "zone_counts": {
      "summing": 2,
      "severe_comb_filtering": 6,
      "early_image_shift": 4,
      "spaciousness_haas_boundary": 2,
      "discrete_echo": 0
    },
    "strongest": {"speaker": "left", "surface": "workbench"}
  },
  "prioritized": [
    {
      "rank": 1,
      "speaker": "left",
      "surface": "workbench",
      "delay_ms": 0.4111,
      "relative_level_db": -1.446,
      "f_null_1_hz": 1216.16,
      "haas_zone": "summing",
      "mirror_point": {"x_m": 1.45, "y_m": 0.7667, "z_m": 0.9},
      "recommendations": [
        "Put an absorbing desk pad on the workbench, centred at x 1.45, y 0.77, z 0.90 m, and keep that spot clear",
        "Raise the left speaker on a stand, move it to the edge of the workbench or move the seat, so that the bounce misses the ears"
      ]
    },
    {
      "rank": 2,
      "speaker": "right",
      "surface": "workbench",
      "delay_ms": 0.4111,
      "relative_level_db": -1.446,
      "f_null_1_hz": 1216.16,
      "haas_zone": "summing",
      "mirror_point": {"x_m": 2.15, "y_m": 0.7667, "z_m": 0.9},
      "recommendations": [
        "Put an absorbing desk pad on the workbench, centred at x 2.15, y 0.77, z 0.90 m, and keep that spot clear",
        "Raise the right speaker on a stand, move it to the edge of the workbench or move the seat, so that the bounce misses the ears"
      ]
    }
  ]
}
```

The bounce off the workbench is only 1.4 dB weaker than the direct sound and arrives 0.4 ms later, with the first null in the
middle of the voice range, near 1.2 kHz, about 16 dB deep. An equalizer cannot repair that; a desk pad or higher stands can.

`evaluate_stereo_symmetry` does not accept `workbench_height_m`: leave it out there.

### Seat off centre

The bare garage again, with the seat 0.3 m too far to the left:

<!-- example: off-centre input -->
```json
{
  "room": {"length_m": 6.0, "width_m": 4.0, "height_m": 2.5},
  "speakers": {"left": {"x_m": 1.0, "y_m": 0.8, "z_m": 1.2}, "right": {"x_m": 3.0, "y_m": 0.8, "z_m": 1.2}},
  "listener": {"x_m": 1.7, "y_m": 2.6, "z_m": 1.2}
}
```

Stereo symmetry:

<!-- example: off-centre stereo_symmetry -->
```json
{
  "report_type": "stereo_symmetry",
  "applied": false,
  "live_sound_changed": false,
  "direct_paths_m": {"left": 1.9313, "right": 2.2204},
  "delta_d_lr_m": -0.289,
  "itd_ms": -0.8427,
  "ild_db": 1.211,
  "earlier_speaker": "left",
  "louder_speaker": "left",
  "stereo_angle_deg": 57.09,
  "angle_ok": true,
  "delta_t_sidewall_diff_ms": -0.6558,
  "phantom_center": {"shift_direction": "left", "severity": "severe"},
  "recommended_delay_ms": {"left": 0.8427, "right": 0.0},
  "recommended_trim_db": {"left": -1.211, "right": 0.0},
  "seat_offset_cm": 30.0,
  "verdict": "asymmetric",
  "recommendations": [
    "Best: move the seat 30 cm to the right, to 2.00 m from the left wall, where both speakers are equally far",
    "If nothing can be moved: delay the left speaker by 0.84 ms and turn it down by 1.2 dB. Leave the other speaker as it is",
    "Do not combine the two: after moving something, evaluate again before using a delay or trim",
    "Put both speakers equally far from their side walls, 1.00 m each, and the seat in the middle between them"
  ]
}
```

The left speaker is nearer, so voices are pulled to the left. Moving the seat 30 cm to the right solves it. Only if that is
impossible, delay the left speaker by 0.84 ms and turn it down by 1.2 dB. The right speaker is not changed: no negative
delay, no boost.

## From Python

```python
from garage_audio import imaging_advisor

report = imaging_advisor.analyze_early_reflections(payload)
for item in report['prioritized']:
    print(item['rank'], item['speaker'], item['surface'], item['recommendations'][0])

audit = imaging_advisor.audit_imaging_plan(report)
print(audit['safe'], audit['violations'])
```

## Limitations

- **First-order and specular.** Each reflection hits one surface, like light on a mirror. Second reflections, scattering,
  diffraction, furniture, vehicles and open garage doors are not modelled.
- **Omnidirectional speakers.** Real speakers radiate less to the side and back at high frequencies, so those reflections
  are weaker than calculated there. The model does not know the toe-in.
- **One absorption value for all frequencies.** A thin panel or a rug hardly works at low frequencies; a null at 150 Hz stays
  even with a rug that the model takes as absorbing.
- **Rectangular rooms only.** Sloped ceilings and L-shapes do not fit.
- **Single reflections.** The null and peak of a reflection are calculated as if it were the only one. At the seat they all
  overlap, and below a few hundred hertz room modes matter more.
- **Level by distance only.** The ILD assumes a point source in a free field and two identical speakers at the same setting.

Confirm the result by measuring and listening; see the [measurement workflow](measurement-workflow.md).
