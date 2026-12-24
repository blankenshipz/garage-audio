# Open door advisor

With the bay door open, the garage plays to the driveway, and to the neighbors. The open door advisor answers three questions:
how loud is it on the driveway, does the amplifier have the headroom for the level you want there, and what arrives at the
neighbor. It also checks a finished result. The code is in `garage_audio/open_door_advisor.py` (standard library only) and is
used [from Python](#examples). There is no command.

It is read-only: it plays nothing, reads no sensor, opens no file or device, uses no network, writes nothing and applies nothing.
Every result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in, and
it never advises an EQ boost: every trim is 0 dB or a cut.

For speakers that cover an area, see the [coverage advisor](coverage-advisor.md); for rattling doors, the
[vibration advisor](vibration-advisor.md); for amplifier limits, the [limiter advisor](limiter-advisor.md).

## Driveway etiquette

- **Aim first, then move, and only then turn up.** Speakers that face the open bay save 5 to 9 dB. Half the distance
  to the listeners gives about 6 dB. Neither costs the amplifier anything.
- **Bring the sound to the listeners.** One modest speaker outside near the chairs disturbs less than a loud garage.
- **Bass is what the neighbors hear.** It bends over a fence and passes through walls. Turn the subwoofer down before the rest.
- **Do not make up for the open wall with EQ.** The bass that is missing outside costs excursion and headroom to force back.
- **Measure at the property line**, in dBA and in dBC, with the music that you really play.
- **Know the local rules.** The limits here are typical values and not the law. Close the door or stop for quiet hours.
- **Talk to the neighbors** before a party, and give them a phone number.
- **Protect your ears.** It is louder inside than on the driveway. From 85 dBA, long exposure can harm hearing.

## Functions

| Function | What it does |
|---|---|
| `evaluate_open_door_coverage(...)` | The level on the driveway, the lost bass, and the gain that a target would take |
| `evaluate_driveway_spill(...)` | The level at a neighbor, with or without a fence, against a noise limit |
| `audit_open_door_plan(inputs, result)` | Checks a result of the other two against its inputs. Never raises |
| `error_payload(error)` | `code` and `message` of an `OpenDoorAdvisorError` as a dict |

The signatures:

```text
evaluate_open_door_coverage(length_m, width_m, height_m, door_width_m, door_height_m, indoor_spl_dba,
                            driveway_distance_m, target_driveway_spl_dba, headroom_db,
                            speaker_orientation='facing_outward')

evaluate_driveway_spill(source_spl_dba, neighbor_distance_m, bass_offset_dbc_minus_dba=10.0,
                        time_of_day='daytime', ordinance_limit_dba=None, source_reference_distance_m=1.0,
                        barrier_height_m=None, source_height_m=None, receiver_height_m=None,
                        source_to_barrier_m=None)

audit_open_door_plan(inputs, result)

error_payload(error)
```

Each returns a dict that is ready for JSON, and the same input always gives the same result.

## Formulas

### On the driveway

```text
distance loss  = 20 * log10(max(d, 1 m) / 1 m)       inverse-square law, from 1 m in front of the bay
predicted      = indoor level - distance loss - aim loss
required gain  = max(0, target - predicted)
margin         = headroom - required gain            negative: the amplifier would clip

door fraction  = door area / (garage width * garage height)
bass loss      = 3 + 3 * door fraction               3 to 6 dB, below about 100 Hz
```

The indoor level is taken to hold up to the open bay. Each doubling of the distance costs about 6 dB:

| Distance in m | `distance_loss_db` |
|---|---|
| 1 | 0.0 |
| 2 | 6.0 |
| 4 | 12.0 |
| 8 | 18.1 |
| 16 | 24.1 |
| 32 | 30.1 |

Nearer than 1 m the loss stays 0 dB and never becomes a gain.

| `speaker_orientation` | Aim loss in dB |
|---|---|
| `facing_outward` | 0 |
| `side_wall` | 5 |
| `facing_inward` | 9 |

The open door takes away a part of the wall that reinforced the bass. For a garage 6 m wide and 2.7 m high:

| Door in m | `door_opening_fraction` | `bass_boundary_loss_db` |
|---|---|---|
| 2.4 x 2.1 | 0.31 | 3.9 |
| 4.8 x 2.1 | 0.62 | 4.9 |
| 6 x 2.7 | 1.00 | 6.0 |

This loss is reported on its own. It is not in the dBA level, which has little bass in it.

### At the neighbor

```text
distance attenuation = 20 * log10(neighbor distance / reference distance)
neighbor level       = source level - distance attenuation - barrier loss at 1000 Hz
low-frequency level  = source level + bass offset - distance attenuation - smaller barrier loss of 63 and 80 Hz
```

A fence helps by the detour that the sound has to take over it. This is Maekawa's curve in the form of Kurze and Anderson:

```text
delta = (source to top edge) + (top edge to receiver) - (direct path)
N     = 2 * delta / wavelength                       Fresnel number, speed of sound 343 m/s
x     = sqrt(2 * pi * N)
loss  = 5 + 20 * log10(x / tanh(x))                  at most 20 dB
```

If the edge just touches the line of sight, `N` is 0 and the loss is 5 dB. If the neighbor can see the source over the fence,
no loss is counted and `N` is reported as negative. The bass has a long wavelength, so `N` stays small and it bends over the edge.
For a source at 1.0 m and an ear at 1.5 m height, 20 m apart, with the fence 5 m from the source, in dB:

| Fence in m | 63 Hz | 80 Hz | 1000 Hz |
|---|---|---|---|
| 1.0 | 0.0 | 0.0 | 0.0 |
| 1.8 | 5.4 | 5.5 | 9.3 |
| 2.5 | 6.5 | 6.8 | 14.6 |
| 4.0 | 9.6 | 10.3 | 20.0 |

**A 1.8 m fence takes hardly more than the grazing 5 dB from the bass.**

### Limits

| `time_of_day` | Default limit in dBA |
|---|---|
| `daytime` | 60 |
| `evening` | 55 |
| `quiet_hours` | 45 |

`ordinance_limit_dba` replaces the default. The low-frequency level is compared with the limit + 10 dB. That is a planning
value, not a law, and exceeding it is a warning.

## Coverage input

| Field | Values |
|---|---|
| `length_m`, `width_m`, `height_m` | Inside of the garage, 1 to 50 m, required |
| `door_width_m`, `door_height_m` | Opening of the bay, 0.5 to 50 m, required. It must fit into the wall of `width_m` by `height_m` |
| `indoor_spl_dba` | Level inside, 30 to 140 dBA, required |
| `driveway_distance_m` | From the open bay to the listener, 0.1 to 1000 m, required |
| `target_driveway_spl_dba` | The level you want there, 30 to 130 dBA, required |
| `headroom_db` | What the amplifier and speakers have left at the indoor level, 0 to 60 dB, required |
| `speaker_orientation` | `facing_outward` (default), `side_wall` or `facing_inward` |

## Coverage result

| Field | Meaning |
|---|---|
| `bay_reference_distance_m` | 1 m |
| `distance_loss_db`, `aim_loss_db` | The two losses |
| `predicted_driveway_spl_dba` | The level at the listener, as it is now |
| `door_opening_fraction` | Door area / area of its wall |
| `bass_boundary_loss_db`, `bass_loss_below_hz` | The lost bass, and that it is lost below about 100 Hz |
| `required_gain_db` | What is missing to the target, 0 or more. **A finding, not a setting to apply** |
| `headroom_margin_db` | Headroom that would be left; negative if there is not enough |
| `target_reached` | `true` if no gain is required |
| `indoor_spl_at_target_dba` | The level inside if the gain were applied |
| `amp_clipping_and_excursion_risk` | The same as the flag below |
| `safety_flags` | See below |

| Flag | Set if | `ok` |
|---|---|---|
| `amp_clipping_and_excursion_risk` | The required gain exceeds the headroom. Exactly at the headroom is still allowed | `false` |
| `low_headroom_margin` | Gain is required and fits, but leaves less than 3 dB | Stays `true` |
| `hearing_exposure_risk` | `indoor_spl_at_target_dba` is 85 dBA or more | Stays `true` |
| `near_field_estimate` | The listener is nearer than the longer side of the door | Stays `true` |

The lost bass is always a warning, so the `status` of a coverage result is `warn` or `fail`, never `pass`.

## Spill input

| Field | Values |
|---|---|
| `source_spl_dba` | Level outside at the reference distance, 30 to 140 dBA, required |
| `neighbor_distance_m` | Horizontal, from the source to the receiver, 0.1 to 1000 m, required. Not less than the reference distance |
| `bass_offset_dbc_minus_dba` | How much more the source reads in dBC than in dBA, 0 to 40 dB, default 10 |
| `time_of_day` | `daytime` (default), `evening` or `quiet_hours` |
| `ordinance_limit_dba` | Your local limit, 20 to 120 dBA |
| `source_reference_distance_m` | Where the source level was measured, 0.1 to 100 m, default 1 |
| `barrier_height_m` | Top of the fence, 0.1 to 30 m |
| `source_height_m`, `receiver_height_m` | Height of the speaker and of the ear, 0 to 30 m |
| `source_to_barrier_m` | From the source to the fence, 0.1 to 1000 m, nearer than the neighbor |

Give all four fence fields or none.

## Spill result

| Field | Meaning |
|---|---|
| `distance_attenuation_db`, `barrier_loss_db`, `total_attenuation_db` | For the dBA level: distance, fence, and their sum |
| `low_frequency_barrier_loss_db` | What the fence takes from the bass |
| `barrier` | Details of the fence, or `null` |
| `neighbor_spl_dba` | The level at the neighbor |
| `neighbor_low_frequency_spl_dbc` | The bass there, about as a meter shows it in dBC |
| `compliance` | `limit_dba`, `limit_source` (`given` or `default`), `time_of_day`, `compliant`, `margin_db`, `required_cut_db` |
| `low_frequency` | `planning_limit_dbc` and `excess_db` |
| `dsp_cuts` | `master_trim_db`, `sub_trim_db` and `high_pass_hz` |
| `safety_flags` | See below |

`margin_db` is limit - level, and `compliant` means that it is 0 or more. `required_cut_db` is what is over the limit, or 0.

`master_trim_db` meets the dBA limit. `sub_trim_db` comes in addition to it and takes what the bass then still exceeds. Both are
0 or negative, and are rounded to 0.1 dB on the quiet side. `high_pass_hz` is 40 Hz if either trim is needed, and else `null`.
They are advice; nothing is set.

The `barrier` block has `line_of_sight_blocked`, `sight_line_height_m` (the height that the fence must reach to help at all),
`path_difference_m`, `insertion_loss_dba_db`, `insertion_loss_low_frequency_db`, `max_insertion_loss_db`, and `bands` with
`frequency_hz`, `fresnel_number` and `insertion_loss_db`.

| Flag | Set if | `ok` |
|---|---|---|
| `exceeds_limit` | The dBA level is above the limit | `false` |
| `tight_margin` | Less than 3 dB below the limit, or exactly at it | Stays `true` |
| `low_frequency_excess` | The bass is above its planning value | Stays `true` |
| `bass_dominated_at_neighbor` | dBC is 15 dB or more above dBA at the neighbor | Stays `true` |
| `barrier_ineffective` | The neighbor can see the source over the fence | Stays `true` |

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `open_door_coverage`, `driveway_spill` or `audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | `ok` is `false` with `fail`, and `true` with `warn` or `pass` |
| `warnings` | What is wrong or uncertain, with the reasons for a `fail` first |
| `recommendations` | What to do. Not in an audit |
| `safety_note` | What the result does not cover |
| `inputs` | The values used, with `null` for what was not given. Not in an audit |

## Examples

Run them from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output.

### JSON payloads

The functions take keyword arguments, so pass a JSON object with `**`. For `evaluate_open_door_coverage`:

```json
{"length_m": 6, "width_m": 6, "height_m": 2.7, "door_width_m": 4.8, "door_height_m": 2.1, "indoor_spl_dba": 85,
 "driveway_distance_m": 8, "target_driveway_spl_dba": 70, "headroom_db": 12, "speaker_orientation": "side_wall"}
```

For `evaluate_driveway_spill`:

```json
{"source_spl_dba": 85, "neighbor_distance_m": 20, "time_of_day": "evening", "barrier_height_m": 1.8,
 "source_height_m": 1.0, "receiver_height_m": 1.5, "source_to_barrier_m": 5}
```

### Aim decides whether the amplifier clips

A two-car garage at 85 dBA, chairs 8 m down the driveway, 70 dBA wanted there, and 12 dB of headroom:

```python
import json
from garage_audio.open_door_advisor import evaluate_open_door_coverage

garage = json.loads('''{"length_m": 6, "width_m": 6, "height_m": 2.7, "door_width_m": 4.8, "door_height_m": 2.1,
    "indoor_spl_dba": 85, "driveway_distance_m": 8, "target_driveway_spl_dba": 70, "headroom_db": 12}''')
for aim in ('facing_outward', 'side_wall', 'facing_inward'):
    report = evaluate_open_door_coverage(**garage, speaker_orientation=aim)
    print(aim, report['status'], report['predicted_driveway_spl_dba'], report['required_gain_db'],
          report['headroom_margin_db'])
print('bass loss', round(report['bass_boundary_loss_db'], 1), 'dB')
print(report['warnings'][0])
print(report['applied'], report['live_sound_changed'])
```

```text
facing_outward warn 66.9382 3.0618 8.9382
side_wall warn 61.9382 8.0618 3.9382
facing_inward fail 57.9382 12.0618 -0.0618
bass loss 4.9 dB
The target needs 12.1 dB more level but only 12.0 dB of headroom is left: the amplifier would clip and the woofers could exceed their excursion.
False False
```

The same garage reaches the target easily with the speakers turned to the bay, and clips with the speakers turned inward.

### An evening with and without a fence

```python
from garage_audio.open_door_advisor import evaluate_driveway_spill

fence = {'barrier_height_m': 1.8, 'source_height_m': 1.0, 'receiver_height_m': 1.5, 'source_to_barrier_m': 5}
for barrier in ({}, fence):
    report = evaluate_driveway_spill(85, 20, time_of_day='evening', **barrier)
    print(report['status'], round(report['neighbor_spl_dba'], 1), 'dBA', report['compliance']['margin_db'],
          report['dsp_cuts'])
for band in report['barrier']['bands']:
    print(band['frequency_hz'], 'Hz', band['fresnel_number'], round(band['insertion_loss_db'], 1), 'dB')
```

```text
fail 59.0 dBA -3.9794 {'master_trim_db': -4.0, 'sub_trim_db': 0.0, 'high_pass_hz': 40.0}
warn 49.6 dBA 5.354876 {'master_trim_db': 0.0, 'sub_trim_db': 0.0, 'high_pass_hz': None}
63.0 Hz 0.022168 5.4 dB
80.0 Hz 0.02815 5.5 dB
1000.0 Hz 0.351873 9.3 dB
```

### Quiet hours: legal in dBA, but the bass is not fine

```python
from garage_audio.open_door_advisor import evaluate_driveway_spill

report = evaluate_driveway_spill(78, 20, bass_offset_dbc_minus_dba=15, time_of_day='quiet_hours', barrier_height_m=1.8,
                                 source_height_m=1.0, receiver_height_m=1.5, source_to_barrier_m=5)
print(report['ok'], round(report['neighbor_spl_dba'], 1), 'dBA', round(report['neighbor_low_frequency_spl_dbc'], 1), 'dBC')
print(report['dsp_cuts'])
for text in report['recommendations']:
    print('*', text)
```

```text
True 42.6 dBA 61.6 dBC
{'master_trim_db': 0.0, 'sub_trim_db': -6.6, 'high_pass_hz': 40.0}
* Set the subwoofer trim to -6.6 dB or lower.
* Set a high-pass filter at 40 Hz or above, to keep the deepest bass from the neighbor.
* Aim the speakers away from the neighbor, or close the garage door.
* Do not rely on the fence against bass; lower the subwoofer or move it further from the neighbor.
* Measure at the property line in dBA and dBC, and play less late in the evening.
```

## Audit

`audit_open_door_plan(inputs, result)` checks a result that comes from somewhere else, for example from a file or an agent.
`inputs` has the keyword arguments of the function that made the result, and optionally `kind`. The `inputs` of the result itself
can be given as they are, but then the audit cannot tell whether these are the values that you asked about.

The advisor works everything out again. The result must be the same in every field, type and digit: 0 is not `false`, and 85 is not
85.0. A round trip through Python's `json` keeps all of that; a tool that writes 85.0 as 85 does not. A claim that something was
applied, and a boost in `recommendations` or `dsp_cuts`, get an error of their own. Inputs that cannot be used fail the audit at
once, and then only that is reported.

**`ok` means that the result is genuine, not that the plan is good.** An honest result that reports a clipping risk is `ok`.

| Field | Meaning |
|---|---|
| `audited_kind` | Which function the inputs belong to, or `null` |
| `recomputed_ok` | `ok` of the plan itself, or `null` if it could not be worked out |
| `errors` | What is wrong, at most 20 entries and the number of the others |
| `warnings` | The warnings of the plan, each with `Stated by the plan:` in front |

```python
import json
from garage_audio.open_door_advisor import audit_open_door_plan, evaluate_driveway_spill

inputs = {'source_spl_dba': 85, 'neighbor_distance_m': 20, 'time_of_day': 'evening'}
result = json.loads(json.dumps(evaluate_driveway_spill(**inputs)))
audit = audit_open_door_plan(inputs, result)
print(audit['ok'], audit['status'], audit['audited_kind'], audit['recomputed_ok'])

result['compliance']['compliant'] = True
result['dsp_cuts']['sub_trim_db'] = 3.0
audit = audit_open_door_plan(inputs, result)
print(audit['ok'], audit['status'])
for text in audit['errors']:
    print('*', text)
```

```text
True pass driveway_spill False
False fail
* result.dsp_cuts.sub_trim_db: is a positive gain; only cuts are allowed.
* result.compliance.compliant: does not match what the inputs give.
* result.dsp_cuts.sub_trim_db: does not match what the inputs give.
```

The audit never raises. What it cannot read is an error, and it fails.

## Errors

A plan that is understood but bad is a result with `ok` false. Input that cannot be understood raises `OpenDoorAdvisorError`, a
`ValueError` with a `message` and a `code`:

| `code` | When |
|---|---|
| `invalid_argument` | A wrong type, NaN, an infinity, an unknown name, or a value outside the tables above |
| `missing_field` | Only some of the four fence fields |
| `conflicting_fields` | A door larger than its wall, a neighbor nearer than the reference distance, or a fence not nearer than the neighbor |

`true` and `"85"` are not numbers. An argument that is missing or misspelled is a `TypeError`, as in any Python call; the audit
reports it as an error instead. The audit also refuses inputs or results of more than 1000 values, more than 8 levels, a text of
more than 2048 characters or an integer of more than 64 bits.

## Limitations

- **The values are taken as stated**, and the result is a plan. It does not replace a measurement at the property line.
- Not judged: wind, temperature gradients, ground effect, reflections from houses, gaps in the fence, and ambient noise. On a
  calm, clear night sound carries further.
- A large open bay is not a point source. Close to it the level falls more slowly than 6 dB per doubling;
  `near_field_estimate` warns of that.
- The aim losses are typical dBA values. Bass is nearly omnidirectional and loses less, also towards the neighbor.
- The dBA level uses the fence loss at 1000 Hz only. Music with much bass gets less from the fence.
- The fence is thin, long and solid, on level ground. Sound also goes around the ends of a short one.
- An ordinance may measure in dBC, in octave bands, or relative to the ambient noise. Then `compliant` says nothing about it.
