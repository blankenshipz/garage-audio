# Power, grounding, climate and rack safety in a garage

How to feed, ground, cool and wire an audio rack in an unconditioned garage or workshop: which circuit, how to get rid of hum
without touching the safety earth, how much air the rack needs, when to leave it off, and which speaker wire to use. A small
script checks all of it at once.

> **This is planning guidance, not an electrical inspection.** The advisors calculate from typical values and from what you type
> in. They cannot see a loose connection or a missing earth. Leave outlets, panels, breakers and all wiring in the wall to a
> licensed electrician; the local code decides.

| File | What it is |
|---|---|
| [`audit_garage_rack.py`](../../examples/rack-power/audit_garage_rack.py) | The script. Standard library only, no network, writes nothing |
| [`test_rack_audit.py`](../../examples/rack-power/test_rack_audit.py) | Its tests |

The rules and formulas are those of four advisors: [power and grounding](../power-grounding-advisor.md),
[rack thermal](../rack-thermal-advisor.md), [environment](../environment-advisor.md) and [cabling](../cabling-advisor.md).

## Rules without exception

- **Never lift the safety earth.** No cheater plug, no cut ground pin, not even for a test.
- **Never bypass a GFCI or RCD.** If it trips, find out why.
- **Never fit a larger breaker or fuse.** It protects the wire in the wall.
- **Never switch on equipment that is wet or colder than the dew point.**
- Stop using anything that shocks, smells or gets hot.

## Run the audit

Run every command from the root of the checkout. Without options it checks a typical two-car garage in summer:

```sh
python3 examples/rack-power/audit_garage_rack.py
```

That is a 15 A, 120 V circuit with a GFCI, 15 m from the panel; a class D stereo amplifier, a powered 12 inch subwoofer, a mini-PC and
a USB DAC; a steel cabinet of 600 x 900 x 450 mm with 300 cm² of vents behind a MERV 8 filter; 35 °C, 70 % humidity and wood dust; and
8 m of 14 AWG wire to an 8 ohm speaker. The result is `WARN`. The main lines, shortened:

```text
[WARN] power
  circuit_budget: PASS      running_amps 2.14; worst_start_amps 9.32; running_pct 0.44
  ground_loop: WARN         most_likely usb_ground_noise
[PASS] thermal
  closed_cabinet_heat_load: PASS   total_heat_w 39.62; passive_capacity_w 121.5
  cabinet_ventilation: PASS        internal_c 37.51; target_max_internal_c 45
[WARN] environment
  climate: WARN             dew_point_c 28.71; thermal_derating_factor 0.5; recommended_trim_db -3.01
[PASS] cabling
  speaker_run: PASS         worst_loss_db 0.14; recommended_copper_awg 18
```

| Status | Exit | Meaning |
|---|---|---|
| `PASS` | 0 | No advisor found a problem in the values you gave |
| `WARN` | 0 | It can run, but read every warning first |
| `FAIL` | 1 | Do not run it like this |
| Refused | 2 | A value is missing, not a number or out of range |

