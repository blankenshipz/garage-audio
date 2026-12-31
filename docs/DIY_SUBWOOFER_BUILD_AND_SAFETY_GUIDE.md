# DIY subwoofer build and safety guide

Build a garage subwoofer from a sheet of plywood or MDF, and give it a DSP configuration that protects it. This guide has
four example builds with cut lists, and a script that checks the walls, the braces, the weight and the starter DSP.

**The builds are worked examples, not tested products.** Nobody has built and measured these exact boxes for this guide.
Before you cut, model your own driver: its Thiele/Small parameters decide the volume, the port and the power limit.

## The 10-second check, no hardware needed

Python and a clone of this repository are enough. The script installs nothing, writes nothing and plays nothing.

```sh
python3 examples/diy-sub-cutlist-kit/plan_sub_cutlist.py --all
```

One of the four plans it prints:

```text
two_bay_15in_ported_28hz_birch: Two-bay 15 in ported, 28 Hz
  Outer W x H x D    520 x 620 x 540 mm, 18 mm baltic_birch, ported
  1 x front_baffle   520 x 620 mm  (20.47 x 24.41 in)
  1 x back           520 x 620 mm  (20.47 x 24.41 in)
  2 x top_bottom     520 x 504 mm  (20.47 x 19.84 in)
  2 x left_right     584 x 504 mm  (22.99 x 19.84 in)
  2 x window_brace   484 x 504 mm  (19.06 x 19.84 in)
  Brace window       242 x 252 mm, centred
  Sheets             1 of 1220 x 2440 mm (2.58 m2 with 15 % waste)
  Volume             142.5 L gross, 120.6 L net
  Panel resonance    2730 Hz over 207 mm; top and bottom 431 Hz
  Weight             38.0 kg (83.8 lb) with the driver
  Starter DSP        subsonic 21.0 Hz (port 28 Hz), trim -3.0 dB, limiter -1 dBFS last; linter PASS
  Flags              TWO_PERSON_LIFT_RECOMMENDED
```

| Option | What it does |
|---|---|
| `--list` | Names of all builds |
| `--sample NAME` | One build |
| `--json` | The same data as JSON |
| `--sample NAME --emit-safe-yaml` | The CamillaDSP starter for that build |

To plan your own box, copy an entry in
[`sample_builds.json`](../examples/diy-sub-cutlist-kit/sample_builds.json), change the numbers, and run `--sample` with
its name.

## From plywood to calibrated bass

```mermaid
flowchart TD
  A["1. Cut-list and bracing check"] --> B{"Refused or flagged?"}
  B -->|"Yes: change the design"| A
  B -->|"No"| C["2. Table-saw cut and glue-up<br/>Baltic birch or MDF, with dust collection and PPE"]
  C --> D["3. Driver and Speakon wiring"]
  D --> E["4. CamillaDSP check<br/>cut-only, subsonic high-pass, limiter last"]
  E -->|"Linter: PASS"| F["5. UMIK-1 sweep, starting quietly"]
  F -->|"Cut peaks, never fill dips"| E
```

