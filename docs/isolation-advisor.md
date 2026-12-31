# Isolation advisor

The isolation advisor estimates how much garage or workshop sound reaches the neighbours. It answers four questions: how
much does the building stop and where does it leak, how loud is it outside, how loud may it be inside, and which
improvement helps most. A fifth function checks a finished plan. The code is in `garage_audio/isolation_advisor.py`
(standard library only). It is available from Python.

**The rule to remember: sound goes through the weakest part, and bass goes through nearly everything.** Airtight seals, mass
and decoupling help. [Foam does not](#foam-does-not-stop-bass).

It is read-only advice: it plays nothing, records nothing, opens no file or device and changes no setting. Every result is
marked `"applied": false` and `"live_sound_changed": false`. It calculates from what you enter and measures nothing.

For the sound inside the room, see the [treatment planner](treatment-planner.md) and [room acoustics](room-acoustics.md).

## Quick start

```python
from garage_audio import isolation_advisor

door = {'segments': [{'assembly': 'garage_door_uninsulated_steel', 'area_m2': 10.4}],
        'gap_length_m': 5, 'gap_height_mm': 10}
spill = isolation_advisor.evaluate_neighbor_spill(door, 15, indoor_spl_dbc=95, limit_dba=40, limit_dbc=55)
print(spill['outdoor_dba'], spill['outdoor_dbc'], spill['compliance']['status'])   # 44.562 57.503 fail
```

## Describing the barrier

The barrier is everything that radiates towards the neighbour: usually one side of the garage, with its door, wall and
windows. There are four forms:

| Form | Example |
|---|---|
| A preset name. A typical area is assumed, and a note says so | `'garage_door_insulated_steel'` |
| One segment | `{'assembly': 'window_single_pane', 'area_m2': 1.2}` |
| A list of segments | `[{'assembly': ..., 'area_m2': ...}, {...}]` |
| An object with segments, the only form that can have air gaps | `{'segments': [...], 'air_gap_area_m2': 0.05}` |

A segment has these fields:

| Field | Meaning | Limits |
|---|---|---|
| `assembly` | A [barrier preset](#barrier-presets) | Either this or the density, not both |
| `custom_density_kg_m2` | Mass per area of any other panel. The TL comes from the [mass law](#custom-panels) | 0.1 to 2000 kg/m² |
| `area_m2` | Area, always required | 0.01 to 5000 m² |
| `label` | Optional name for the results | 1 to 80 printable characters |

Air gaps are given in one of two ways. Their area is added to that of the segments, and 0 means no gap.

| Fields | Limits |
|---|---|
| `air_gap_area_m2` | 0 to 100 m² |
| `gap_length_m` and `gap_height_mm`, always together | 0 to 200 m and 0 to 500 mm |

A gap 5 m long and 10 mm high is `5 * 10 / 1000 = 0.05` m².

## Barrier presets

Transmission loss (TL) in dB per octave band: how much weaker the sound is behind the assembly. The last columns are the STC
rating, the mass per area in kg/m² and the area in m² that is assumed if only the name is given.

| Preset | 31.5 | 63 | 125 | 250 | 500 | 1k | 2k | 4k | STC | kg/m² | m² |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `garage_door_uninsulated_steel` | 5 | 7 | 11 | 14 | 17 | 20 | 22 | 24 | 20 | 5.4 | 10.4 |
| `garage_door_insulated_steel` | 7 | 10 | 14 | 17 | 20 | 24 | 28 | 32 | 24 | 11 | 10.4 |
| `drywall_single_wood_stud` | 10 | 13 | 15 | 26 | 35 | 41 | 43 | 44 | 35 | 21 | 15 |
| `drywall_double_rc_green_glue` | 16 | 22 | 34 | 45 | 53 | 58 | 60 | 62 | 54 | 46 | 15 |
| `cmu_concrete_block_8in` | 29 | 32 | 35 | 40 | 46 | 52 | 57 | 60 | 50 | 190 | 15 |
| `poured_concrete_8in` | 35 | 39 | 43 | 49 | 55 | 62 | 67 | 70 | 58 | 470 | 15 |
| `door_hollow_core` | 6 | 9 | 12 | 15 | 18 | 19 | 21 | 24 | 20 | 7 | 1.9 |
| `door_solid_core_gasketed` | 13 | 17 | 22 | 26 | 29 | 32 | 35 | 38 | 32 | 25 | 1.9 |
| `window_single_pane` | 10 | 13 | 17 | 21 | 25 | 29 | 31 | 27 | 27 | 7.5 | 1.2 |
| `window_double_pane` | 12 | 16 | 20 | 21 | 29 | 36 | 39 | 36 | 31 | 15 | 1.2 |

> **Do not choose by STC alone.** The rating starts at 125 Hz and says nothing about a subwoofer. A single-stud drywall
> wall has STC 35 but only 13 dB at 63 Hz.

The `stc_estimate` in the results uses octave bands instead of third-octave bands, so it is only good to a few points.

### Custom panels

A segment with `custom_density_kg_m2` uses the field-incidence mass law, kept within 0 to 70 dB:

```text
TL(f) = 20 * log10(density * f) - 47
```

Double the mass adds 6 dB. The law ignores the coincidence dip: near its critical frequency a stiff panel can lose 5 to
15 dB of this estimate. Every result with a custom segment has a note about it.

## Source spectra

The spectrum says how the energy is spread over the bands, in dB relative to the loudest one. Only the shape matters: it is
moved up or down until its weighted sum is the indoor level you give.

| `spectrum_preset` | 31.5 | 63 | 125 | 250 | 500 | 1k | 2k | 4k |
|---|---|---|---|---|---|---|---|---|
| `music_sub_heavy` | -2 | 0 | -4 | -10 | -13 | -15 | -18 | -23 |
| `music_balanced` | -8 | -1 | 0 | -3 | -5 | -7 | -10 | -14 |
| `rock_live` | -12 | -2 | 0 | -1 | -2 | -3 | -6 | -10 |
| `voice_workshop` | -30 | -24 | -13 | -4 | 0 | -2 | -6 | -11 |
| `pink_noise` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

The default is `music_balanced`. With a subwoofer turned up, use `music_sub_heavy`.

### dBA and dBC

A sound level meter weights the bands before it adds them up. The values follow the formulas of IEC 61672-1:

| Weighting | 31.5 | 63 | 125 | 250 | 500 | 1k | 2k | 4k |
|---|---|---|---|---|---|---|---|---|
| A | -39.4 | -26.2 | -16.1 | -8.6 | -3.2 | 0 | 1.2 | 1.0 |
| C | -3.0 | -0.8 | -0.2 | 0 | 0 | 0 | -0.2 | -0.8 |

dBA almost ignores bass; dBC counts nearly all of it. Give the indoor level as `indoor_spl_dbc` or `indoor_spl_dba`, not
both. For music with bass, dBC is the better choice.

## Composite TL and air gaps

`evaluate_barrier` adds up the power that goes through each part:

```text
TL(f) = -10 * log10( sum( A_i * 10^(-TL_i(f) / 10) ) / sum( A_i ) )
```

`A_i` is the area of a part and `TL_i` its transmission loss. An air gap is a part with a TL of 0 dB.

### Example: a steel garage door with a gap

A door of 10.4 m² with a gap 5 m long and 10 mm high at the bottom. The gap is 0.05 m², less than half a percent of the area:

| dB | 31.5 | 63 | 125 | 250 | 500 | 1k | 2k | 4k |
|---|---|---|---|---|---|---|---|---|
| Sealed | 5.0 | 7.0 | 11.0 | 14.0 | 17.0 | 20.0 | 22.0 | 24.0 |
| With the gap | 5.0 | 6.9 | 10.8 | 13.5 | 16.1 | 18.3 | 19.6 | 20.6 |
| Penalty | 0.0 | 0.1 | 0.2 | 0.5 | 0.9 | 1.7 | 2.4 | 3.4 |

The gap costs treble, not bass, because the thin door hardly stops bass anyway. Sealing it makes voices and cymbals less
clear outside, but not the kick drum.

In a heavy wall the same gap ruins everything. For 20 m² of concrete block, 0.05 m² of gap lowers the TL at 63 Hz from 32 to
25.1 dB and at 1 kHz from 52 to 26.0 dB.

`air_gap` in the result has the penalty per band as `penalty_db`, also `penalty_63hz_db`, and `penalty_a_weighted_db` as one
number for A-weighted pink noise.

### Weak link

`weak_link` names the part that lets the most power through, with its share: `at_63_hz` for bass, and `overall` for all
bands together with equal energy in each. Its `kind` is `segment` or `air_gap`.

- For the garage door above it is the door itself, with 98 % of the power at 63 Hz.
- For the block wall with the gap it is the gap, with 80 % at 63 Hz and 90 % overall.

Improve the weak link first. Anything else changes little.

## Level at the neighbour

`evaluate_neighbor_spill` uses the facade radiation of ISO 12354-4, per octave band:

```text
L_out(f) = min( L_in(f),
                L_in(f) - TL(f) - 6 + 10*log10(S) - 20*log10(r) - 8 - fence(f) - air(f) )
```

| Term | Meaning |
|---|---|
| `L_in(f)` | Indoor level of the band |
| `TL(f)` | Composite TL, air gaps included |
| `- 6` | The step from the diffuse sound field in the room to the facade |
| `10*log10(S)` | Radiating area in m², air gaps included: twice the area is 3 dB more |
| `20*log10(r)` | Distance in m, from 1 to 500, default 15: twice the distance is 6 dB less |
| `- 8` | Radiation into a half space, `10*log10(1 / (2*pi))`, because the facade stands on the ground |
| `fence(f)` | See below |
| `air(f)` | See below |

The outdoor level is never above the indoor level. That matters only for a large opening close by, and a note says so.

**Fence.** `fence_attenuation_db`, 0 to 10 dB, is what a solid fence takes off in the midrange. Bass bends over it:

| Band | 31.5 and 63 Hz | 125 Hz | From 250 Hz |
|---|---|---|---|
| Share of the fence that counts | None | Half | All |

**Air.** 3.7, 9.0 and 22.9 dB per kilometre at 1, 2 and 4 kHz, and nothing below. At 15 m this is less than 0.4 dB.

### Example: at 15 m

The door with the gap, 95 dBC of balanced music inside:

| dB | 31.5 | 63 | 125 | 250 | 500 | 1k | 2k | 4k |
|---|---|---|---|---|---|---|---|---|
| Inside | 82.5 | 89.5 | 90.5 | 87.5 | 85.5 | 83.5 | 80.5 | 76.5 |
| Outside | 50.2 | 55.2 | 52.4 | 46.6 | 42.0 | 37.8 | 33.4 | 28.2 |

| | Inside | Outside | Outside with an 8 dB fence |
|---|---|---|---|
| dBA | 88.4 | 44.6 | 37.9 |
| dBC | 95.0 | 57.5 | 56.1 |
| C minus A | 6.6 | 12.9 | 18.1 |

### Bass dominance: C minus A

`c_minus_a_db` is the outdoor dBC level minus the dBA level. Walls, fences and air remove treble, so it grows on the way to
the neighbour. From 15 dB a note warns that the neighbour gets mostly bass: a dBA limit can be kept while the thumping is
still a nuisance. In the example, the fence lowers dBA by 6.6 dB but dBC by only 1.4 dB.

`controlling_band` names the band with the largest share of each level. Here it is 63 Hz for dBC and 500 Hz for dBA.

### Compliance

Give `limit_dba`, `limit_dbc` or both, from 20 to 120 dB. The worse of the two decides.

| `status` | When |
|---|---|
| `pass` | At least 3 dB below the limit |
| `warn` | Less than 3 dB below the limit, or exactly at it |
| `fail` | Above the limit |
| `not_evaluated` | No limit was given. This is not a pass |

With limits of 40 dBA and 55 dBC, the example fails both. `period` is an optional label such as `night`; it changes nothing,
so give the limits of that period yourself.

## Indoor ceiling

`solve_indoor_ceiling` turns it round: the loudest indoor level that keeps the limits.

```python
ceiling = isolation_advisor.solve_indoor_ceiling(door, 15, limit_dba=40, limit_dbc=55)
```

| Field | Value here | Meaning |
|---|---|---|
| `max_indoor_dbc`, `max_indoor_dba` | 90.438, 83.862 | The same ceiling in both weightings. It puts the outdoor level at the limit |
| `binding_limit` | `dBA` | The limit that is reached first |
| `max_indoor_dbc_per_limit` | dBA 90.438, dBC 92.496 | The indoor dBC level at which each limit is reached |
| `recommended_ceiling_dbc`, `recommended_ceiling_dba` | 90.0, 83.5 | Rounded down to 0.5 dB |
| `practical` | `true` | Whether the ceiling is within 30 to 140 dBC |

At the ceiling there is nothing to spare. `warn_margin_db`, 0 to 20 dB, lowers it by that much; with 3 dB the result is a
`pass` and not a `warn`. The ceiling holds for the given spectrum only: more bass needs a lower one.

> The ceiling protects the neighbours, not your hearing or your speakers. Above 85 dBA a note says so.

### Using it with quiet hours and the loudness planner

- **Quiet hours.** `recommended_ceiling_dbc` is the highest C-weighted average for the night. A
  [quiet-hours rule](playback-schedules.md) knows only a volume in percent. Play typical music, find the volume at which a
  sound level meter in the garage shows this level, and use it as `max_volume_pct`.
- **Loudness planner.** `recommended_ceiling_dba` is the upper limit for the target level of the
  [loudness planner](loudness-planner.md). If the ceiling is lower than the level you want, plan for the ceiling.
- **SPL budget.** The planner's budget says how loud the system gets, this ceiling how loud it may get. The lower one
  counts. The planner's levels are not weighted, so check with a meter.

```python
from garage_audio import loudness_planner

target = min(78, ceiling['recommended_ceiling_dba'])
budget = loudness_planner.compute_spl_budget(target_avg_spl_db=target)
```

Nothing is passed on by itself. You decide what to use.

## Upgrades

`plan_isolation_upgrades` calculates the scenario again with each improvement on its own, and with all of them together.

| `id` | What | Applies to | Cost tier |
|---|---|---|---|
| `seal_air_gaps` | Seals around and below the garage door | Any air gap | 1 |
| `subwoofer_night_mode` | High-pass at 60 to 80 Hz at night: -10 dB at 31.5 Hz, -6 dB at 63 Hz | Always | 1 |
| `mlv_curtain_garage_door` | Mass-loaded vinyl curtain, 4.9 kg/m² | Garage door presets | 2 |
| `solid_core_gasketed_door` | Gasketed solid-core door | `door_hollow_core` | 2 |
| `second_drywall_resilient_channel` | Second drywall layer on resilient channel | `drywall_single_wood_stud` | 3 |

The cost tier is a rough comparison from 1 (low) to 3 (high), not a price. An upgrade that does not apply is still listed,
with `applicable: false` and a `reason`.

### Example: a whole facade

```python
facade = {'segments': [{'assembly': 'garage_door_uninsulated_steel', 'area_m2': 10.4, 'label': 'garage door'},
                       {'assembly': 'drywall_single_wood_stud', 'area_m2': 15, 'label': 'wall'},
                       {'assembly': 'door_hollow_core', 'area_m2': 1.9, 'label': 'side door'}],
          'gap_length_m': 5, 'gap_height_mm': 10}
plan = isolation_advisor.plan_isolation_upgrades(facade, 15, indoor_spl_dbc=95, limit_dbc=55)
```

Before: 45.5 dBA and 59.3 dBC outside, a `fail`. In the order of `upgrades`:

| Upgrade | Less dBC | Less dBA | dBC per cost tier |
|---|---|---|---|
| `subwoofer_night_mode` | 2.5 | 0.1 | 2.5 |
| `mlv_curtain_garage_door` | 2.0 | 3.4 | 1.0 |
| `second_drywall_resilient_channel` | 1.1 | 0.4 | 0.4 |
| `solid_core_gasketed_door` | 0.3 | 0.4 | 0.2 |
| `seal_air_gaps` | 0.1 | 0.8 | 0.1 |
| All together (`combined`) | 9.4 | 10.7 | |

No single upgrade keeps the limit of 55 dBC. All together give 49.9 dBC, a `pass`. Reductions do not add up: once the weakest
part is fixed, the next one decides.

- `upgrades` and `ranked_by_dbc_reduction` are sorted by the dBC reduction.
- `ranked_by_cost_effectiveness` is sorted by `dbc_reduction_per_cost_tier`.
- Both rank by bass. If voices or tools are the problem, look at `reduction_dba`: sealing is cheap and helps there.

### Foam does not stop bass

**Acoustic foam and fiberglass panels inside the room absorb echoes and shorten the reverberation time (RT60). They do NOT
stop bass from passing through walls or garage doors.** They make the room sound better, which is what the
[treatment planner](treatment-planner.md) is for. Isolation takes airtight seals, mass and decoupling. Every upgrade plan has
this as `foam_note`, and the audit refuses any isolation credited to foam.

## Audit

`audit_isolation_plan` calculates a plan again from its raw inputs and compares the claims. What it cannot confirm fails. It
never raises for a bad plan: the verdict is `fail`, with `reasons`.

```python
report = isolation_advisor.audit_isolation_plan({
    'barrier': door, 'distance_m': 15, 'spectrum_preset': 'music_balanced', 'indoor_spl_dbc': 85,
    'limit_dba': 40, 'limit_dbc': 55,
    'claimed_outdoor_dba': 34.6, 'claimed_outdoor_dbc': 47.5, 'claimed_indoor_ceiling_dbc': 90,
    'claimed_compliance_status': 'pass', 'applied': False, 'live_sound_changed': False})
print(report['verdict'])   # pass
```

| Field | |
|---|---|
| `barrier`, `distance_m`, `spectrum_preset` | Required |
| `indoor_spl_dbc` or `indoor_spl_dba` | Exactly one is required |
| `claimed_outdoor_dba`, `claimed_outdoor_dbc` | Required |
| `fence_attenuation_db`, `limit_dba`, `limit_dbc` | Optional |
| `claimed_indoor_ceiling_dbc`, `claimed_indoor_ceiling_dba` | Optional. They need a limit |
| `claimed_compliance_status` | Optional: `pass`, `warn`, `fail` or `not_evaluated` |
| `claimed_foam_isolation_db` | Optional. Only 0 or less passes |
| `applied`, `live_sound_changed` | Optional. Only `false` passes |

An optional field that is `None` counts as absent. The plan fails if:

- it is not an object, has an unknown field, or an input is missing or invalid;
- an outdoor level is understated by more than 1.5 dB;
- a limit is exceeded, even if the plan says so honestly;
- a ceiling is more than 1 dB too high, or there is no limit to confirm it with;
- the claimed status is better than the recalculated one, or is `not_evaluated` although there is a limit;
- without a limit, the claimed status is anything but `not_evaluated`;
- foam is credited with any isolation;
- it says that something was applied or that live sound was changed.

An overstated level is on the safe side and only a warning. So is a limit kept with less than 3 dB to spare, and a plan
without limits.

The report has `ok`, `verdict`, `checks`, `reasons`, `warnings` and `recomputed` with the real numbers. `recomputed` is
`None` if the inputs could not be used.

## Validation

Input that cannot be used raises `IsolationAdvisorError`, a `ValueError` with the `code` `invalid_argument`.
`error_payload(error)` gives `code` and `message`. Refused are:

- a text, `True`, NaN or an infinity in place of a number;
- a number outside its limits: 30 to 140 dB for the indoor level, and the ranges above;
- an unknown preset, spectrum or field. The message does not repeat an unknown field name;
- an empty list of segments, or more than 50;
- both indoor levels, or none;
- `solve_indoor_ceiling` without a limit.

## Functions

| Function | Returns |
|---|---|
| `evaluate_barrier(barrier)` | Composite TL, weak link, air gap penalty |
| `evaluate_neighbor_spill(barrier, distance_m, ...)` | Outdoor levels and compliance |
| `solve_indoor_ceiling(barrier, distance_m, ...)` | The highest indoor level for the limits |
| `plan_isolation_upgrades(barrier, distance_m, ...)` | Upgrades, ranked |
| `audit_isolation_plan(plan)` | The verdict on a plan |
| `list_presets()` | All barriers and spectra with their values |

All results can be written as JSON. The same input always gives the same result.

## Limitations

- **These are estimates, not measurements.** The TL values are typical laboratory values, rounded. A real installation, a
  garage door above all, is often several dB worse. Measure outside with a sound level meter before you rely on a limit.
- **No flanking.** Sound also goes through the roof, vents, the slab and the structure. In a well-isolated building these paths
  decide, and the real result is worse than the estimate. Add roof and vents as segments if they face the neighbour.
- **It is not legal advice.** Local ordinances vary in limits, hours, weighting and where they measure, and some forbid
  sound that is merely audible. Look up your own.
- Reflections, wind, background noise and the neighbour's own walls and windows are not in the model.
- When the neighbour is nearer than the facade is large, the distance formula is only a rough guide. A note says so.
- The averages say nothing about single hits. A kick drum peaks well above the average level.
- Octave bands hide resonances. One room mode or a rattling door can stand out more than the numbers suggest.
