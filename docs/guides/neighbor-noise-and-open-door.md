# Neighbor noise and the open garage door

How to enjoy music in a garage, with the bay door open or closed, without bothering the neighbors or breaking a local noise limit. A small
script turns the distance to the property line into a highest indoor level and into trims for your scenes.

> **Status:** the numbers on this page are calculated from example values. **Nothing here was measured at a real property line.** The
> limits are typical planning values and not the law. The closed-door figures are assumptions that you have to
> [check with a meter](#4-measure-your-own-door).

| You want to | Go to |
|---|---|
| Know why the neighbor hears the bass and not the singer | [Why bass gets out](#why-bass-gets-out) |
| Know what the open door changes | [What the open door changes](#what-the-open-door-changes) |
| Understand the calculation | [The property-line budget](#the-property-line-budget) |
| Calculate your garage | [Run the calculator](#1-run-the-calculator) |
| Replace the assumptions with your own door | [Measure your own door](#4-measure-your-own-door) |
| Turn the result into scenes and quiet hours | [From the budget to scenes](#from-the-budget-to-scenes) |
| Get started tonight | [Checklist](#checklist) |

Files: [`property_line_budget.py`](../../examples/neighbor-noise/property_line_budget.py), standard library only, and
[its tests](../../examples/neighbor-noise/test_property_line_budget.py). The script only prints a report: it plays, writes and applies
nothing. It uses the [open door advisor](../open-door-advisor.md) and the [loudness planner](../loudness-planner.md)
(`garage_audio.loudness_planner`).

## Why bass gets out

Distance alone treats bass and treble alike: in the open, both lose about 6 dB each time the distance doubles. The difference is in what
stands in the way.

- **Walls and doors stop less bass.** For a simple panel, the mass law gives about 6 dB less loss each time the frequency halves. Real
  doors also resonate, and sound of every frequency gets through gaps. A closed door is a fair barrier for voices and cymbals and a poor
  one for a kick drum.
- **Bass bends around obstacles.** At 63 to 80 Hz the wavelength is 4 to 5 m, longer than most fences are high. For a 1.8 m fence, one
  [example of the advisor](../open-door-advisor.md#at-the-neighbor) gives a loss of 9.3 dB at 1000 Hz, but only 5.4 dB at 63 Hz.
- **Soft materials and air absorb little of it.** Curtains, thin foam and hedges do almost nothing at 60 Hz. Air takes mainly
  the high treble, and over the length of a driveway even that is little.

So the music that arrives next door is mostly bass. A meter set to dBA hardly shows this, because A-weighting discounts low frequencies
strongly. **Measure in dBC as well.** If dBC is 15 dB or more above dBA at the neighbor, the advisor calls the sound bass-dominated.

## What the open door changes

**Inside, you lose bass.** The door was part of a wall that reinforced the bass below about 100 Hz. The advisor estimates the loss as

```text
bass_boundary_loss_db = 3 + 3 * door area / door wall area        3 to 6 dB
```

For the 2-car garage in the script, with a door of 4.9 x 2.1 m in a wall of 6.1 x 2.7 m, that is about 4.9 dB. It is a rough figure for
the sound inside. The script does not count it as a relief for the neighbor. **Do not boost the bass to bring it back**: that costs
headroom and excursion, and the extra bass goes straight outside.

**Outside, nothing holds the sound back.** The open bay has no transmission loss, and there is a direct path to the driveway and
beyond. What is left is the aim of the speakers:

| Speakers | Option | Less level outside, in dBA | In the bass |
|---|---|---|---|
| Face the open bay | `facing_outward` (default) | 0 dB | 0 dB |
| On a side wall | `side_wall` | 5 dB | 0 dB |
| Face into the garage | `facing_inward` | 9 dB | 0 dB |

These are typical values. Bass is nearly omnidirectional, so the script gives it no aim loss at all.

**Aim depends on where you sit.** If you listen on the driveway, speakers that face the bay need less level inside. If you listen in the
garage, turn them away from the bay and from the nearest neighbor. For a group outside, one modest speaker near the chairs is better than
a loud garage.

**A closed door is not in the advisor.** It models an open bay only. The script assumes that a closed door takes **15 dB from the dBA level
and 5 dB from the bass**. These are planning assumptions of this example and not advisor output. A thin door with worn seals may do worse.
Change them with `--closed-door-tl-dba-db` and `--closed-door-tl-bass-db`.

## The property-line budget

The calculation runs from the garage to the property line:

```text
level 1 m outside  = indoor level - aim loss (open door) or door loss (closed door)
distance loss      = 20 * log10(d / 1 m)
level at the line  = level 1 m outside - distance loss
```

| Distance to the line | Distance loss |
|---|---|
| 8 m | 18.1 dB |
| 15 m | 23.5 dB |
| 30 m | 29.5 dB |

Two limits apply at the line, and the indoor level must meet both:

- **The dBA limit**, from your local rules.
- **The bass planning limit: the dBA limit + 10 dB, read in dBC.** This is a planning value of the advisor and not a law.

The limit with less room left is the one that counts. The report names it in the column `Set by`: `dba`, `bass`, or `both` if they are equal.
With a closed door it is usually the bass, because the door stops so little of it.

| Time | Default of the script | Option | Typical limit in the advisor |
|---|---|---|---|
| Daytime | 55 dBA | `--day-limit-dba` | 60 dBA |
| Evening | 50 dBA | `--evening-limit-dba` | 55 dBA |
| Quiet hours | 45 dBA | `--night-limit-dba` | 45 dBA |

**Look up your own rules.** Limits and hours differ from town to town. Some rules use dBC or octave bands, some compare with the
background noise, and some forbid whatever is "plainly audible" at a certain distance. A dBA budget cannot show that you meet those.

## 1. Run the calculator

You need Python 3.13 or newer and a checkout. Run every command from its root. The only value that you must give is the distance from the garage
door to the property line:

```sh
python3 examples/neighbor-noise/property_line_budget.py --distance-m 15
```

```text
Property-line SPL budget. Read-only: nothing is played, written or applied.

== Inputs ==
Distance to the property line  15 m
Limits, day / evening / night  55 / 50 / 45 dBA
Reference indoor level         80 dBA at a trim of 0 dB
Bass of the music              dBC is 10 dB above dBA
Speakers                       facing_outward, aim loss 0 dB in dBA, none in the bass

== Planning assumptions ==
Closed door: -15 dB in dBA, -5 dB in the bass. Typical planning values, not advisor output. Verify them: measure 1 m outside with the door open and then closed, in dBA and in dBC.
Bass limit: the dBA limit + 10 dB, in dBC; a planning value and not a law.
The model treats the bay as a small source at 1 m. Near a door that is 4.9 m wide, the level falls more slowly, so the neighbor may get more than estimated.

== Highest indoor level that is safe for the neighbor ==
Scenario             Limit dBA  Max indoor dBA  Neighbor dBA  Margin dB  Neighbor bass dBC  Bass limit dBC  Set by
daytime_door_open         55.0            78.5          55.0        0.0               65.0            65.0    both
daytime_door_closed       55.0            83.5          45.0       10.0               65.0            65.0    bass
evening_door_closed       50.0            78.5          40.0       10.0               60.0            60.0    bass
late_night_quiet          45.0            73.5          35.0       10.0               55.0            55.0    bass

== Scene trims, from 80 dBA indoors (cuts only) ==
Scenario             Master dB  Sub dB  High-pass Hz  Indoor dBA then  Or broadband dB
daytime_door_open         -1.5     0.0            40             78.5             -1.5
daytime_door_closed        0.0     0.0             -             80.0              0.0
evening_door_closed        0.0    -1.5            40             80.0             -1.5
late_night_quiet           0.0    -6.5            40             80.0             -6.5
The sub trim comes in addition to the master trim. Without a separate sub trim, use the broadband one.

== Door open and closed, both at 80 dBA indoors ==
At the neighbor  Open  Closed  Open is louder by
Mid, dBA         56.5    41.5            15.0 dB
Bass, dBC        66.5    61.5             5.0 dB
At the day limit, closing the door allows 5.0 dB more indoors.

== Loudness compensation (loudness planner, cuts only, optional) ==
daytime_door_open: for 78.5 dB, 1 kHz -0.6 dB, deepest cut -0.6 dB
    Highshelf    54.5 Hz   -0.25 dB  Q 0.57
    Highshelf   248.9 Hz   -0.32 dB  Q 0.55
    Peaking    2243.8 Hz   -0.06 dB  Q 0.50
daytime_door_closed: Not needed: the level is not below the reference of 80 dB.
evening_door_closed: for 78.5 dB, 1 kHz -0.6 dB, deepest cut -0.6 dB
    Highshelf    54.5 Hz   -0.25 dB  Q 0.57
    Highshelf   248.9 Hz   -0.32 dB  Q 0.55
    Peaking    2243.8 Hz   -0.06 dB  Q 0.50
late_night_quiet: for 73.5 dB, 1 kHz -2.6 dB, deepest cut -2.7 dB
    Highshelf    50.4 Hz   -1.07 dB  Q 0.60
    Highshelf   186.4 Hz   -0.92 dB  Q 0.66
    Peaking    1437.4 Hz   -0.71 dB  Q 0.50
    Peaking    5322.1 Hz   -0.66 dB  Q 0.98
- Quiet-hours neighbor scenes avoid loudness compensation: it keeps the bass, and bass is what passes through walls. If you use it, do not turn the volume up to make up for the quieter midrange.

== Safety ==
Audits: passed
Planning estimate, not a measurement and not legal advice: measure at the property line in dBA and dBC with the music that you really play, and check the local noise rules. Nothing was played or applied.
```

### Read the result

| Scenario | Door | Limit |
|---|---|---|
| `daytime_door_open` | Open | Day |
| `daytime_door_closed` | Closed | Day |
| `evening_door_closed` | Closed | Evening |
| `late_night_quiet` | Closed | Night |

- **`Max indoor dBA`** is the highest indoor level for music with its bass left as it is. In this example the open door allows 78.5 dBA by day,
  and the closed door 73.5 dBA at night.
- **Closing the door takes 15 dB from the mids, but only 5 dB from the bass.** So at the day limit you gain 5 dB indoors, not 15.
- **`Margin dB`** is the room left in dBA. With the door closed there are 10 dB left, and the bass is still exactly at its limit. A dBA meter alone
  would tell you that all is well.

The trims start from the reference indoor level, 80 dBA unless you change `--reference-indoor-dba`. They are cuts only:

| Column | Meaning |
|---|---|
| `Master dB` | Lowers everything, to meet the dBA limit |
| `Sub dB` | Lowers the subwoofer further, to meet the bass limit. It comes **in addition** to the master trim |
| `High-pass Hz` | Advice to remove the deepest bass below this frequency, if a trim is needed |
| `Or broadband dB` | **Instead of** the other two, for a system without a separate sub trim |

At night you have a choice: turn the subwoofer down by 6.5 dB and stay at 80 dBA, or turn everything down by 6.5 dB. The first keeps
more of the music. It works only as far as the subwoofer, and not the main speakers, plays the bass.

## 2. Try other distances and limits

The next commands print one section of the report. Leave out the part from `|` to see all of it.

A close neighbor, 8 m away, with the door open:

```sh
python3 examples/neighbor-noise/property_line_budget.py --distance-m 8 --door-state open | sed -n '/^== Highest/,/^$/{/./p;}'
```

```text
== Highest indoor level that is safe for the neighbor ==
Scenario           Limit dBA  Max indoor dBA  Neighbor dBA  Margin dB  Neighbor bass dBC  Bass limit dBC  Set by
daytime_door_open       55.0            73.0          54.9        0.1               64.9            65.0    both
```

That is 5.5 dB less than at 15 m. This close to a wide door the real level is likely to be higher than calculated, so plan for less.

A distant neighbor, with a higher limit by day and a stricter one at night:

```sh
python3 examples/neighbor-noise/property_line_budget.py --distance-m 30 --day-limit-dba 60 --night-limit-dba 40 | sed -n '/^== Highest/,/^$/{/./p;}'
```

```text
== Highest indoor level that is safe for the neighbor ==
Scenario             Limit dBA  Max indoor dBA  Neighbor dBA  Margin dB  Neighbor bass dBC  Bass limit dBC  Set by
daytime_door_open         60.0            89.5          60.0        0.0               70.0            70.0    both
daytime_door_closed       60.0            94.5          50.0       10.0               70.0            70.0    bass
evening_door_closed       50.0            84.5          40.0       10.0               60.0            60.0    bass
late_night_quiet          40.0            74.5          30.0       10.0               50.0            50.0    bass
- daytime_door_open: Safe for the neighbor is not safe for you: from 85 dBA, long exposure can harm hearing.
- daytime_door_closed: Safe for the neighbor is not safe for you: from 85 dBA, long exposure can harm hearing.
```

**The neighbor is no longer the limit here. Your ears are.** Do not play at 89.5 or 94.5 dBA just because the property line allows it.

The script has no evening scenario with an open door. Enter the evening limit as the day limit:

```sh
python3 examples/neighbor-noise/property_line_budget.py --distance-m 15 --day-limit-dba 50 --door-state open | sed -n '/^== Highest/,/^$/{/./p;}'
```

```text
== Highest indoor level that is safe for the neighbor ==
Scenario           Limit dBA  Max indoor dBA  Neighbor dBA  Margin dB  Neighbor bass dBC  Bass limit dBC  Set by
daytime_door_open       50.0            73.5          50.0        0.0               60.0            60.0    both
```

For a fence, add `--fence-height-m` and `--fence-distance-m`. For a program that reads the report, add `--format json`. `--help` lists
every option.

## 3. See what aiming does

The same garage at 15 m with the door open, now with the speakers facing inward:

```sh
python3 examples/neighbor-noise/property_line_budget.py --distance-m 15 --door-state open --speaker-orientation facing_inward | sed -n '/^== Highest/,/^The sub trim/p'
```

```text
== Highest indoor level that is safe for the neighbor ==
Scenario           Limit dBA  Max indoor dBA  Neighbor dBA  Margin dB  Neighbor bass dBC  Bass limit dBC  Set by
daytime_door_open       55.0            78.5          46.0        9.0               65.0            65.0    bass

== Scene trims, from 80 dBA indoors (cuts only) ==
Scenario           Master dB  Sub dB  High-pass Hz  Indoor dBA then  Or broadband dB
daytime_door_open        0.0    -1.5            40             80.0             -1.5
The sub trim comes in addition to the master trim. Without a separate sub trim, use the broadband one.
```

The neighbor gets 9 dB less in dBA, but the highest indoor level is still 78.5 dBA, because now the bass sets it. **Aiming helps with voices
and guitars. For the bass, turn the subwoofer down.** Here a sub trim of -1.5 dB is enough to stay at 80 dBA.

## 4. Measure your own door

1. Aim the speakers at the bay. Play a steady signal, such as pink noise, at a moderate level, by day. Do not touch the volume until you are done.
2. Stand 1 m outside the door. Read the level with the door **open**, in dBA and in dBC.
3. Close the door and read both again at the same spot.
4. Turn the sound off and read the background. If it is less than 10 dB below a reading, that reading is not reliable.
5. Open minus closed is the loss of your door. The dBC difference stands for the bass only if the signal has plenty of bass.

Say the door takes only 12 dB in dBA and 3 dB in dBC:

```sh
python3 examples/neighbor-noise/property_line_budget.py --distance-m 15 --door-state closed --closed-door-tl-dba-db 12 --closed-door-tl-bass-db 3 | sed -n '/^== Highest/,/^The sub trim/p'
```

```text
== Highest indoor level that is safe for the neighbor ==
Scenario             Limit dBA  Max indoor dBA  Neighbor dBA  Margin dB  Neighbor bass dBC  Bass limit dBC  Set by
daytime_door_closed       55.0            81.5          46.0        9.0               65.0            65.0    bass
evening_door_closed       50.0            76.5          41.0        9.0               60.0            60.0    bass
late_night_quiet          45.0            71.5          36.0        9.0               55.0            55.0    bass

== Scene trims, from 80 dBA indoors (cuts only) ==
Scenario             Master dB  Sub dB  High-pass Hz  Indoor dBA then  Or broadband dB
daytime_door_closed        0.0     0.0             -             80.0              0.0
evening_door_closed        0.0    -3.5            40             80.0             -3.5
late_night_quiet           0.0    -8.5            40             80.0             -8.5
The sub trim comes in addition to the master trim. Without a separate sub trim, use the broadband one.
```

Every closed-door level is now 2 dB lower than with the assumptions. The bass loss of the door decides, not the 12 dB.

Then measure at the property line itself, with your own music. **That reading counts, not the calculation.**

### If a value cannot be used

The script prints one line to standard error and ends with exit status 2:

```sh
python3 examples/neighbor-noise/property_line_budget.py --distance-m nan; echo "exit status $?"
```

```text
error: argument --distance-m: must be a finite number
exit status 2
```

| Exit status | Meaning |
|---|---|
| 0 | The report was printed. This does not mean that you are within the limit now |
| 1 | A check of the report failed. Do not use it |
| 2 | An option cannot be used |

## From the budget to scenes

A [listening scene](../listening-scenes.md) keeps the settings for one situation. A [quiet-hours rule](../playback-schedules.md) asks for a scene
or a volume ceiling at a certain time. The report does not create either: you carry the numbers over.

With the results for 15 m, and 80 dBA indoors as the reference:

| Situation | Scenario | Sub trim to add | Set the volume ceiling at | How to start it |
|---|---|---|---|---|
| Daytime, door open | `daytime_door_open` | 0 dB | 78.5 dBA indoors | By hand, when you open the door |
| Daytime, door closed | `daytime_door_closed` | 0 dB | 80 dBA indoors | By hand |
| Evening, door closed | `evening_door_closed` | -1.5 dB | 80 dBA indoors | Rule for the evening |
| Late night, door closed | `late_night_quiet` | -6.5 dB | 80 dBA indoors, better far less | Rule for the quiet hours |

No rule knows whether the door is open. Rules go by the clock, so **close the door before the evening rule begins**.

### Carry the trims over

- **Sub trim.** A scene has the field `sub_trim_db`, from -12 to 0 dB. It is the highest trim allowed and is **not added** to yours. If your
  subwoofer was at -3 dB when the garage was at the reference level, and the report says -6.5 dB, enter -9.5 dB. If the sum is below -12 dB, lower the volume
  as well.
- **Master or broadband trim.** A scene has no such field. Use the volume ceiling, `max_volume_pct`. It is a percentage and not a level in dB:
  play your usual music, lower the volume until the meter shows the target indoors, and enter the percentage that you see.
- **Without a subwoofer trim**, set the ceiling by the broadband trim: at night 80 - 6.5 = 73.5 dBA.
- **High-pass.** A scene has no field for it. A low shelf in `filters` can lower the bass instead, as in the example below.

A late-night scene, as arguments for `scene_save`. The ceiling of 25 is only an example:

```json
{"id": "garage-late-night", "name": "Garage late night", "sub_trim_db": -6.5, "max_volume_pct": 25,
 "filters": {"mains": [{"type": "Lowshelf", "freq": 120, "q": 0.7, "gain": -4}], "sub": []}}
```

A rule for it, as arguments for `schedule_save`. Save the scene first:

```json
{"id": "garage-night", "name": "Garage night", "days": "all", "start_hhmm": "22:00", "end_hhmm": "07:00",
 "max_volume_pct": 25, "scene_id": "garage-late-night"}
```

If your local rule is strict, `"action": "stop_playback"` is the safer choice for the night.

### Know the limits of scenes and rules

- **A scene replaces your EQ, also a measured room correction.** Put the cuts that you want to keep into its `filters`. Or use a rule with only
  a ceiling and no scene.
- **The ceiling works once**, when the scene or rule is applied. Somebody can turn the volume up again.
- **Rules do nothing by themselves.** Something has to call `schedule_evaluate` with `apply: true`
  ([how that works](scenes-and-automation-recipes.md#when-you-want-the-rules-to-act)).
- **Applying a scene that changes the sound stops the music** until the next Play. When a rule ends, nothing is restored.

### No loudness compensation late at night

At low levels the ear loses bass first, and [loudness compensation](../loudness-planner.md) makes up for it. It cuts the mids and keeps the
bass, and **bass is what passes through the door**. That is why neighbor scenes for quiet hours leave it out. The report still lists the
filters as an option. If you use them, do not turn the volume up afterwards.

### Start from an existing example

The [scene pack](scenes-and-automation-recipes.md#the-five-scenes) has `open-door-driveway`, with a sub trim of -6 dB, and
`quiet-hours-neighbor-safe`, with -12 dB and no loudness compensation. It also has
[rules for weeknights and weekends](scenes-and-automation-recipes.md#quiet-hours-that-respect-the-neighbors). Compare their trims with your report
and set the ceilings with a meter. For a whole system planned around close neighbors, see the blueprint
[`suburban-neighbor-friendly.json`](../../examples/garage-builds/suburban-neighbor-friendly.json).

## Checklist

**Once**

- [ ] Look up the local limits, the hours, and how the level is measured.
- [ ] Measure the distance from the garage door to the nearest property line.
- [ ] Run the calculator with your distance and your limits.
- [ ] Measure your door, open and closed, in dBA and dBC.
- [ ] Measure at the property line in dBA and dBC, with your own music. Write down the volume setting.
- [ ] Repair worn door seals and stop rattling panels ([vibration advisor](../vibration-advisor.md)).
- [ ] Talk to the neighbors, give them a phone number, and ask what they hear. Bass in a bedroom does not show on your meter.

**Every time**

- [ ] Aim the speakers away from the nearest neighbor.
- [ ] If it is too loud outside, **turn the subwoofer down first**, then everything else.
- [ ] Bring the speaker closer to the listeners instead of turning it up.
- [ ] Do not boost the bass that the open door takes away.
- [ ] Close the door in the evening, and lower the bass too: the door alone is not enough.
- [ ] Never close the door on a running engine or a fuel-burning heater. Carbon monoxide kills.
- [ ] If somebody complains, turn it down at once and measure later.

**Protect your ears.** From 85 dBA, long exposure can harm hearing, and it is louder inside than on the driveway. The script
notes it when the highest indoor level reaches 85 dBA. That level is a ceiling for the neighbor's sake and never a target for you.

## Limitations

- **It is an estimate and not legal advice.** Only a measurement at the property line shows what arrives there.
- **The closed door is an assumption** until you measure it. Walls, windows, the roof and a shared wall to a house are not modeled.
- **The bay is treated as a small source.** Near a wide door the level falls more slowly, and the neighbor may get more than calculated.
- **Weather, reflections and background noise are left out.** On a calm, clear night sound can carry further, and there is less noise to hide it.
- **The bass is one number**, dBC minus dBA, 10 dB by default. Bass-heavy music has more: measure yours and set `--bass-offset-db`. Single
  low notes and room modes can stand out more than the number says.
- **The levels are steady ones.** A drum hit is louder than the average, and some rules limit the peaks.
- **Being within the limit is not the same as not bothering anyone.**

## Run the tests

```sh
python3 -m unittest examples/neighbor-noise/test_property_line_budget.py
```

## Where next

- [Open door advisor](../open-door-advisor.md): the model, its formulas and [driveway etiquette](../open-door-advisor.md#driveway-etiquette)
- [Listening scenes](../listening-scenes.md) and [quiet hours](../playback-schedules.md): every field and tool
- [Scenes and automation recipes](scenes-and-automation-recipes.md): a complete pack to copy
- [Loudness planner](../loudness-planner.md): quiet listening without a boost