1. **Check the design.** Run the script and fix every refusal. Read every flag.
2. **Cut and glue.** Measure your sheet first: "18 mm" is often a little thinner, and every inner panel depends on it. Cut
   panels of the same size with one fence setting, and dry-fit before gluing. Seal every joint; an air leak whistles.
   Use a push stick and the blade guard, and read [the dust section](#mdf-dust-wear-the-gear) first.
3. **Wire the driver.** With the amplifier off and unplugged, check the polarity and the impedance the amplifier will see.
   A Speakon connector locks and hides its contacts, which suits a workshop. See
   [Hardware wiring and pre-power-on safety](guides/hardware-wiring-and-safety.md).
4. **Check the DSP before the first note.** Emit the starter, replace the placeholders and lint your copy:

   ```sh
   python3 examples/diy-sub-cutlist-kit/plan_sub_cutlist.py \
     --sample two_bay_15in_ported_28hz_birch --emit-safe-yaml > ../my-sub.yml
   python3 examples/dsp-linter/lint_dsp_config.py --config ../my-sub.yml \
     --speaker-mode 2.1 --ported-sub-channel sub --port-tuning-hz 28
   ```

5. **Measure.** Sweep with a UMIK-1 or a similar calibrated microphone, at low level first. Follow the
   [measurement walkthrough](guides/measurement-walkthrough.md). For a ported box, measure the real tuning too: if it is
   higher than planned, raise the subsonic high-pass with it.

## The four builds

Every number comes from the script.

| | Under-workbench 12 in | Two-bay 15 in | Compact 10 in | Flagship 18 in |
|---|---|---|---|---|
| **`--sample`** | `under_workbench_12in_sealed_birch` | `two_bay_15in_ported_28hz_birch` | `compact_10in_sealed_mdf_corner` | `flagship_18in_ported_22hz_shop_sub` |
| **Type** | Sealed | Ported, 28 Hz | Sealed | Ported, 22 Hz |
| **Material** | 18 mm Baltic birch | 18 mm Baltic birch | 19 mm MDF | 18 mm Baltic birch, double baffle |
| **Outer W x H x D** | 450 x 450 x 420 mm | 520 x 620 x 540 mm | 360 x 360 x 360 mm | 600 x 720 x 620 mm |
| **Front and back** | 2 of 450 x 450 | 2 of 520 x 620 | 2 of 360 x 360 | 3 of 600 x 720 |
| **Top and bottom** | 2 of 450 x 384 | 2 of 520 x 504 | 2 of 360 x 322 | 2 of 600 x 566 |
| **Sides** | 2 of 414 x 384 | 2 of 584 x 504 | 2 of 322 x 322 | 2 of 684 x 566 |
| **Window braces** | 1 of 414 x 384 | 2 of 484 x 504 | None | 3 of 564 x 566 |
| **Sheets, 1220 x 2440 mm** | 1 | 1 | 1 | 2 |
| **Net volume** | 57.9 L | 120.6 L | 31.2 L | 158.9 L |
| **Panel resonance, braced span** | 2304 Hz | 2730 Hz | 587 Hz | 3599 Hz |
| **Panel resonance, top and bottom** | 576 Hz | 431 Hz | 587 Hz | 324 Hz |
| **Weight with driver** | 24.0 kg (53.0 lb) | 38.0 kg (83.8 lb) | 15.4 kg (34.1 lb) | 57.5 kg (126.6 lb) |
| **Lift** | One person | **Two people** | One person | **Two people** |
| **Subsonic high-pass** | Not mandatory | 21.0 Hz | Not mandatory | 18.0 Hz |

The driver mass and the volumes of driver and port are assumptions in `sample_builds.json`. Replace them with the data sheet
of your driver and your port calculation.

### How the numbers are made

- **Cut list:** butt joints. Front and back are W x H, top and bottom W x (D - 2t), sides (H - 2t) x (D - 2t). The second
  layer of a double baffle sits inside the outer depth, so D - 2t becomes D - 3t.
- **Braces:** horizontal window shelves of inner W x inner D, evenly spaced over the height. The window is half as wide and
  half as deep as the shelf.
- **Sheets:** total area plus 15 % for kerf and waste, divided by the area of a sheet and rounded up. This is an area
  estimate; draw the layout before you buy.
- **Weight:** 680 kg/m³ for Baltic birch and 750 kg/m³ for MDF, plus the driver. Port, glue, finish and feet come on top.
  Above 30 kg the script prints `TWO_PERSON_LIFT_RECOMMENDED`.
- **Panel resonance:** a clamped square plate over the largest panel dimension divided by the number of braces plus one. The
  shelves do not support the top and bottom, so those are checked separately. Below 250 Hz in either place, the script
  prints `ADD_INTERNAL_BRACING`.

The resonance is an upper estimate for comparing designs. Real joints are not perfectly clamped, the bays are
not square, and plywood is stiffer along one axis. Knock on the finished box: a dull, short thud is what you want.

The script does not design the port or model the driver. For that, use
[Subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md) and the
[port velocity advisor](port-velocity-advisor.md).

## Baltic birch or MDF in a garage without climate control

| | Baltic birch plywood | MDF |
|---|---|---|
| **Damp air and floors** | Tolerates them better, but still needs sealed edges | Swells at raw edges and does not shrink back |
| **Weight** | Lighter | About 10 % heavier at the same thickness |
| **Stiffness** | More than twice that of MDF in this model | Lower, so it needs braces sooner |
| **Screws** | Hold well, also near edges with a pilot hole | Strip and split easily near edges |
| **Dust** | Needs protection | Very fine, needs strict protection |
| **Good for** | Large boxes, boxes that move, damp slabs | Small boxes in a dry corner, painted finishes |

### Keep the box off the slab

A concrete floor can pass on ground moisture and collect condensation when warm, humid air meets a cold slab. MDF that
stands on it soaks up water through its bottom edges and swells, which opens the joints.

**Elevated rubber isolation feet** break that contact and let air pass below the box. They also stop it from walking and
rattling. Use feet at least 25 mm high, more where water runs in under the door. Feet do not protect against humid air, so
also seal **every** face and edge, inside the driver cutout too. If your slab gets wet, use birch and a raised platform.

### MDF dust: wear the gear

Cutting MDF makes very fine dust that contains wood and resin, which can release formaldehyde. Wood dust is a known
carcinogen. For every cut, with birch too:

- **Respirator:** a fitted P100 or N95 (FFP3 or FFP2) mask, not a loose paper dust mask.
- **Eye protection:** safety glasses or goggles, and hearing protection at the saw and router.
- **Dust collection:** at the tool, with a fine filter, and the garage door open if you can.
- **Clean-up:** vacuum with a HEPA filter; do not sweep or blow the dust around. Keep the mask on until you are done.

Keep dust away from amplifiers and fans, and mount the driver only after the cleaning.

## What the script refuses

These three builds are in the kit to show the limits. Each command prints its reason on stderr and ends with **exit code
2**; no plan and no YAML is printed.

```console
$ python3 examples/diy-sub-cutlist-kit/plan_sub_cutlist.py --sample unsafe_thin_12mm_unbraced_cabinet
REFUSED: wall thickness 12 mm is below 15 mm: severe panel resonance and buzz risk

$ python3 examples/diy-sub-cutlist-kit/plan_sub_cutlist.py --sample unsafe_ported_subsonic_below_floor
REFUSED: subsonic high-pass 14.0 Hz is below 21.0 Hz, max(18.0, 0.75 x 28): cone unloading hazard

$ python3 examples/diy-sub-cutlist-kit/plan_sub_cutlist.py --sample unsafe_positive_sub_eq_boost
REFUSED: trim +4.0 dB is a boost: this kit only cuts, 0.0 dB or below
```

| Limit | Why |
|---|---|
| Walls of at least 15 mm | Thin panels sing along and buzz |
| Net volume above 0 L | Driver, braces and port have to fit |
| Ported: subsonic high-pass of at least max(18 Hz, 0.75 x port tuning) | Below the tuning, the port no longer holds the cone back |
| Every gain at 0 dB or below | A boost costs headroom and cone travel |
| Limiter from -12.0 to -0.1 dBFS, last on every output | Nothing after it can raise the level again |

`--allow-thin-wall`, `--allow-subsonic-bypass`, `--allow-positive-eq` and `--bypass-limiter` are always refused with exit
code 2 too. There is no override.

The factor of 0.75 is stricter than the 0.7 of the [starter presets](PRESET_LIBRARY_AND_RECIPES.md), so the 20 Hz filter of
the 28 Hz preset there would be refused here.

**A pass is not a permission to play loud.** A digital limiter does not know your amplifier gain or your driver. Set the
gains with the [gain staging guide](guides/gain-staging-and-limiter-guide.md), and compare with the thermal and excursion
limits of the driver.

## Autonomous agent and MCP integration

Once the box is wired, Garage Audio's on-platform agent and its MCP servers can help with the rest:

| Server | Tools | Use it for |
|---|---|---|
| Garage Audio | 116 Garage Audio MCP tools | Planning, DSP checks, measurement and playback |
| Ops | 197 Ops MCP tools, 136 of them read-only | Looking at the running system, and guarded changes |
| Remote | 3 Remote MCP tools | A small surface for remote clients |

What that means for your sub:

- **Subsonic protection:** the agent can lint a configuration with the port tuning you give it, and names a missing or
  too low high-pass. It cannot see the port, so tell it the measured tuning.
- **Phase and delay:** it can turn your sweeps into a proposal for the delay and polarity between sub and mains. See the
  [phase and crossover guide](guides/phase-and-crossover-alignment-guide.md).
- **4-hour play cap:** the device worker of the Docker stack ends playback after at most 240 minutes (<= 240 min). If you
  run CamillaDSP yourself with the emitted YAML, **this cap is not active**; you need your own timer.

A prompt to start with:

> I built a ported 15 inch sub tuned to 28 Hz. Lint my CamillaDSP configuration for output "sub", then plan a sweep to
> align it with my mains. Use cuts only, and do not apply anything before I agree.

Connect a client with the [MCP client setup](guides/mcp-client-setup.md), look up tools in the
[MCP reference](guides/mcp.md), and read the [safety invariants](guides/safety-invariants.md) that hold for agents too.

## Built one? Show it

This kit gets better with real boxes. Woodworkers and DIY audio builders of every level are welcome, and so are builds that
went wrong.

- **Share your build:** [open an issue](https://github.com/blankenshipz/garage-audio/issues) with the cut list, the driver,
  photos, and measurements before and after calibration.
- **Add it to the kit:** [open a pull request](https://github.com/blankenshipz/garage-audio/pulls) with a new entry in
  `sample_builds.json`. [CONTRIBUTING.md](../CONTRIBUTING.md) explains how.
- **Correct us:** a measured panel resonance, port tuning or finished weight that differs from the script is very useful.

Remove addresses, serial numbers and anything private from photos and files first. If the kit saved you a sheet of plywood,
star the repository so that the next builder finds it.
