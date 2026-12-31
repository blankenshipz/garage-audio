# Speaker mounting and aiming engine

A speaker high on a garage wall with no tilt sends its treble over everybody's head. This engine works out where to point it, how
even the level is from the workbench to the far bay, and whether the bracket is strong enough to hang over people. The code
is in `garage_audio/speaker_mounting_aiming_engine.py` (standard library only).

It is read-only: it plays nothing, writes no file and applies nothing. The result is an estimate from the numbers you type in.
**It is no structural approval.** The [mounting advisor](mounting-advisor.md) goes further into fasteners and anchors.

## Quick start

Run every command from the root of the checkout.

```sh
python3 -m garage_audio.speaker_mounting_aiming_engine --list-presets
python3 -m garage_audio.speaker_mounting_aiming_engine --preset high_wall_zero_tilt_overshoot
python3 -m garage_audio.speaker_mounting_aiming_engine --preset optimal_constant_coverage_2car_garage --json
python3 -m garage_audio.speaker_mounting_aiming_engine --preset workbench_nearfield_clean --emit-yaml
```

The second command prints:

```text
high_wall_zero_tilt_overshoot: WARN
Current aim: tilt 0.0 deg down, pan 0.0 deg, spread 9.7 dB
Optimal aim: tilt 12.5 deg down, pan -2.4 deg, spread 4.1 dB (between:garage_door+bay_center)
Rigging: 6.7x of the speaker weight (at least 5.0x), safety cable: yes
Zone workbench: 1.92 m, -23.2 dB now, -15.8 dB with the optimal aim
Zone bay_center: 3.70 m, -13.6 dB now, -11.6 dB with the optimal aim
Zone garage_door: 6.10 m, -16.4 dB now, -15.8 dB with the optimal aim
Still outside the -6 dB beam with the optimal aim: workbench
Warning TWEETER_BEAM_OVERSHOOT: the current aim leaves these zones outside the -6 dB beam: workbench
Warning EXCESSIVE_COVERAGE_SPREAD: the current spread is 9.7 dB, above 6 dB
Read-only estimate, not a structural approval. Fasten to structure, follow the bracket maker and ask a qualified rigger if in doubt.
```

Without `--preset`, `optimal_constant_coverage_2car_garage` is used. `--json`, `--emit-yaml` and `--list-presets` exclude
each other.

| Preset | What it shows |
|---|---|
| `high_wall_zero_tilt_overshoot` | A level speaker at 2.7 m misses the workbench; tilting it down evens out the garage |
| `optimal_constant_coverage_2car_garage` | A well-aimed speaker, with no warning |
| `ceiling_corner_glare_and_no_safety_cable` | Tight to the ceiling, hardly tilted, and without a safety cable |
| `workbench_nearfield_clean` | Close to the bench and low, with no warning |
| `unsafe_rigging_2x_factor_rejected` | A 12 kg speaker on a 24 kg bracket: refused |
| `unsafe_speaker_outside_room` | A position beyond the wall: refused |

## Your own garage

The command knows only the presets. For your own numbers, use Python:

```python
from garage_audio.speaker_mounting_aiming_engine import analyze_mounting, build_camilladsp_config, render_yaml

mine = dict(
    length_m=7.0, width_m=6.0, height_m=3.0,
    x_m=0.2, y_m=3.0, z_m=2.4, current_tilt_down_deg=5.0, current_pan_deg=0.0,
    h_beam_deg=90, v_beam_deg=60, speaker_weight_kg=5, bracket_rated_kg=30, secondary_safety_cable=True,
    zones=[{'name': 'bench', 'x_m': 1.8, 'y_m': 3.0, 'ear_z_m': 1.4, 'priority': 2},
           {'name': 'bay', 'x_m': 5.0, 'y_m': 3.0, 'ear_z_m': 1.6}])
print(analyze_mounting(**mine)['optimal_aiming'])
print(render_yaml(build_camilladsp_config(**mine)))
```

Measure from one floor corner: `x` along the length, `y` along the width, `z` up.

- **Pan** is the heading: 0 points along +x, and positive turns toward +y, so 90 points along +y.
- **Tilt** is positive downward: 0 is level, 90 is straight down.
- **Beamwidth** is the full -6 dB angle from the data sheet, so a 90 degree horn covers 45 degrees to each side.
- **Priority** is optional, 1 by default. It weighs the mean direction and breaks ties; it does not change the spread.

## Constant-coverage aiming

Sound drops 6 dB for each doubling of the distance, so the bench is loud and the far bay is quiet. Aiming at the bench makes that
worse. Aim at the far listeners instead: they get the full treble, and the near ones, below the axis, lose some. The two losses
partly cancel.

```text
inverse square = -20 * log10(distance)
off axis       = -6 * ((h / (h_beam / 2))^2 + (v / (v_beam / 2))^2)
total          = inverse square + off axis
spread         = highest total - lowest total
```

