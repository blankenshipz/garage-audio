# Garage amp rack: heat, airflow and power budget

How to build an amplifier rack that survives a dusty, unconditioned garage: how much heat it makes, what a dust filter does to the fan,
which fans to buy, and why the table saw must not share its breaker. A small planner checks one whole rack before you cut any wood.

> **Status:** every figure in the output blocks is calculated by the planner from example values. **Nothing here was measured on a real
> rack**, and none of it is an electrical inspection. Use the nameplates of your own gear, put a thermometer in the finished rack, and
> leave outlets, breakers and wiring in the wall to a licensed electrician.

| You want to | Go to |
|---|---|
| Know what can hurt somebody | [Safety first](#safety-first) |
| Check a rack in one minute | [Run the planner](#run-the-planner) |
| Choose an amplifier for a hot garage | [Why class AB amplifiers bake](#why-class-ab-amplifiers-bake) |
| Choose a dust filter | [Sawdust and filters](#sawdust-and-filters) |
| Buy fans that are strong enough and quiet | [Size the fans](#size-the-fans) |
| Know why the breaker trips when the saw starts | [One breaker, one saw](#one-breaker-one-saw) |
| Stop the GFCI from tripping, safely | [GFCI and inrush](#gfci-and-inrush) |
| See complete examples | [The seven presets](#the-seven-presets) |
| Look up an option | [Command reference](#command-reference) |
| Know what is not checked | [Limits](#limits) |

Files: [`plan_garage_rack.py`](../../examples/rack-thermal/plan_garage_rack.py), standard library only, and
[its tests](../../examples/rack-thermal/test_garage_rack.py). The planner only prints a report. It reads no sensor, switches nothing and
writes nothing. The formulas and limits are those of the [rack thermal advisor](../rack-thermal-advisor.md) and the
[power and grounding advisor](../power-grounding-advisor.md). For hum, condensation, UPS and speaker wire, see
[Power, grounding, climate and rack safety](power-and-rack-safety.md).

## Safety first

- **Never lift the safety earth.** No cheater plug, no cut ground pin, not even to test for hum.
- **Never bypass a GFCI or RCD.** If it trips, find out why.
- **Never fit a larger breaker or fuse.** It protects the wire in the wall, not your music.
- **Unplug the rack before you drill, wire a fan or clean a filter.** Keep metal chips out of the devices. A mains-powered fan is mains
  wiring; a low-voltage DC fan with its own listed supply is the easier choice.
- **Never cover the vents of a device or defeat its thermal protection.** An amplifier that shuts down needs air, not a reset.
- **Dust and heat are a fire risk together.** Clean sawdust off warm gear and out of the cabinet, with the power off. Metal dust also
  conducts: keep it away from electronics altogether.
- **Stop using anything that shocks, smells, buzzes at the outlet or gets hot**, and call an electrician.

## Run the planner

Run every command from the root of the checkout. Start from the preset that is closest to your rack:

```sh
python3 examples/rack-thermal/plan_garage_rack.py --list-presets
```

```text
open-frame-class-d       Open-frame class D 2.1 rack on a dedicated 20 A GFCI circuit
quiet-fan-studio         Studio rack in a conditioned room with two quiet, slow exhaust fans
filtered-cabinet-summer  Enclosed cabinet behind a dense MERV 11 dust filter in a 35 C summer garage
class-ab-summer          Class AB amplifier in a fan-cooled MERV 8 cabinet at 35 C: fine only while the fans run
shared-20a-compressor    Vented class D rack that shares a 20 A GFCI circuit with an air compressor
sealed-class-ab          Two hot class AB amplifiers in a wooden cabinet whose HEPA filter is clogged shut, so it is sealed
shared-15a-table-saw     Class D rack and a subwoofer on one 15 A garage breaker with a table saw and a dust collector
```

Then replace what is different in your garage. Every option overrides one value of the preset:

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset class-ab-summer --ambient-c 40
```

The report has three sections:

| Section | Question |
|---|---|
| **Thermal** | Could the cabinet lose the heat with every opening shut, through its walls alone? |
| **Ventilation** | How warm does it get with the vents, fans and filter that you plan? |
| **Circuit** | Can the breaker and the wire carry the rack and everything else that shares them? |

**The worst section decides the overall status, with one exception.** Unless the layout is `sealed`, the ventilation decides about the
heat, and a thermal `FAIL` counts as a `WARN`. Such a rack is fine only while its air moves, and the report says so.

`PASS` means that the values you typed in fit together. It does not mean that the rack is safe.

## Why class AB amplifiers bake

What an amplifier draws from the wall and does not send to the speakers stays in the rack as heat:

```text
heat = idle power + average output * (1 / efficiency - 1)
```

The efficiency that counts is the one at the **average** output, not the one on the data sheet at full power. Music averages about 1/8 of
the rated power. There a class AB output stage reaches about 0.28 at best, while class D stays far more efficient. The same 400 W rated
amplifier, playing the same 50 W average:

| Amplifier | Efficiency | Heat in the rack |
|---|---|---|
| Class D | 0.85 | 17 W |
| Class AB, default of the advisor | 0.55 | 56 W |
| Class AB, as the planner counts it | 0.27 | 150 W |

**The class AB amplifier heats the rack about nine times as much for the same music.** The default of the advisor is too optimistic at
music levels, and the advisor says so in its advice; see [kinds and defaults](../rack-thermal-advisor.md#kinds-and-defaults). The planner
therefore uses 0.27.

**Summer makes it worse twice.** The cabinet can only give heat to air that is cooler than itself. With a target of 45 °C inside:

| Garage | Rise allowed | Air needed for the 175 W rack of `class-ab-summer` | Closed steel cabinet can lose |
|---|---|---|---|
| 35 °C | 10 °C | 31 CFM | 121.5 W |
| 40 °C | 5 °C | 62 CFM | 60.8 W |
| 45 °C | 0 °C | No airflow is enough | Nothing |

Five degrees more in the garage double the airflow you need. At 45 °C no fan helps, because it blows in air that is already as hot as the
target. Move the rack, or leave it off until the evening.

**What to do, best first:** use class D; put the rack in a cooler room, and run speaker cable to the garage; use a larger cabinet; add
airflow. A class AB amplifier that you love can stay, but it needs a fan, and somebody who cleans the filter.

## Sawdust and filters

An open rack is the coolest rack. In a room without woodworking it is also the best one. Next to a table saw it is not: fine dust settles
on heatsinks and circuit boards, clogs the small fans inside the devices and holds the heat in. So the rack goes into a cabinet, the
cabinet needs air, and the air needs a filter. **Each step costs cooling.**

A small fan moves its rated CFM only in free air. Behind a filter it moves less. The advisor multiplies by a factor:

| `--filter` | Air that is left | Good for |
|---|---|---|
| `none` | 100 % | A clean room |
| `coarse_mesh` | 90 % | Lint, insects and chips |
| `merv8` | 75 % | Common workshop dust. A good start |
| `merv11` | 60 % | Fine dust, with stronger fans. Always a warning |
| `hepa` | 35 % | Seldom sensible in front of a small fan. Always a warning |

**These are rules of thumb for a clean filter**, not measurements of a product. The real loss depends on the fan curve, the area of the
filter and the speed of the air. This is what the factors do to `class-ab-summer`, with its two 60 CFM fans:

| Filter | Air that passes | Inside at 35 °C | Free-air rating needed |
|---|---|---|---|
| `none` | 120 CFM | 37.6 °C | 31 CFM |
| `coarse_mesh` | 108 CFM | 37.9 °C | 35 CFM |
| `merv8` | 90 CFM | 38.4 °C | 42 CFM |
| `merv11` | 72 CFM | 39.3 °C | 52 CFM |
| `hepa` | 42 CFM | 42.3 °C | 89 CFM |

### What clogging does

The planner does not predict how fast a filter clogs. You can still ask "what if". Lower `--fan-cfm` until the airflow is what a dirty
filter might leave:

| Command option | Air that passes | Inside | Overall |
|---|---|---|---|
| `--fan-cfm 60` (clean) | 90 CFM | 38.4 °C | `WARN` |
| `--fan-cfm 40` | 60 CFM | 40.1 °C | `WARN` |
| `--fan-cfm 30` | 45 CFM | 41.9 °C | `WARN` |
| `--fan-cfm 20` | 30 CFM | 45.3 °C | `FAIL` |
| `--fan-cfm 10` | 15 CFM | 55.6 °C | `FAIL` |

The first half of the airflow costs 3.4 degrees. The next third costs another 13.7. **That is why a neglected filter seems harmless for a
long time and then is not.** A filter that is clogged shut is no filter but a wall: plan it with `--layout sealed`.

- **Use a large filter.** Twice the area slows the air down, costs less airflow and takes longer to clog.
- **Filter the intake**, and seal the gaps around it, or the dust takes the way around.
- **Place the intake away from the saw**, not at floor level where the dust collects.
- **Write the date of the last cleaning on it.** Look at it every two weeks while you work with wood.
- **Leave a thermometer in the rack**, near the top. A reading that creeps up at the same volume means a dirty filter.

## Size the fans

**1. Find the airflow.** The planner prints it. By hand, in degrees Celsius:

```text
required CFM          = 1.76 * heat in W / (target - garage temperature)
required free-air CFM = required CFM / filter factor
```

For `class-ab-summer` that is 1.76 * 175.19 / 10 = 30.8 CFM through the cabinet, and 30.8 / 0.75 = 41.1 CFM on the box of the fan.

**2. Add a reserve.** That number is for a clean filter on the day you planned for. The preset has 120 CFM installed, almost three
times as much. The reserve pays for the hotter day, the dirty filter, and cables in the way.

**3. Keep it quiet.** The advisor warns above **35 dBA at 1 m**, all counted fans together. Equal fans add up: two are 3 dB louder than
one, four are 6 dB louder. So two fans of 26 dBA make 29 dBA, and two of 33 dBA make 36 dBA:

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset class-ab-summer --fan-dba 33
```

```text
...

== Ventilation: planned airflow: WARN ==
...
  Airflow of this plan                    90 CFM
...
  Fan noise at 1 m                        36.01 dBA
...
    [WARN] fan_noise: The fans make 36.0 dBA at 1 m; up to 35 dBA are fine.
...

Overall: WARN (thermal WARN, ventilation WARN, circuit PASS)
```

A large fan that turns slowly moves the same air with less noise than a small fast one. If you leave out the noise, that check is
`SKIPPED`, which is not a pass.

**4. Choose the layout.** Warm air rises, so the intake is always low and the exhaust high.

| `--layout` | What it is | How it is counted |
|---|---|---|
| `passive_vents` | Vents low and high, no fan | Walls and rising warm air together. `--vent-area-cm2` is intake **and** exhaust, only the open part of the grille |
| `active_exhaust` | Fans blow out at the top, air enters below | The fans alone. The walls are left out, on the safe side |
| `push_pull` | Fans at the intake and the exhaust | The fans of **one side** |
| `sealed` | No opening | The walls alone |

**`push_pull` does not double the airflow.** The exhaust fan moves the same air as the intake fan. With two fans in and two out,
`--fan-count` is 2, not 4. The result is therefore the same as for two exhaust fans, 90 CFM in `class-ab-summer`. In practice the
second pair helps against the resistance of a filter, but the planner does not count that. The fans opposite can add up to 3 dB that
the noise figure leaves out.

**5. Ask what happens when one fan fails.** Try the rack with one fan instead of two:

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset class-ab-summer --fan-count 1
```

```text
...

== Ventilation: planned airflow: PASS ==
...
  Airflow of this plan                    45 CFM
  Estimated inside temperature            41.85 C
...
  Headroom to the target                  3.15 C
...

Overall: WARN (thermal WARN, ventilation PASS, circuit PASS)
```

It still stays below the target, with 3 degrees left. That is a good reason to buy two fans. In reality it is worse than that: the
opening of the dead fan lets air in at the top, past the devices, unless it has a flap. The planner does not count that.

## One breaker, one saw

The rack itself is a small load. The class D rack of the presets draws about 2 A at loud music. What shares its circuit is the problem.
The same rack on a 15 A circuit with 15 m of 14 AWG wire, together with different tools:

| Also on the circuit | Running | Worst start | Times the breaker | Voltage drop at that start | Circuit |
|---|---|---|---|---|---|
| Nothing | 2.1 A | 9 A | 0.6 | 1.9 % | `PASS` |
| Miter saw | 13.5 A | 48 A | 3.2 | 9.9 % | `WARN` |
| Dust collector, 1100 W | 13.6 A | 71 A | 4.7 | 14.7 % | `WARN` |
| Table saw | 16.0 A | 72 A | 4.8 | 14.8 % | `FAIL` |
| Table saw and dust collector | 27.5 A | 85 A | 5.7 | 17.6 % | `FAIL` |

Try your own mix. `--no-shared-loads` clears the tools of the preset, and the other options add new ones:

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset shared-15a-table-saw --no-shared-loads --add-shared-load miter_saw
```

```text
...

== Circuit: WARN ==
...
  Running current                         13.55 A
  Part of the breaker                     90.3 %
  80 % limit                              12 A
  Worst start                             47.76 A
  Worst start, times the breaker          3.18 x
...
  Voltage drop, worst start               9.89 %
...
    [WARN] continuous_load: Everything together draws 13.5 A, above 12 A (80 % of the breaker). That is only acceptable for a short time.
    [WARN] peak_load: Peaks of all loads at once reach 28.8 A, above the 15 A of the breaker.
    [WARN] starting_current: When miter_saw starts, the current reaches about 48 A, 3.2 times the breaker rating: the breaker may trip.
...
    [WARN] gfci: Nuisance trips are likely: miter_saw shares a GFCI with other loads, and one trip switches everything off.
    [WARN] audio_sharing: The audio gear shares the circuit with miter_saw: clicks, dips and hum are likely.
...

Overall: WARN (thermal PASS, ventilation PASS, circuit WARN)
```

Four things go wrong, and they are different:

1. **Overload.** More current than the breaker is rated for. It trips after seconds or minutes, once it is warm. A table saw and its dust
   collector usually run together, so this pair alone is too much for 15 A.
2. **The 80 % rule.** The NEC wants a breaker to carry 125 % of what runs for three hours or more, plus all the rest. For continuous loads
   alone that leaves 12 A of 15, and 16 A of 20. The advisor counts audio gear, heaters and refrigerators as continuous, and saws and
   compressors as not.
3. **Starting current.** A motor draws several times its running current until it is up to speed. The advisor counts 4 times for a miter
   saw, 5 for a table saw, and 6 for a compressor or a dust collector. It warns above 3 times the breaker rating and fails above 5 times.
4. **Brownout.** The starting current also flows through the wire in the wall, and the voltage falls for everything on the circuit. At
   17.6 % less, 120 V are about 99 V for a moment. Lights dim, and a streamer or DAC can restart. If the amplifiers are still on, that
   can reach the speakers as a thump.

**The voltage drop grows with the length of the wire.** With `--length-m 30` the miter saw pulls the voltage down by 19.8 % instead of
9.9 %. An extension cord is not included, and makes it worse.

**A larger breaker is not the cure.** On the wire that is there, the planner refuses it as it must:

```text
python3 examples/rack-thermal/plan_garage_rack.py --preset shared-15a-table-saw --breaker-amps 20
```

```text
...

== Circuit: FAIL ==
  Breaker                                 20 A
...
  Copper wire                             14 AWG
...
    [FAIL] breaker_capacity: Everything together draws 27.5 A, more than the 20 A of the breaker.
    [FAIL] continuous_load: 125 % of the 2.1 A that run for hours and the other 25.3 A need a breaker of 28.0 A (NEC), more than the 20 A.
...
    [FAIL] wire_size: 14 AWG copper must not be on a breaker above 15 A, and this one has 20 A: the wire can overheat inside the wall.
...

Overall: FAIL (thermal PASS, ventilation PASS, circuit FAIL)
```

A new 20 A circuit with 12 AWG wire (`--circuit us_20a_120v`) does not carry this mix either: 27.5 A are still more than 20 A.
**The cure is a separate circuit**: one for the audio, others for the machines. Until then, do not play music while the saw runs.

## GFCI and inrush

A GFCI (RCD in Europe) compares the current that goes out with the current that comes back. If a few milliamperes are missing, perhaps
through a person on a damp concrete floor, it switches off. In a garage it saves lives.

**Why it trips for nothing.** Motors and heaters leak a little current even when they are healthy, and a motor start is electrically noisy.
On a shared GFCI these small leaks add up. One trip then switches off everything behind it: the DAC in the middle of a song, and a freezer
that nobody looks at until Monday.

| Do | Never |
|---|---|
| Give each large motor, heater and freezer its own circuit with its own GFCI | Bypass the GFCI, or move the plug to an outlet without one |
| Unplug one device at a time to find the leaking one, and retire it | Reset it again and again without looking for the cause |
| Put an alarm on a freezer | Cut the ground pin, so that "the leak has nowhere to go" |
| Ask an electrician if it trips with nothing plugged in | Fit a larger breaker |

A circuit without a GFCI is a warning, even for a rack that is otherwise fine:

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset open-frame-class-d --no-gfci
```

```text
...

== Circuit: WARN ==
...
    [WARN] gfci: The circuit has no ground-fault protection. In a garage it is required by most codes and saves lives.
...

Overall: WARN (thermal PASS, ventilation PASS, circuit WARN)
```

**Inrush is not leakage.** It is the short surge when something is switched on: motors that spin up, and the empty capacitors of an
amplifier. Leakage trips the GFCI; inrush trips the breaker.

- **Switch on one thing at a time**: workshop loads, computer, DAC, then amplifiers and subwoofers. Switch off in reverse. See the
  [switching order](../power-grounding-advisor.md#switching-order).
- **After a power failure everything starts at once.** Switch the tools and the amplifiers off before the power returns, or use a sequencer.
- **A large motor can get a soft starter.** That is a question for an electrician.

## The seven presets

The presets are made-up examples. All output below is real output of the planner, shortened: `...` stands for lines that were left out.
In every preset but `filtered-cabinet-summer` and `sealed-class-ab`, a powered subwoofer stands outside the rack: it loads the circuit
and does not heat the cabinet. `sealed-class-ab` has none, and `filtered-cabinet-summer` has the amplifier of the subwoofer in the rack.

### `open-frame-class-d`: the easy one

A class D 2.1 system in an open frame, on its own 20 A circuit. Right for a clean garage.

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset open-frame-class-d
```

```text
...

== Thermal: closed cabinet without airflow: PASS ==
  Rack heat                               39.62 W
  Closed cabinet can lose                 172.12 W
...

== Ventilation: planned airflow: PASS ==
  Required airflow                        4.65 CFM
...
  Airflow of this plan                    143.51 CFM
  Estimated inside temperature            30.43 C
...

== Circuit: PASS ==
...
  Running current                         2.14 A
  Part of the breaker                     10.71 %
...
  Worst start                             9.32 A
...

Overall: PASS (thermal PASS, ventilation PASS, circuit PASS)
```

40 W is an old light bulb. The inside is half a degree warmer than the room, and the circuit is at 11 %. The advisor knows no open
frame, so this is a cabinet with 5000 cm² of vents. Do not read the 143.51 CFM as a measured draught.

### `quiet-fan-studio`: a rack you can sit beside

A conditioned room at 25 °C, a stricter target of 35 °C, and two slow fans of 20 dBA behind a coarse mesh.

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset quiet-fan-studio
```

```text
...

== Thermal: closed cabinet without airflow: PASS ==
  Rack heat                               41.82 W
  Closed cabinet can lose                 288 W
...

== Ventilation: planned airflow: PASS ==
  Required airflow                        7.36 CFM
  Required free-air rating behind filter  8.18 CFM
  Airflow of this plan                    63 CFM
  Estimated inside temperature            26.17 C
...
  Fan noise at 1 m                        23.01 dBA
...

== Circuit: PASS ==
...
  Running current                         2.23 A
...

Overall: PASS (thermal PASS, ventilation PASS, circuit PASS)
```

The fans have almost eight times the airflow that is needed. That is the way to a quiet rack: too much fan, running slowly.

### `filtered-cabinet-summer`: dust first

A class D amplifier and a subwoofer amplifier behind a dense MERV 11 filter, at 35 °C.

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset filtered-cabinet-summer
```

```text
...

== Thermal: closed cabinet without airflow: PASS ==
  Rack heat                               62.85 W
  Closed cabinet can lose                 121.5 W
...

== Ventilation: planned airflow: WARN ==
  Required airflow                        11.06 CFM
  Required free-air rating behind filter  18.44 CFM
  Airflow of this plan                    36 CFM
  Estimated inside temperature            38.07 C
...
  Fan noise at 1 m                        28 dBA
...
    [WARN] dust_filter: The merv11 filter lets about 60 % of the free airflow through, and less as it clogs.
...
    - Use a coarser filter, or a larger one with stronger fans, and clean it often.

== Circuit: PASS ==
...

Overall: WARN (thermal PASS, ventilation WARN, circuit PASS)
```

The heat is no problem. The `WARN` is about the filter: a dense one chokes a small fan early. With `--filter merv8` the
same rack is a `PASS` at 37.46 °C. If your dust is so fine that you need MERV 11, keep it, use a large one, and clean it often.

### `class-ab-summer`: fine only while the fans run

One class AB amplifier of 400 W in the same cabinet, with two fans behind MERV 8.

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset class-ab-summer
```

```text
...

== Thermal: closed cabinet without airflow: FAIL (counts as WARN) ==
  Rack heat                               175.19 W
  Closed cabinet can lose                 121.5 W
...
  Cooling needed                          active
...
    [FAIL] passive_cooling: The devices give off 175.2 W, and the closed cabinet loses up to 121.5 W at 45 C inside.
...

== Ventilation: planned airflow: PASS ==
  Required airflow                        30.83 CFM
  Required free-air rating behind filter  41.11 CFM
  Airflow of this plan                    90 CFM
  Estimated inside temperature            38.43 C
...
  Headroom to the target                  6.57 C
  Fan noise at 1 m                        29.01 dBA
...

== Circuit: PASS ==
...
  Running current                         3.76 A
...
  Worst start                             25.2 A
...

== Notes ==
  - This rack depends on its airflow: without it, the closed cabinet is too hot. Clean the filter, and check the temperature inside.
...

Overall: WARN (thermal WARN, ventilation PASS, circuit PASS)
```

This is the exception to the worst-section rule at work. The closed cabinet fails, the fans rescue it, and the result is a `WARN` that
no fan can remove. Take the fans away with `--layout sealed` and it is a `FAIL` at 49.4 °C. Consider a fan alarm or a
temperature switch that turns the amplifier off.

### `shared-20a-compressor`: the surprise guest

A cool class D rack, but an air compressor on the same 20 A circuit.

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset shared-20a-compressor
```

```text
...

== Thermal: closed cabinet without airflow: PASS ==
  Rack heat                               39.62 W
...

== Ventilation: planned airflow: PASS ==
...
  Estimated inside temperature            34.33 C
...

== Circuit: WARN ==
...
  Running current                         13.91 A
  Part of the breaker                     69.53 %
...
  Worst start                             72.73 A
  Worst start, times the breaker          3.64 x
  Worst starting load                     air_compressor
...
  Voltage drop, worst start               9.47 %
...
    [WARN] peak_load: Peaks of all loads at once reach 28.6 A, above the 20 A of the breaker.
    [WARN] starting_current: When air_compressor starts, the current reaches about 73 A, 3.6 times the breaker rating: the breaker may trip.
...
    [WARN] gfci: Nuisance trips are likely: air_compressor shares a GFCI with other loads, and one trip switches everything off.
    [WARN] audio_sharing: The audio gear shares the circuit with air_compressor: clicks, dips and hum are likely.
...
    - Give air_compressor its own circuit, or start it first and alone.
...

Overall: WARN (thermal PASS, ventilation PASS, circuit WARN)
```

The running current is fine, and that is the trap. The compressor starts whenever its tank runs low, also in the middle of a
song, and each start pulls 73 A for a moment. With `--no-shared-loads` the same rack is a `PASS`.

### `sealed-class-ab`: the oven

Two class AB amplifiers in a wooden cabinet, behind a HEPA filter that is clogged shut. This one exits with 1:

```text
python3 examples/rack-thermal/plan_garage_rack.py --preset sealed-class-ab
```

```text
...

== Thermal: closed cabinet without airflow: FAIL ==
  Rack heat                               325.37 W
  Closed cabinet can lose                 97.2 W
  Heat density                            1.34 W/l
...
    [FAIL] passive_cooling: The devices give off 325.4 W, and the closed cabinet loses up to 97.2 W at 45 C inside.
    [WARN] heat_density: The cabinet has 1.34 W per litre; more than 1 makes hot spots likely.
...

== Ventilation: planned airflow: FAIL ==
  Required airflow                        57.27 CFM
  Required free-air rating behind filter  163.61 CFM
  Airflow of this plan                    0 CFM
  Estimated inside temperature            68.47 C
...
  Headroom to the target                  -23.47 C
...
    [FAIL] airflow: 57.3 CFM are needed to carry 325.4 W away, but only 0.0 CFM pass.
    [FAIL] internal_temperature: The inside settles at about 68.5 C; the target is 45 C.
...
    - Do not run amplifiers in this sealed cabinet: open it, add vents low and high, or move them out of it.

== Circuit: WARN ==
...
    [WARN] peak_load: Peaks of all loads at once reach 20.2 A, above the 20 A of the breaker.
...

== Notes ==
  - A sealed cabinet has no airflow, so the advisor does not count the hepa filter.
...

Overall: FAIL (thermal FAIL, ventilation FAIL, circuit WARN)
```

68 °C is what the formula gives. A real amplifier would switch off or be damaged on the way there. The
`Required free-air rating` of 164 CFM is the price of HEPA. Opened up, with a MERV 8 filter and two 60 CFM fans, the same rack gets through:

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset sealed-class-ab --layout active_exhaust --filter merv8 --fan-cfm 60 --fan-count 2
```

```text
...

== Thermal: closed cabinet without airflow: FAIL (counts as WARN) ==
...
    [WARN] heat_density: The cabinet has 1.34 W per litre; more than 1 makes hot spots likely.
...

== Ventilation: planned airflow: PASS ==
  Required airflow                        57.27 CFM
  Required free-air rating behind filter  76.35 CFM
  Airflow of this plan                    90 CFM
  Estimated inside temperature            41.36 C
...
  Headroom to the target                  3.64 C
...

== Circuit: WARN ==
...
    [WARN] peak_load: Peaks of all loads at once reach 20.2 A, above the 20 A of the breaker.
...

== Notes ==
  - This rack depends on its airflow: without it, the closed cabinet is too hot. Clean the filter, and check the temperature inside.
...

Overall: WARN (thermal WARN, ventilation PASS, circuit WARN)
```

It is still a `WARN`: 3.6 degrees of headroom, a lot of heat in little space, and a rack that depends on its airflow.

### `shared-15a-table-saw`: the classic garage

One 15 A breaker for the rack, the table saw and the dust collector. This one exits with 1:

```text
python3 examples/rack-thermal/plan_garage_rack.py --preset shared-15a-table-saw
```

```text
...

== Thermal: closed cabinet without airflow: PASS ==
  Rack heat                               39.62 W
...

== Ventilation: planned airflow: PASS ==
...
  Estimated inside temperature            32.32 C
...

== Circuit: FAIL ==
  Breaker                                 15 A
...
  Running current                         27.49 A
  Part of the breaker                     183.26 %
  80 % limit                              12 A
  Worst start                             84.78 A
  Worst start, times the breaker          5.65 x
  Worst starting load                     dust collector
...
  Voltage drop, worst start               17.56 %
...
    [FAIL] breaker_capacity: Everything together draws 27.5 A, more than the 15 A of the breaker.
    [FAIL] continuous_load: 125 % of the 2.1 A that run for hours and the other 25.3 A need a breaker of 28.0 A (NEC), more than the 15 A.
    [WARN] peak_load: Peaks of all loads at once reach 42.1 A, above the 15 A of the breaker.
    [FAIL] starting_current: When dust collector starts, the current reaches about 85 A, 5.7 times the breaker rating: the breaker is likely to trip.
...
    [WARN] voltage_drop: The voltage falls by 5.7 % at the end of the run; at most 3 % is advised. The voltage falls by 17.6 % for a moment at the worst start: lights dim, and a streamer or DAC can restart.
    [WARN] gfci: Nuisance trips are likely: table_saw, dust collector share a GFCI with other loads, and one trip switches everything off.
    [WARN] audio_sharing: The audio gear shares the circuit with table_saw, dust collector: clicks, dips and hum are likely.
...
    - Move loads to another branch circuit, the heater, compressor or saw first.
    - Do not fit a larger breaker or fuse: it protects the wire in the wall.
...

Overall: FAIL (thermal PASS, ventilation PASS, circuit FAIL)
```

The rack is cool and the breaker still trips. The planner assumes that everything runs at once, which is what happens when
you cut with the music on. With `--no-shared-loads` the same 15 A circuit carries the rack at 14 %: a `PASS`.

## Command reference

```text
python3 examples/rack-thermal/plan_garage_rack.py --preset NAME [options]
python3 examples/rack-thermal/plan_garage_rack.py --list-presets [--json]
```

| Option | Values |
|---|---|
| **Start and output** | |
| `--preset` | One of [the seven presets](#the-seven-presets) |
| `--list-presets` | Shows the presets. Goes only with `--json` or `--format` |
| `--json` | The whole report as JSON, the same as `--format json` |
| `--format` | `table` (default) or `json` |
| **Rack** | |
| `--ambient-c` | Temperature at the rack in the hottest hour, -20 to 60 °C |
| `--target-c` | Highest temperature allowed inside, 25 to 50 °C |
| `--cabinet-width-mm`, `--cabinet-height-mm`, `--cabinet-depth-mm` | Outer size, 10 to 10000 mm each |
| `--cabinet-material` | `steel_sheet`, `wood` or `plastic` |
| `--layout` | `sealed`, `passive_vents`, `active_exhaust` or `push_pull` |
| `--filter` | `none`, `coarse_mesh`, `merv8`, `merv11` or `hepa` |
| `--vent-area-cm2` | Free area of intake and exhaust together, 0.1 to 100000 cm². For `passive_vents` |
| `--fan-cfm` | Free-air rating of **one** fan, 0.1 to 100000 CFM |
| `--fan-count` | 1 to 64. With `push_pull` the fans of one side |
| `--fan-dba` | Noise of one fan at 1 m, 0 to 120 dBA |
| `--duty-cycle` | Average output of the amplifiers in the rack as a part of the rated one, 0 to 1. The presets use 0.125 |
| **Circuit** | |
| `--circuit` | `us_15a_120v`, `us_20a_120v`, `eu_16a_230v` or `uk_13a_230v`, with its usual wire |
| `--breaker-amps` | The breaker that is there, 5 to 20 A. The wire stays |
| `--wire-awg` | `14` or `12`, copper |
| `--length-m` | From the panel to the outlet, one way, 0.5 to 150 m |
| `--gfci`, `--no-gfci` | With or without ground-fault protection |
| `--add-shared-load` | One more load on the circuit, outside the rack. Repeatable. `--help` lists the [load presets](../power-grounding-advisor.md#loads) |
| `--dust-collector` | A dust collector, 1100 W unless you give its watts, 0.1 to 10000 |
| `--no-shared-loads` | Takes the tools of the preset off the circuit. Those you add stay |

| Exit code | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. Read the warnings: a script that looks only at the exit code misses them |
| 1 | `FAIL`. Do not build it like this |
| 2 | An option is invalid or refused. One line on the error output, and no report |

This one exits with 2:

```text
python3 examples/rack-thermal/plan_garage_rack.py --preset open-frame-class-d --ambient-c 99
```

```text
error: argument --ambient-c: must be from -20 to 60 C
```

In the JSON, `status`, `exit_code` and `notes` are at the top. Each of `sections.thermal`, `sections.ventilation` and `sections.circuit`
has a `status`, what it `counts_as`, the `figures`, `checks` and `advice`, and in `result` the full report of the advisor:

```sh
python3 examples/rack-thermal/plan_garage_rack.py --preset class-ab-summer --json | python3 -c '
import json, sys
report = json.load(sys.stdin)
print(report["status"], report["exit_code"])
for name, part in report["sections"].items():
    print(name, part["status"], part["counts_as"])
print(report["sections"]["ventilation"]["figures"]["internal_c"])
'
```

```text
WARN 0
thermal FAIL WARN
ventilation PASS PASS
circuit PASS PASS
38.425844
```

## Limits

**The planner judges the numbers that you type in.** It cannot see a blocked vent, a loose terminal or a second outlet on the same breaker.

What the [rack thermal advisor](../rack-thermal-advisor.md#limitations) leaves out:

- **It knows one temperature for the whole cabinet**: steady state, well-mixed air. The place right above an amplifier is hotter. Only the
  heat per litre hints at hot spots. How long it takes to heat up is not calculated.
- **It does not know your devices.** No temperature ratings, no thermal shutdown curves. Many amplifiers are rated for 40 °C ambient, and
  the air in the cabinet is that ambient. Read the data sheet, and set `--target-c` to match.
- **Dust is not modelled.** Not on heatsinks, and not in the filter over time.
- **Sunlight, altitude and hot neighbours are not modelled.** A cabinet in the sun or beside a compressor is hotter. Thin mountain air
  cools less.
- **The filter factors are rules of thumb**, and fans count with their free-air rating. Fan curves, ducts and cables in the way are not
  included.
- **It does not judge humidity or condensation.** See [summer heat, winter condensation](power-and-rack-safety.md#summer-heat-winter-condensation).

What the [power and grounding advisor](../power-grounding-advisor.md#limitations) leaves out:

- **Loads are typical presets, not nameplates**, and so are the inrush multipliers. Your saw can need more.
- **Breaker trip curves are not modelled.** Trips are judged by simple multiples of the rating. Duration, breaker type and
  temperature decide in reality, so "may trip" is not a prediction.
- **GFCI trips are not calculated.** It lists loads that are known to leak; it does not add up milliamperes.
- **It covers one single-phase circuit up to 20 A**, with 14 or 12 AWG copper. No subpanels, 240 V machines on 30 A, generators, extension
  cords or aluminum wire. For metric wire the voltage drop is only a rough guide.
- **It is not an inspection.** It cannot find a missing earth or damaged insulation, and the local code decides.

What the planner itself simplifies:

- **An open frame is a cabinet with very large vents**, and **a clogged filter is a sealed cabinet.** There is nothing in between, except
  the [what-if with a weaker fan](#what-clogging-does).
- **The thermal section always asks for 45 °C.** `--target-c` changes the ventilation section only.
- **All six sides of the cabinet count as free.** A cabinet against a wall or on the floor loses less through its walls. That matters for
  `sealed` and `passive_vents`, and there is no option for it.
- **The class AB efficiency is 0.27 at every `--duty-cycle`.** Near 1/8 that is realistic. At 1/3 a real one is more efficient, so the heat
  is probably overstated; far below 1/8 the output stage is less efficient than that.
- **The starting current of an amplifier grows with its running power in this model.** A high `--duty-cycle` therefore also raises the
  estimated inrush, which a real power supply does not do.
- **An amplifier in the rack draws its heat plus its average output, but never less than its load preset.** Gear outside the rack does not
  follow `--duty-cycle`.
- **The fans themselves are not counted**, neither their heat nor their current. The gear is fixed by the preset: for another
  amplifier, call the advisors [from Python](../rack-thermal-advisor.md#examples).
- **Hum is not checked.** For ground loops see [star grounding and hum](power-and-rack-safety.md#star-grounding-and-hum).

## Checklist

Plan:

- [ ] Measure the garage at the place of the rack, in the hottest hour of a hot day.
- [ ] Read the rated output and the highest ambient temperature of every device.
- [ ] Find out what else is on the breaker: switch it off and see what goes dark.
- [ ] Run the planner with your values. No `FAIL`, and every `WARN` is understood.
- [ ] Run it again 5 degrees hotter, and with half the fan airflow.

Build, with everything unplugged:

- [ ] Intake low with a large filter, exhaust high, gaps sealed, no device vent covered.
- [ ] A free rack unit above each class AB amplifier.
- [ ] Audio on its own circuit with a GFCI; saw, dust collector and compressor on others.

First evening, and after:

- [ ] Switch on in order, with the volume down.
- [ ] Read the thermometer near the top after some hours of music. Compare it with the estimate, and believe the thermometer.
- [ ] Clean the filter on a fixed date. Test the GFCI with its button every month.

## Run the tests

```sh
python3 -m unittest examples/rack-thermal/test_garage_rack.py
```

## Where next

- [Rack thermal advisor](../rack-thermal-advisor.md) and [power and grounding advisor](../power-grounding-advisor.md): formulas and fields
- [Power, grounding, climate and rack safety](power-and-rack-safety.md): hum, condensation, UPS and speaker wire
- [Amplifier matching and speaker load](amp-matching-and-speaker-load.md): how much power you need in the first place
- [Hardware wiring and safety](hardware-wiring-and-safety.md): connecting the gear
- [Seasonal maintenance and care](seasonal-maintenance-and-care.md): the calendar for filters and dust
- [Zone sync and garage climate](zone-sync-and-garage-climate-guide.md): temperature and humidity of the garage itself