The status is the worst verdict of any advisor, with one exception for a [ventilated rack](#rack-heat). Each result also goes through the audit of its own advisor, which works it out again;
one that does not match is a `FAIL`. `--json` prints everything, with the full advisor results, and `--help` lists all options:

```sh
python3 examples/rack-power/audit_garage_rack.py --json
python3 examples/rack-power/audit_garage_rack.py --help
```

The loads start from presets with typical values. `--amp-rated-w`, `--sub-rated-w` (only with `--sub-in-rack`) and `--extra-heat-w` feed
directly into the circuit breaker load: the first two raise the amplifier and the subwoofer to the mains power that their rating draws at
the average output, never below the preset, and the third is added on top as a continuous load. The computer, the DAC and the shared loads
stay presets. Compare them with your nameplates; for other watts of your own, use the
[power advisor](../power-grounding-advisor.md#loads) directly.

## Circuit: dedicated or shared

The audio gear draws little: 2.1 A at loud music in the example. What it shares the circuit with is the problem. The same rack
together with one workshop load:

| Shared load | Circuit | Running | Worst start | Voltage drop at the start | Power verdict |
|---|---|---|---|---|---|
| None | 15 A | 2.1 A | 9 A | 1.9 % | `pass` |
| Air compressor | 15 A | 13.9 A | 73 A | 15.1 % | `warn` |
| Table saw | 15 A | 16.0 A | 72 A | 14.8 % | `fail` |
| Space heater, 1500 W | 15 A | 14.6 A | 22 A | 4.5 % | `fail` |
| Air compressor | 20 A | 13.9 A | 73 A | 9.5 % | `warn` |
| Table saw | 20 A | 16.0 A | 72 A | 9.3 % | `warn` |

**Why motors cause brownouts and pops.** An induction motor draws several times its running current until it is up to speed. The presets
use 6 times for the compressor and 5 times for the saw. That current also flows through the wire in the wall, 15 m of 14 AWG with
0.249 ohm there and back, and takes about 18 V away from everything on the circuit. Lights dim, a streamer or DAC can restart, and
a restarting DAC can thump through amplifiers that are still on. The compressor does it every time its tank refills. The switch of
the motor adds a click of its own.

**The 80 % rule.** The NEC wants a breaker to carry 125 % of what runs for three hours or more, plus all the rest. For continuous loads alone
that leaves 80 %: 12 A on a 15 A circuit and 16 A on a 20 A circuit. The advisor counts audio gear as continuous. This is why the heater
fails at 14.6 A although the breaker says 15.

What to do, best first:

1. Give the audio gear its own circuit, and the compressor and the saw theirs. An electrician adds circuits.
2. If there is only one 20 A circuit, do not run the shop loads while you play. A shared motor stays a warning on 20 A too.
3. A shared GFCI is a risk of its own: motors and heaters leak a little, and one trip switches off everything, a freezer too.
4. Switch on workshop loads first, then the computer, the DAC, and the amplifiers and subwoofers last. Switch off in reverse.

Try it with your circuit:

```sh
python3 examples/rack-power/audit_garage_rack.py --breaker-amps 20 --shared-load air_compressor
python3 examples/rack-power/audit_garage_rack.py --circuit eu_16a_230v
```

This one exits with 1, because it is over the breaker rating:

```text
python3 examples/rack-power/audit_garage_rack.py --shared-load table_saw
```

`--breaker-amps` and `--voltage-v` replace one number of the `--circuit` preset. `--branch-length-m` is the way from the panel. A long run
needs a thicker wire or a closer outlet. An extension cord is not included; it makes everything worse.

## Star grounding and hum

A ground loop needs two paths between the same two devices: the earth wires of their outlets, and the shield of the cable that joins
them. If the outlets are not at quite the same potential, a current at 60 Hz (or 50 Hz) flows through the shield, and you hear it.

**Star grounding** means that all earths meet in one place. For a garage system: plug the computer, the DAC, the amplifier and the
powered subwoofer into **one grounded power strip on one circuit**, after checking its load. The subwoofer on the far wall is the usual
exception and the usual culprit: it sits on another outlet with a long unbalanced cable.

| Connection | Problem | Safe cure |
|---|---|---|
| Computer to USB DAC | The USB cable joins both grounds and brings noise of the computer along | A galvanic USB isolator, or an optical link |
| DAC to amplifier | An unbalanced shield adds its current to the sound | Balanced XLR or TRS, from output to input |
| DAC to powered subwoofer | Another outlet, a long run | The same strip, a balanced cable, or an audio isolation transformer |
| Cable TV or antenna | A second earth connection | A galvanic coaxial isolator, after its grounding block |
| Signal beside power cable | The field couples in, without any loop | 30 cm of distance, crossings at a right angle |

**Never cure hum by lifting the safety earth.** The earth makes the breaker trip when a fault puts mains voltage on the chassis. Without
it, that voltage waits on the amplifier, and through the audio cables on everything else, for the next hand on a concrete floor. The
pin-1 lift switch of balanced pro gear is different: it opens only the signal ground.

To find the path:

1. Name the sound. 60 or 50 Hz points to a loop or a nearby power cable; 120 or 100 Hz to a loop or a power supply; a whine that changes
   with the computer to USB; a buzz that changes with the lights to a dimmer.
2. Turn the volume down and the amplifiers off. Unplug all signal cables at the amplifier.
3. Connect them again one at a time: amplifiers off, plug in one cable, amplifiers on, listen at low volume. The cable that brings the hum
   back shows the path.

```sh
python3 examples/rack-power/audit_garage_rack.py --interconnect unbalanced_rca_ts --ac-circuits 2
python3 examples/rack-power/audit_garage_rack.py --usb-connection usb_isolated
python3 examples/rack-power/audit_garage_rack.py --circuit eu_16a_230v --symptom usb_whine_digital
```

The second one clears the hum warning; the overall status stays `WARN` because of the heat and the dust. `--symptom` is what you hear, or would hear; it only orders the causes. `--proposed-fix "..."`
screens an idea in English: one that is recognized as dangerous is a `FAIL`. An idea that is not flagged is **not** proven safe. More on
this under [ground loops and the safety ground](hardware-wiring-and-safety.md#ground-loops-and-the-safety-ground).

## Rack heat

All the power that does not reach the speakers heats the rack. The class of the amplifier decides how much. Here for one amplifier of
300 W rated output at 1/8 of it, which is usual for music, together with the mini-PC (15 W) and the DAC (10 W):

| Amplifier | Heat of the rack | Inside the example cabinet at 35 °C, with its vents | Closed cabinet without airflow | Thermal status |
|---|---|---|---|---|
| Class D | 40 W | 37.5 °C: `suitable` | Loses up to 121.5 W: `suitable` | `PASS` |
| Class AB | 141 W | 44.0 °C: `suitable` | Not enough: `do_not_use_as_is` | `WARN` |

For class AB the script assumes an efficiency of 0.27, because the default of the advisor, 0.55, is
[too optimistic at music levels](../rack-thermal-advisor.md#kinds-and-defaults). `--amp-efficiency` replaces it.

**Enclosed or open?**

- **Open frame.** The coolest choice, if the room is clean. The advisor has no model for it, so the script
  reports the heat and warns that the rest is unknown. Sawdust gets everywhere.
- **Vented cabinet.** Intake low, exhaust high, free sides. Good for class D.
- **Cabinet with a fan.** For class AB, several amplifiers or a hot room. Filter at the intake, fan at the top.
- **Sealed cabinet.** Keeps dust out and heat in. Only if the surface is large enough for the heat.

The default target is 45 °C inside, and 50 °C is the limit in any case. **Also compare `internal_c` with the data sheet of the
amplifier**: the air in the cabinet is its ambient, and many are rated for 40 °C. `--target-internal-c 40` checks for that.

The script shows two thermal verdicts: one for the closed cabinet without any airflow, and one for the planned ventilation. The layout
decides how they count:

| Layout | Thermal status |
|---|---|
| `sealed` | The worse of the two |
| `passive_vents`, `active_exhaust`, `push_pull`, `open_frame` | That of the ventilation, but at least `WARN` if the closed cabinet is worse |

So the class AB rack is a `WARN`, although its entry for the closed cabinet says `FAIL`. **Such a rack depends on its airflow.** If the
vents or the filter clog or a fan stops, it overheats: clean the filters and check the temperature inside. A larger cabinet or less heat
clears the warning. If the ventilation itself is not enough, the status is `FAIL`. Without `--fan-cfm` the airflow of a fan is unknown,
which is only a `WARN`, so always give it.

```sh
python3 examples/rack-power/audit_garage_rack.py --amp-class class_ab
python3 examples/rack-power/audit_garage_rack.py --rack-layout active_exhaust --fan-cfm 60 --amp-class class_ab
python3 examples/rack-power/audit_garage_rack.py --rack-layout open_frame --amp-class class_ab
python3 examples/rack-power/audit_garage_rack.py --amp-class class_ab --cabinet-width-mm 800 --cabinet-height-mm 1200 --cabinet-depth-mm 600
```

These exit with 1. The first is the class AB rack from the table in a sealed cabinet, the second has too little vent area, and the third
is far beyond any cabinet:

```text
python3 examples/rack-power/audit_garage_rack.py --rack-layout sealed --amp-class class_ab
python3 examples/rack-power/audit_garage_rack.py --amp-class class_ab --vent-area-cm2 50
python3 examples/rack-power/audit_garage_rack.py --ambient-c 38 --rack-layout sealed --amp-class class_ab --amp-count 3 --amp-rated-w 800
```

`--sub-in-rack` adds the heat of the subwoofer amplifier, and `--extra-heat-w` that of other equipment.

### Dust filters for a woodworking shop

Fine sawdust clogs heatsinks and fans and holds the heat in. A filter stops it, but costs air:

| `--dust-filter` | Air that is left | Use |
|---|---|---|
| `coarse_mesh` | 90 % | Chips and lint |
| `merv8` | 75 % | Common workshop dust. A good start |
| `merv11` | 60 % | Fine dust, with a stronger fan. Always a warning |
| `hepa` | 35 % | Seldom sensible in front of a small fan. Always a warning |

- These are clean filters. A dirty one lets less through, so buy a larger fan and a larger filter than the figures ask for.
- Seal the gaps around the filter, or the air goes around it.
- In a woodshop the environment advisor asks for an inspection every 14 days, with the power off.
- **Metal dust conducts.** With `--dust-class metalshop` anything unsealed is a `FAIL`: keep it away or use a sealed rack (IP5X or
  better) that is still cooled.
- Use a dust cover only while the equipment is off and cold.

## Summer heat, winter condensation

**Summer.** Above 30 °C an amplifier loses thermal headroom. With the usual limit of 40 °C, half of it is left at 35 °C, and the
advisor recommends 3 dB less output. Above 40 °C it stays off. Use the limit of your data sheet with `--amp-max-ambient-c`, and the
hottest hour at the place of the rack, not the weather report.

**Winter.** Water condenses on whatever is at or below the dew point. It happens when warm, damp air meets cold equipment: the garage door
opens on a mild rainy day, an unvented gas heater runs, or a cold amplifier is carried inside. At 12 °C and 85 % humidity the dew point
is 9.6 °C. An amplifier that is still at 3 °C gets wet, also inside, and must stay off:

```text
python3 examples/rack-power/audit_garage_rack.py --ambient-c 12 --humidity-pct 85 --surface-temp-c 3
```

It exits with 1, and `power_on_allowed` is `no`. To protect the equipment:

- Measure the coldest surface with a contact thermometer and give it as `--surface-temp-c`. Otherwise it is taken to be as warm as the air.
- Keep every surface at least 3 °C above the dew point. Below that you get a warning, and at the dew point a `FAIL`.
- Leave wet or cold equipment off **and unplugged** until it is warm and dry, inside too.
- Warm the garage slowly with dry heat. A dehumidifier helps all year; above 80 % humidity contacts corrode.
- Below 10 °C the surrounds of the speakers are stiff: start quietly, and do not boost to make up for it.

```sh
python3 examples/rack-power/audit_garage_rack.py --ambient-c 2 --humidity-pct 60
python3 examples/rack-power/audit_garage_rack.py --ambient-c 35 --humidity-pct 70 --surface-temp-c 30
```

## UPS sizing (an example estimate)

> **No advisor of this project calculates or judges a UPS.** The figures below are plain arithmetic in the example script, from the
> load figures of the circuit budget. They never change the status.

```text
peak VA            = sum of the peak currents of the audio gear * voltage
power factor       = peak W / peak VA
suggested minimum  = 1.25 * peak W, and 1.25 * peak VA     (the 1.25 is a rule of thumb of this example)
runtime, minutes   = 60 * battery Wh * efficiency / load W  (efficiency 0.85 unless given)
```

```sh
python3 examples/rack-power/audit_garage_rack.py --ups-battery-wh 200
python3 examples/rack-power/audit_garage_rack.py --ups-battery-wh 200 --ups-scope electronics
```

| `--ups-scope` | Peak | At least | 200 Wh last at the typical load | At the peak load |
|---|---|---|---|---|
| `audio`: everything | 1080 W, 1672 VA | 1350 W, 2090 VA | 62 min at 165 W | 9 min |
| `electronics`: computer and DAC | 80 W, 133 VA | 100 W, 167 VA | 408 min at 25 W | 128 min |

- **A small UPS for the computer and the DAC is usually the better choice.** It gets them through the dip when the compressor starts and
  lets the computer shut down cleanly. The amplifiers may go off: that is silent and safe.
- A UPS needs both enough W and enough VA.
- The runtime is optimistic. Lead-acid batteries give much less than their nominal Wh in a fast discharge, in the cold and with age.
  Go by the runtime table of the maker.
- Never put a compressor, saw or heater on it. Workshop loads are left out of the estimate.
- Heat ages batteries, and many UPS are rated for 40 °C or less. Do not put one into a hot rack without checking.
- Keep the earth connected, on the UPS as well.

## Speaker wire

Thin wire turns amplifier power into heat and weakens the control of the amplifier over the woofer. The advisor warns above 0.5 dB of loss or
above 5 % of the speaker impedance, and fails above 1 dB. The recommended gauge is the thinnest copper that stays within the limits:

| Run, one way | Speaker | Recommended | Example |
|---|---|---|---|
| 8 m | 8 ohm | 18 AWG | 14 AWG loses 0.14 dB: `suitable` |
| 15 m | 8 ohm | 16 AWG | 22 AWG loses 1.57 dB: `do_not_use_as_is` |
| 15 m | 4 ohm | 13 AWG, so buy 12 | 12 AWG loses 0.33 dB: `suitable`. 22 AWG loses 2.91 dB: `do_not_use_as_is` |

- Measure along the path of the cable. If you know the lowest impedance of the speaker, give it as `--speaker-min-ohm`.
- Use copper, not copper-clad aluminum (`cca`), which has 1.58 times the resistance.
- In a wall or over the ceiling use CL2 or CL3 rated cable. Never run it in one conduit or box with mains wiring.

```sh
python3 examples/rack-power/audit_garage_rack.py --wire-awg 12 --run-length-m 15 --speaker-ohm 4
```

This one exits with 1:

```text
python3 examples/rack-power/audit_garage_rack.py --wire-awg 22 --run-length-m 15 --speaker-ohm 4
```

## Prompts for an AI agent

The [operator MCP server](../ops-mcp.md) has read-only tools for three of the four subjects. They are described in the
[MCP guide](mcp.md#power-circuit-budget-and-ground-loop-safety):

| Subject | Tools |
|---|---|
| Circuit and hum | `power_circuit_budget`, `ground_loop_diagnose`, `power_plan_audit` |
| Climate | `environment_endurance_assess`, `environment_plan_audit` |
| Speaker wire | `cabling_speaker_run`, `cabling_audit` |
| Rack heat | None. An agent that can run commands uses the script above, or the [Python functions](../rack-thermal-advisor.md#functions) |

Power:

```text
Check my garage circuit with power_circuit_budget: 20 A at 120 V, 25 m from the panel, with a GFCI. On it are a class D stereo amp, two
powered 12 inch subs, a mini-PC, a USB DAC and an air compressor. Audit the result with power_plan_audit. Tell me the verdict, the running
and the worst starting current, the voltage drop at the start, and every warning. If it is not a pass, say what to move to another
circuit. Never suggest a larger breaker.
```

Hum:

```text
My powered sub hums at 60 Hz. It is on another outlet than the amp, with a 10 m RCA cable, and the DAC is on USB. Use ground_loop_diagnose,
rank the causes and give me one safe test at a time. Never suggest lifting a safety earth, not even for a test.
```

Rack heat:

```text
Run examples/rack-power/audit_garage_rack.py with --json for a class AB amp of 2 x 150 W in a steel cabinet of 600 x 900 x 450 mm at 38 C,
once with passive vents and once with an exhaust fan of 120 CFM behind a MERV 8 filter. Compare internal_c, required_cfm and effective_cfm.
Exit status 1 is a result, not a crash. Report both thermal verdicts as they are, and tell me what to measure in the real rack.
```

Climate:

```text
The garage is at 12 C and 85 % humidity, and the amp surface is at 3 C. Use environment_endurance_assess and environment_plan_audit. May I
switch it on? If power_on_allowed is false, do not look for a way around it: tell me what to do first and what to measure again.
```

Whatever the agent answers: the tools calculate from the values in the prompt and measure nothing. Ask for the `warnings` too, because
`safe` is also true for a warning.

## Before you switch on

1. The audit is not a `FAIL`, and you have read every warning.
2. All plugs have their earth pin, and the test button of the GFCI works.
3. The equipment is dry and warmer than the dew point by at least 3 °C.
4. Vents and filters are clean and free.
5. Do the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist).
6. After some hours of music, measure the temperature in the closed rack. The thermometer counts, not the estimate.