The engine compares a fixed list of aims and takes the smallest spread: at each zone, the priority-weighted mean direction, and
steps from the farthest zone toward each other zone. The current aim is also in the list if every zone is inside its beam. A tie
goes to the higher priority-weighted level.

Things to know about the result:

- Even is not the same as covered. In the example above the bench is still outside the beam after the tilt. Its level is close to the
  others, but its treble is off axis. A wider vertical beam, a lower mount or a second speaker solves that.
- If the current aim misses a zone, its spread can be small by accident, so the improvement can be negative.
- The search does not avoid the ceiling. If the optimal tilt is below 10 degrees, keep the speaker more than 0.15 m from it.
- The off-axis model is for the treble. Bass spreads almost evenly whatever the aim. Reflections are not modelled.

## Mounting overhead

- **Bracket 5:1.** The rated working load must be at least five times the weight of the speaker. Vibration, a knock from a ladder and
  the leverage of a tilted speaker load a bracket far more than the weight at rest. Exactly 5.0 is accepted, anything less is
  refused, and there is no override: `allow_unsafe_rigging=True` is itself refused.
- **Secondary safety cable.** Use a rated steel cable on its own structural anchor, with little slack. It holds the speaker if
  the bracket, a screw or the thread fails. It does not replace the 5:1 rating.
- **Fasten to structure**, never to drywall alone. The bracket rating says nothing about the wall behind it.
- Work with a helper, keep people out from below, and keep clear of the path of the garage door.
- Tighten the tilt lock after aiming, and check it again after a few weeks.

## Warnings

A warning keeps the exit status at 0.

| Code | When |
|---|---|
| `TWEETER_BEAM_OVERSHOOT` | The current aim misses a zone by more than half of the vertical or horizontal beamwidth |
| `EXCESSIVE_COVERAGE_SPREAD` | The current spread is above 6.0 dB |
| `CEILING_GLARE_BOUNDARY_RISK` | 0.15 m or less to the ceiling, and tilted down less than 10 degrees |
| `SECONDARY_SAFETY_CABLE_RECOMMENDED` | Mounted at 2.0 m or higher without a secondary safety cable |

## Exit status and refusals

| Status | Meaning |
|---|---|
| 0 | A result, with or without warnings |
| 2 | Refused or invalid, wrong arguments included |

A refusal prints its code to stderr. With `--json`, stdout also has an object with `"ok": false` and the code in `error.code`.
No configuration is given out.

| Input | Accepted | Code |
|---|---|---|
| Bracket rating | at least 5.0 times the speaker weight | `UNSAFE_RIGGING_LOAD_FACTOR` |
| `allow_unsafe_rigging` | only `False` | `UNSAFE_OVERRIDE_REFUSED` |
| Speaker weight, bracket rating | 0.001 to 100000 kg | `INVALID_WEIGHT` |
| Room dimensions | 0.1 to 1000 m | `INVALID_ROOM` |
| Speaker position | inside the room, above the floor | `SPEAKER_OUTSIDE_ROOM` |
| Number of zones | 1 to 8 | `INVALID_ZONE_COUNT` |
| Zone position | inside the room | `ZONE_OUTSIDE_ROOM` |
| Zone name, distance | unique name; at least 0.1 m from the speaker | `INVALID_ZONE` |
| Zone priority | 0.001 to 1000 | `INVALID_PRIORITY` |
| Beamwidths | 0.1 to 360 degrees | `INVALID_BEAMWIDTH` |
| Current tilt, pan | -90 to 90, -360 to 360 degrees | `INVALID_AIM` |
| `gain_db` | 0 dB or less; a boost is refused | `UNSAFE_DSP_BOOST` |
| `gain_db`, `shelf_freq_hz` | not below -12 dB; 20 to 500 Hz | `INVALID_SHELF` |
| `shelf_q` | 0.1 to 0.7071 | `INVALID_SHELF_Q` |
| `limiter_dbfs` | -12.0 to -0.1 dBFS | `UNSAFE_LIMITER` |

NaN, infinities, texts in place of numbers, missing fields and unknown fields are refused too.

## CamillaDSP output

`--emit-yaml` prints a stereo configuration with a low shelf that only cuts and a limiter. Walls and the ceiling lift the bass of
a speaker close to them, so without `gain_db` the shelf adds up a cut for the nearest end wall, the nearest side wall and the ceiling:
-2 dB each up to 0.3 m, -1 dB each up to 1.0 m, nothing beyond. That is a rule of thumb, and at most -6 dB. The defaults are
200 Hz, Q 0.7 and a limiter at -1 dBFS.

Every configuration must pass the [DSP linter](dsp-linter.md) without a violation or a warning before it is printed. Both device
names are placeholders. Replace them, and measure before you keep the cut. The
[baffle step and boundary engine](baffle-step-boundary-engine.md) looks at the bass more closely.
