# Garage acoustic treatment, concrete absorption and DIY broadband panels

Clap once in an empty garage. The "zing" that follows is the room, and no equalizer removes it. This guide estimates how long
your garage rings, how many DIY panels change that, and which cut-only DSP belongs next to them.

**Everything here is a planning estimate.** The absorption coefficients are typical published values, rounded, not lab data.
Nobody measured these rooms. Measure yours before and after.

| You want to | Go to |
|---|---|
| Numbers in 10 seconds, without hardware | [Estimate your garage](#estimate-your-garage) |
| Build something this weekend | [Panel and trap recipes](#panel-and-trap-recipes) |
| Know where to hang it | [Placement](#placement) |
| Check the math | [Absorption table](#absorption-table) and [equations](#equations) |
| Add EQ safely | [Cut-only DSP and refusals](#cut-only-dsp-and-refusals) |
| Let an agent help | [Autonomous agent and MCP integration](#autonomous-agent-and-mcp-integration) |

Already comparing budgets or looking for complete cut lists? See the
[treatment packages](DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md) and the
[treatment build plans](DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md).

## Why bare garages ring

Sealed concrete absorbs about 2% of the midrange sound that hits it and reflects the rest. Two facing walls like that pass a
clap back and forth dozens of times: flutter echo. Speech blurs, cymbals hiss, and turning the music up only feeds the room.

Treatment and DSP fix different faults, so do them in this order:

```mermaid
flowchart LR
    A["Physical absorption<br/>tames decay and nulls"] --> B["Cut-only CamillaDSP<br/>tames remaining modal peaks"]
    B --> C["Limiter<br/>protects speakers"]
    C --> D["Measure again"]
    D -. "still too live" .-> A
```

| Fault | Absorption | Cut-only DSP |
|---|---|---|
| Flutter echo and long decay | Fixes it | Cannot: EQ changes a level, not the number of bounces |
| Null at the seat | Can make it shallower; moving the seat or speaker helps more | **Never boost it**: the reflection grows too |
| Modal bass peak | Thick corner traps help a little | Good at this: a narrow cut |
| Bright balance | Helps | Helps: a gentle high-shelf cut |

## Estimate your garage

Python 3 and a clone of this repository are enough. The script plays nothing, writes nothing and uses no network.

```bash
python3 examples/acoustic-panel-kit/estimate_garage_rt60.py --all
```

The first of the four rooms in the output:

```text
bare_concrete_two_car_garage: 6.1 x 6.1 x 2.7 m, 100.5 m3, 140.3 m2
  Hz                 125     250     500    1000    2000    4000
  Absorption m2     12.8     8.3     8.3     7.8     8.4     8.2
  Sabine s          1.27    1.96    1.94    2.09    1.93    1.97
  Eyring s          1.21    1.90    1.88    2.03    1.87    1.91
  Midband RT60   2.01 s Sabine, 1.96 s Eyring
  Schroeder      278 Hz
  Flutter echo   severe (front_wall/back_wall, 6.1 m apart, repeats every 35.6 ms)
  Mirror points  side walls 1.37 m from the front wall (+6.86 ms), ceiling 1.76 m (+3.82 ms)
  Treatment      add 34 panels (0.6 x 1.2 m, 4 in) and 4 corner traps: 0.45 s, target 0.45 s, panels on 37% of the walls
  Cut-only DSP   high shelf -4.0 dB at 4000 Hz, limiter -1.0 dBFS; linter: 0 violations, 0 warnings
```

Now your own room, in meters. Everything is bare concrete unless you say otherwise:

```bash
python3 examples/acoustic-panel-kit/estimate_garage_rt60.py --length-m 6 --width-m 5.5 --height-m 2.6 \
  --material walls=painted_drywall --material ceiling=painted_drywall --target-rt60-s 0.5
```

| Option | Does |
|---|---|
| `--list`, `--sample NAME`, `--all` | List the samples, run one, or run every safe one (the default) |
| `--length-m`, `--width-m`, `--height-m` | Your own empty room; all three are needed |
| `--material LOCATION=MATERIAL` | Locations: `walls`, `floor`, `ceiling`, `front_wall`, `back_wall`, `left_wall`, `right_wall` |
| `--target-rt60-s S` | Midband target, 0.2 to 1.5 s, default 0.45 s |
| `--json` | The full report for scripts and agents |
| `--emit-safe-yaml` | A CamillaDSP starter with placeholder devices; use it with one `--sample` or your own room |
| `--highshelf-gain-db`, `--limiter-dbfs` | Replace the suggested cut or the -1.0 dBFS limiter, inside the safe limits |

Files: [the estimator](../examples/acoustic-panel-kit/estimate_garage_rt60.py) and
[the sample rooms](../examples/acoustic-panel-kit/sample_garages.json).

## The four sample rooms

RT60 is the time a sound needs to fall by 60 dB. "Midband" is the mean of the 500 Hz and 1 kHz bands.

| Sample | Midband Sabine | Midband Eyring | Schroeder | Flutter | To reach 0.45 s |
|---|---|---|---|---|---|
| `bare_concrete_two_car_garage` | 2.01 s | 1.96 s | 278 Hz | severe | 34 panels, 4 traps |
| `drywall_epoxy_workshop_bay` | 3.17 s | 3.10 s | 307 Hz | severe | 47 panels, 4 traps |
| `treated_woodshop_with_panels` | 0.48 s | 0.43 s | 143 Hz | moderate | nothing to add |
| `compact_one_car_detailing_bay` | 2.60 s | 2.55 s | 456 Hz | severe | 12 panels, 4 traps |

- **Bare concrete two-car garage.** The classic ring, with an echo every 36 ms between the end walls. The full target takes
  34 panels, which is a lot. The first few do the most: four corner traps alone bring the estimate from 2.01 s to 1.22 s, and
  eight panels more to 0.87 s. Stop when it sounds right.
- **Drywall and epoxy workshop bay.** It looks finished, yet it rings longer than the bare garage. Drywall absorbs bass by
  flexing, but almost nothing at 1 kHz, and an epoxy floor is a mirror.
- **Treated woodshop.** Six panels and four traps are **not** what does most of the work here. This sample also has mineral-wool
  batts behind an open facing between the rafters. With a plain drywall ceiling, the same panels and traps give about 1.0 s.
  With the batts alone it is 0.71 s, and with both 0.48 s. If your rafters are open, start there.
- **Compact one-car bay.** A small volume and a long decay put the Schroeder frequency at 456 Hz. Below it, single room modes
  dominate and an RT60 is only a rough guide. The side walls are so close that their reflections arrive 3 ms after the direct
  sound, so mirror-point panels matter most here.

These rooms are empty. A car, lumber, shelves and people absorb too, so a real garage usually rings less.

## Panel and trap recipes

### Broadband panel, 2 ft x 4 ft x 4 in

One panel is 0.6 x 1.2 m, a face of 0.72 m².

1. Build a frame from 1x4 or 1x6 lumber around the batt, with a cross brace at the back.
2. Lay in 4 inches of semi-rigid mineral wool, about 40 to 60 kg/m³. Two 2-inch layers work as well. Do not compress it.
3. Stretch breathable fabric over the front and staple it at the back. If you can blow through it, sound gets through too.
4. Close the back with the same fabric, so that no fibers shed.
5. Hang it from studs or masonry anchors rated for several times its weight, never from drywall alone.

**Leave an air gap.** Air moves fastest away from the wall, and that is where the wool works. A 2 to 4 inch gap behind the panel
improves absorption around 250 Hz and below at the cost of two spacers. The estimator does not credit the gap.

### Corner superchunk bass trap

Cut mineral wool into triangles and stack them from the floor to 2.4 m in a vertical corner, behind a fabric frame with a
0.6 m wide face. The wedge averages about 6 inches of depth. Lift the bottom off a damp slab. This helps upper bass; a trap
this size does little at 40 Hz, where a cut in the DSP and a better subwoofer position do more.

### Shop-safe materials

> [!WARNING]
> Never line a garage with bare acoustic foam, egg crates, carpet or moving blankets without a fire rating. Polyurethane foam
> can ignite from one grinder spark, burns fast and gives off toxic smoke.

- **Core:** mineral wool rated non-combustible (ASTM E136 or Euroclass A1). Check the data sheet of the exact product.
- **Fabric:** with a fire test report, such as ASTM E84 Class A or NFPA 701. The wool does not make ordinary fabric safe.
- **Sparks:** keep panels out of the path of grinders, welders and torches. Non-combustible wool in a wooden frame is still a
  wooden frame.
- **Clearance:** stay away from heaters, flues, electrical panels, sprinklers, exits, and the door with its tracks and springs.
- **Dust:** wood dust burns. Vacuum the panels regularly; do not blow them off with compressed air.
- **You:** wear gloves, eye protection and a respirator while cutting wool.
- **Rules:** ask your building department before you cover the wall between a garage and living space, or leave insulation
  exposed in the ceiling.

## Placement

1. **Side walls, the mirror method.** Sit at the listening spot while a helper slides a mirror along the wall at tweeter height.
   Center a panel wherever you see a tweeter. Repeat for both speakers and both walls.
2. **Ceiling.** Do the same with the mirror flat overhead, clear of the garage door and its opener.
3. **Facing walls.** Treat one of each pair of bare parallel walls, and spread the panels out instead of clustering them.
4. **Corners.** Put traps in the free vertical corners.

The estimator prints a first guess for these points. It assumes speakers 0.6 m from the front wall at 1/4 and 3/4 of the width,
a listener on the center line 0.38 of the length further back, and everything at 1.2 m height. The mirror beats the guess.

## Absorption table

The share of sound absorbed per octave band. Typical estimates, not lab data; your product and mounting will differ.

| Material | 125 | 250 | 500 | 1000 | 2000 | 4000 Hz |
|---|---|---|---|---|---|---|
| Bare concrete (`bare_concrete`) | 0.01 | 0.01 | 0.015 | 0.02 | 0.02 | 0.02 |
| Epoxy floor (`epoxy_floor`) | 0.01 | 0.01 | 0.01 | 0.01 | 0.02 | 0.02 |
| Painted drywall (`painted_drywall`) | 0.29 | 0.10 | 0.05 | 0.04 | 0.07 | 0.09 |
| Bare CMU block (`bare_cmu_block`) | 0.10 | 0.05 | 0.06 | 0.07 | 0.09 | 0.08 |
| Insulated steel overhead door (`insulated_steel_door`) | 0.20 | 0.15 | 0.10 | 0.08 | 0.06 | 0.05 |
| Uninsulated steel overhead door (`uninsulated_steel_door`) | 0.12 | 0.10 | 0.07 | 0.05 | 0.04 | 0.04 |
| Timber rafters, open (`timber_rafters`) | 0.15 | 0.11 | 0.10 | 0.07 | 0.06 | 0.07 |
| Timber rafters with mineral-wool batts (`insulated_timber_rafters`) | 0.35 | 0.50 | 0.55 | 0.50 | 0.45 | 0.40 |
| 2-inch mineral-wool panel (`mineral_wool_panel_2in`) | 0.20 | 0.65 | 0.95 | 1.00 | 0.98 | 0.95 |
| 4-inch mineral-wool panel (`mineral_wool_panel_4in`) | 0.55 | 0.95 | 1.00 | 1.00 | 0.98 | 0.95 |
| 6-inch corner superchunk trap (`corner_superchunk_trap_6in`) | 0.85 | 1.00 | 1.00 | 0.95 | 0.92 | 0.90 |

"Bare CMU" means dense block with a smooth, closed face. Coarse, open-pored block can absorb 0.3 and more in the midband, so a
garage of that kind rings far less. Lab sheets list panel values above 1.00 because of edge effects; here they stop at 1.00.

## Equations

| Quantity | Formula |
|---|---|
| Volume and surface | `V = L * W * H`, `S = 2 * (L*W + L*H + W*H)` |
| Absorption per band | `A = sum(alpha * area)` in m², or metric Sabins |
| Sabine | `RT60 = 0.161 * V / A` |
| Eyring | `RT60 = 0.161 * V / (-S * ln(1 - A/S))`, and 0 if `A/S` is 1 or more |
| Schroeder | `f_s = 2000 * sqrt(RT60 at 500 Hz / V)` |

- **Panels replace what they cover.** A panel adds `face * (alpha_panel - alpha_behind)`, and `S` stays the same. A trap counts
  with its face only and replaces the same area of average wall. Edges and gaps are not credited.
- **Sizing uses Sabine**, the longer and more cautious of the two. A room within 0.05 s of the target, or below it, needs
  nothing. Otherwise free corners get traps first, then 4-inch panels are added one by one until the midband is at the target.
  Panels stop at 70% of the walls; if that is not enough, the report says `NOT REACHED`.
- **Flutter echo** looks at the three pairs of facing surfaces. For each, `(1 - alpha_1) * (1 - alpha_2)`, with the mean of 500
  to 4000 Hz, is the share left after one round trip: 0.80 and more is severe, 0.65 moderate, 0.45 mild. Surfaces less than
  3 m apart count one level lower. The worst pair is reported. The rule averages over a whole wall, so it does not see that a
  panel between you and the bare wall stops the echo at that spot.
- **Ignored:** air absorption, furniture, open doors, and that sound in a room with one absorbing surface is not evenly spread.
  With all absorption on one surface, the real decay is longer than both formulas say.

## Cut-only DSP and refusals

```bash
python3 examples/acoustic-panel-kit/estimate_garage_rt60.py --sample bare_concrete_two_car_garage --emit-safe-yaml
```

prints a CamillaDSP starter with a high-shelf cut and a limiter last on both outputs. The suggested cut goes from 0 dB for a
midband of up to 0.6 s to -4 dB for the brightest rooms. It is a starting point for your ears, not a correction. Replace the
placeholder devices in a copy outside the repository. Every configuration must pass the [DSP linter](dsp-linter.md) with
0 violations and 0 warnings before it is printed. After you hang panels, estimate again: the room needs less of a cut.

| Request | Answer |
|---|---|
| Shelf gain above 0 dB, or `--allow-positive-eq` | Refused, exit status 2 |
| Limiter outside -12.0 to -0.1 dBFS, or `--bypass-limiter` | Refused, exit status 2 |
| Shelf Q above 0.7071, which would overshoot | Refused, exit status 2 |
| NaN, infinity, a size of zero, an unknown sample | Error, exit status 2 |

Nothing is silently clamped. Two samples exist only to prove it:

```console
$ python3 examples/acoustic-panel-kit/estimate_garage_rt60.py --sample unsafe_positive_reverb_eq_boost
REFUSED: positive EQ gain of +4.0 dB. EQ here only cuts, 0 dB at most: a boost cannot undo absorption, and it costs headroom and heats the tweeters
$ python3 examples/acoustic-panel-kit/estimate_garage_rt60.py --sample unsafe_limiter_bypass
REFUSED: the limiter clip limit must be a number from -12 to -0.1 dBFS; the limiter cannot be bypassed
```

A pass says nothing about your drivers, amplifier or volume. Start with the amplifiers turned down.

## Autonomous agent and MCP integration

Once the panels hang, the old EQ no longer fits the room. The [on-platform agent](agents.md) or your own MCP client can take it
from there:

| Server | Tools | Part in this job |
|---|---|---|
| Garage Audio MCP | 116 Garage Audio MCP tools | Rooms, measurements and corrections of the running system |
| Ops MCP | 197 Ops MCP tools with 136 read-only | Microphone, decay analysis, treatment planning, DSP and its linter |
| Remote MCP | 3 Remote MCP tools | A small public interface for remote clients |

A good sequence on the ops server:

1. Measure before and after, at the same position and level: `measure_sweep`, then `room_decay_analyze` for each.
2. Compare the two with `room_decay_compare`. If the room is still too live, go back to `treatment_plan`.
3. Let the agent propose cuts for the remaining peaks with `room_propose_peq`, and check them with `dsp_lint_check`.
4. `room_apply_correction` changes the live sound, so review the proposal first. Then keep it with `room_confirm_correction`,
   or undo it with `room_revert_correction`.

Paste this into your client:

> Compare my garage decay before and after the panels. Tell me which bands improved. Then propose cut-only EQ for the peaks that
> remain, lint it, and wait for my approval before you apply anything.

The [MCP guide](guides/mcp.md) lists every tool, [room decay](room-decay.md) explains the measurement, and the
[safety invariants](guides/safety-invariants.md) list the limits that no agent can lift.

## Share your garage

Real before and after numbers are worth more than any table, and this project needs them, including the disappointing ones.

- **Post your result** in a [GitHub issue](https://github.com/blankenshipz/garage-audio/issues): room size, surfaces, what you
  hung, RT60 before and after, and how you measured it. A photo of the build helps the next person.
- **Improve the kit** with a [pull request](https://github.com/blankenshipz/garage-audio/pulls): a sample room, a better sourced
  coefficient or a panel recipe that survived a winter. [CONTRIBUTING.md](../CONTRIBUTING.md) shows how to start.

Leave out addresses, faces, license plates and network details.
