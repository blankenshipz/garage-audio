# Garage build blueprints: five systems to copy and check

**Pick the closest garage layout, copy the blueprint, and let your AI agent or the command line audit power, wiring, room modes, DSP
safety and thermal headroom before you buy or wire anything.**

A blueprint is one JSON file with a room, a system and the inputs for three or four checks. Change the numbers to yours, run
the checks again, and fix what they warn about while it still costs nothing.

| Blueprint | For whom | The hard part |
|---|---|---|
| [Budget 2-car garage](#budget-2-car-garage-21-shop) | A first 2.1 system for about 900 USD | A 15 A circuit shared with a refrigerator |
| [High-SPL woodshop](#high-spl-woodshop-active-bi-amp) | Loud, efficient speakers next to machines | Unprotected tweeters, tool noise, sawdust |
| [Detached pole barn](#detached-pole-barn-multi-sub) | A large metal building without heating | Long cables, uneven bass, -5 to 40 degrees C |
| [Suburban garage](#suburban-neighbor-friendly-garage) | A bedroom next door and a neighbor 5 m away | Bass that stays inside |
| [Compact workbench](#compact-1-car-nearfield-workbench) | A small detail or electronics shop | Reflections close by, a cabinet without a fan |

Is your garage a mix of these? Start with the one whose hard part is yours.

**These are planning examples with made-up numbers, not measured systems.** The parts are classes of devices, not products, and the
prices are only plausible. Take the real values from data sheets, nameplates and your own measurements.

## Safety first

- **Every check here is read-only.** It calculates from the numbers in the file. It buys, plays, switches and applies nothing, and
  every result says `"applied": false`.
- **No advisor suggests a boost**, lifting the safety earth or bypassing a GFCI. If someone else suggests one of these, do not do it.
- **Work on mains wiring is for a licensed electrician**: a new circuit, a new outlet, a GFCI. Never fit a larger breaker.
- **A pass is not an approval.** It says that your numbers fit together. It does not say that the numbers are right, that the wiring
  is right, or that a level is safe for your ears.
- Before the first power-up, go through the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist).

## Before you start

You need a checkout, Python 3.13 or newer and a Bourne-like shell such as bash. You need no audio hardware and no network. Run this
once **in the root of the checkout**. It defines three helpers for this terminal:

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }

# payload BLUEPRINT CHECK: print the input of one check
payload() {
  python3 -c 'import json, sys
checks = json.load(open(sys.argv[1]))["checks"]
print(json.dumps(next(c["payload"] for c in checks if c["name"] == sys.argv[2]), indent=2))' \
    "examples/garage-builds/$1.json" "$2"
}

# run_checks BLUEPRINT: run every check of a blueprint in Python
run_checks() {
  PYTHONPATH=. python3 -B -c 'import importlib, json, sys
for c in json.load(open(sys.argv[1]))["checks"]:
    module = importlib.import_module("garage_audio." + c["advisor"] + "_advisor")
    call, data = getattr(module, c["function"]), c["payload"]
    report = call(**data) if c["advisor"] == "power_grounding" else call(data)
    print(c["name"] + ":", (report.get("status") or report["verdict"]).upper())
    for text in report["violations"] + report["warnings"]:
        print("  -", text)' "examples/garage-builds/$1.json"
}
```

Then run a whole blueprint:

```sh
run_checks budget-2car-21-shop
```

```text
signal_chain: PASS
parts_budget: PASS
power_circuit: WARN
  - Peaks of all loads at once reach 17.3 A, above the 15 A of the breaker.
  - Nuisance trips are likely: garage_refrigerator shares a GFCI with other loads, and one trip switches everything off.
speaker_cable: PASS
```

A warning is a decision for you, not an error. Here the system works, but a trip that nobody notices also switches off the
refrigerator.

### Run one check

The input of a command can be a file, or `-` for standard input:

```sh
payload budget-2car-21-shop signal_chain | garage-audio bom chain -
```

With `jq` instead of the helper:

```sh
jq '.checks[] | select(.name == "signal_chain").payload' examples/garage-builds/budget-2car-21-shop.json \
  | garage-audio bom chain --json -
```

To work on your own version, save the input outside of the checkout, edit it, and give the file:

```sh
payload budget-2car-21-shop power_circuit > ../my-circuit.json
garage-audio power budget ../my-circuit.json
```

The exit status is 0 for pass or warn, 1 for fail or a file that cannot be read, and 2 for a refused value.

### Audit a result

Did an agent or another person send you a result? An audit works it out again from its inputs, and finds what was changed or left
out:

```sh
payload budget-2car-21-shop power_circuit | garage-audio power budget --json - | garage-audio power audit -
```

`noise-floor audit` and `environment audit` read a result in the same way. `bom audit` and `rack-thermal audit` also want the
inputs beside it; see the [BOM advisor](../bom-advisor.md#audit) and the [rack thermal advisor](../rack-thermal-advisor.md).

### Let an agent do it

Connect the [ops MCP server](mcp.md#ops-mcp), or let an agent with a shell run the commands. A `payload` is, as it is, the
arguments of the tool in `mcp_tool`. A prompt to start with:

> Read `examples/garage-builds/budget-2car-21-shop.json`. Ask me for my room, my parts and everything on the circuit, one topic at a
> time. Put my answers into the payloads, and do not guess a rating. Run every check with its MCP tool or command, explain each
> warning in one sentence, and list what to change before I buy. Do not apply anything.

## The blueprint format

```json
{
  "schema": "garage-audio/garage-build-blueprint",
  "schema_version": 1,
  "id": "my-garage",
  "title": "Short name",
  "summary": "What it is, in one or two sentences.",
  "room": {"length_m": 6, "width_m": 5, "height_m": 2.6, "notes": "What is special about it."},
  "system": {"speakers": "Two 8 ohm bookshelf speakers"},
  "customize": ["What to replace first"],
  "checks": [
    {
      "name": "speaker_cable",
      "advisor": "cabling",
      "function": "evaluate_speaker_run",
      "cli": null,
      "mcp_tool": "cabling_speaker_run",
      "expect_not_fail": true,
      "payload": {"awg": 14, "length_m": 8, "nominal_impedance_ohm": 8}
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `id` | The file name without `.json` |
| `room` | Inner size in metres. For people, and for the `room-modes` command; the checks do not read it |
| `system` | Short descriptions for people. The checks do not read them |
| `customize` | What to replace with your own numbers |
| `checks` | 3 or 4 checks. `name` is unique within the file |
| `advisor`, `function` | The Python function, here `garage_audio.cabling_advisor.evaluate_speaker_run` |
| `cli` | Group and action of the command, or `null` if there is none |
| `mcp_tool` | Name of the ops MCP tool, or `null` if there is none |
| `payload` | The input: the same JSON for Python, the command and the tool |
| `expect_not_fail` | `true` if the test must reject a result that fails |

- **Python takes the payload as one dict**, except for `power_grounding`, whose functions take its fields as keyword arguments:
  `evaluate_circuit_budget(**payload)`.
- **Cabling has no command.** Use the MCP tools `cabling_speaker_run` and `cabling_interconnect_run`, or `run_checks`.
- **Rack thermal has no ops MCP tool.** Use the command.
- An unknown field is refused, so a typing error does not pass unnoticed.

## Budget 2-car garage, 2.1 shop

[budget-2car-21-shop.json](../../examples/garage-builds/budget-2car-21-shop.json): 6.1 x 6.1 x 2.7 m, two bookshelf speakers, one sealed
12 inch sub, Class D amplifier and USB DAC. "Active" means that the DSP does the crossover between speakers and sub.

| Check | Command | Ops MCP tool | Expect |
|---|---|---|---|
| `signal_chain` | `garage-audio bom chain` | `bom_check_compatibility` | Pass |
| `parts_budget` | `garage-audio bom budget` | `bom_budget_plan` | Pass: 879 of 900 USD |
| `power_circuit` | `garage-audio power budget` | `power_circuit_budget` | Warn: the refrigerator shares the GFCI |
| `speaker_cable` | None | `cabling_speaker_run` | Pass: 14 AWG for 8 m overhead |

```sh
payload budget-2car-21-shop signal_chain | garage-audio bom chain -
payload budget-2car-21-shop parts_budget | garage-audio bom budget -
payload budget-2car-21-shop power_circuit | garage-audio power budget -
```

**The square room.** Length and width are the same, so their modes fall on the same frequencies, 28, 56 and 84 Hz, and add up. Try
the positions that the command suggests before any EQ (`room_modes_analyze` for an agent):

```sh
garage-audio room-modes analyze --length 6.1 --width 6.1 --height 2.7
```

**The levels.** A DAC with 2 V overdrives an amplifier that needs 1.4 V. The command says by how much, and which pad or trim solves
it (`gain_staging_analyze`):

```sh
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.4 --speaker-sensitivity 87 --distance-m 3
```

**The noise.** With a box fan on, see what it masks (`noise_floor_assess`). The answer is never to play louder:

```sh
echo '{"preset": "box_fan", "target_listening_dba": 75}' | garage-audio noise-floor floor -
```

**Customize:** everything on the breaker, also what is plugged in on the other side of the wall; the ratings of your parts; the
prices, with 0 for what you own. If the refrigerator can go on another circuit, delete it from `loads` and compare.

## High-SPL woodshop, active bi-amp

[high-spl-woodshop-biamp.json](../../examples/garage-builds/high-spl-woodshop-biamp.json): 7.5 x 6.5 x 3.2 m, two 2-way PA tops with an
amplifier channel per driver, two ported 15 inch subs.

| Check | Command | Ops MCP tool | Expect |
|---|---|---|---|
| `signal_chain` | `garage-audio bom chain` | `bom_check_compatibility` | Pass, with a 25 uF capacitor per tweeter |
| `power_circuit` | `garage-audio power budget` | `power_circuit_budget` | Warn: the dust collector is on the circuit |
| `noise_exposure` | `garage-audio noise-floor exposure` | `noise_exposure_plan` | Pass, but only with hearing protection worn |
| `climate` | `garage-audio environment evaluate` | `environment_endurance_assess` | Warn: sawdust and unsealed electronics |

```sh
payload high-spl-woodshop-biamp signal_chain | garage-audio bom chain -
payload high-spl-woodshop-biamp power_circuit | garage-audio power budget -
payload high-spl-woodshop-biamp noise_exposure | garage-audio noise-floor exposure -
payload high-spl-woodshop-biamp climate | garage-audio environment evaluate -
```

> **Two protections, and you need both.** `bom chain` checks only the **capacitor** in series with the tweeter, for the corner
> `f_protect_hz`. It does not know your DSP. The **high-pass in the DSP** is mandatory, at 800 Hz or higher, and at the lowest
> crossover frequency that the maker of the tweeter allows if that is higher. This example uses 1600 Hz.

Plan the high-pass and the limiter of each driver (`limiter_design`):

```sh
garage-audio limiter design --driver-preset compression_tweeter_1in --rms-power 40 --amp-power 60 --amp-gain-db 26 \
  --tweeter-hpf-hz 1600
garage-audio limiter design --driver-preset ported_sub_15 --rms-power 500 --port-tuning-hz 32 --amp-power 500 --amp-gain-db 32
```

A value below 800 for `--tweeter-hpf-hz` is refused. The ported subs always get a subsonic high-pass: below the port tuning, the air
no longer holds the cone. When you have a CamillaDSP configuration, check the file itself with `garage-audio lint-dsp check`
(`dsp_lint_check`) and name every tweeter output; [here is a complete example](hardware-wiring-and-safety.md#2-lint-the-configuration).

**This system needs six outputs.** The Docker stack of this project plays at most four, so this build needs a CamillaDSP
configuration of your own, and there the high-pass and the limiter are your job.

**The dust collector.** The preset is a cautious 86.7 dBA. Even at a measured 82 dBA the noise check fails, on purpose: from 80 dBA on
it says to pause the music and wear hearing protection. This command therefore exits with 1:

```sh
echo '{"ambient_dba": 82, "target_listening_dba": 78}' | garage-audio noise-floor floor -
```

`noise_exposure` adds up the day: the stated hearing protection keeps the dose low, and there is no music while machines run. Without
the protection the dose would be several times as high. The limit is the one that NIOSH recommends, 85 dBA for 8 hours.

**The two subs.** Line them up in a calculated room first, and with measurements later (`multisub_optimize`):

```sh
garage-audio multisub optimize --preset garage_dual_corners --room 7.5x6.5x3.2 --ported-tuning-hz 32
```

**Customize:** the power and minimum crossover of your tweeter, and the capacitor for its impedance; the nameplate of the dust
collector, or delete it from `loads` if it has its own circuit, which is better; the minutes and levels of your day. Table saws are
louder than the segments here: behind normal earmuffs, the `table_saw` preset still fails.

## Detached pole barn, multi-sub

[detached-pole-barn-multisub.json](../../examples/garage-builds/detached-pole-barn-multisub.json): 12 x 9 x 4.2 m, metal walls, two horn
tops, two sealed 15 inch subs with an output each, no heating.

| Check | Command | Ops MCP tool | Expect |
|---|---|---|---|
| `seasons` | `garage-audio environment seasons` | `environment_drift_analyze` | Warn: cold surrounds, hot amplifiers, dust |
| `signal_chain` | `garage-audio bom chain` | `bom_check_compatibility` | Pass |
| `power_circuit` | `garage-audio power budget` | `power_circuit_budget` | Warn: all peaks at once exceed 20 A |
| `speaker_cable` | None | `cabling_speaker_run` | Pass: 12 AWG for 18 m overhead |

```sh
payload detached-pole-barn-multisub seasons | garage-audio environment seasons -
payload detached-pole-barn-multisub signal_chain | garage-audio bom chain -
payload detached-pole-barn-multisub power_circuit | garage-audio power budget -
```

**The seasons.** From -5 to 40 degrees C the speed of sound rises by about 8.5 %, and the room modes move with it. A narrow cut from
January misses its frequency in July, so keep one measured, cut-only profile per season. In the cold, the advisor asks for 7.5 dB less
level and 40 minutes of warm-up, and in the heat for 3 dB less. If frost or dew can form on the equipment, it stays off.

**Even bass.** Two subs, then four, to see whether more are worth it. Both are calculated for an empty box and are only a start
(`multisub_optimize`, `room_modes_analyze`):

```sh
garage-audio room-modes analyze --length 12 --width 9 --height 4.2 --subs 2
garage-audio multisub optimize --preset garage_dual_corners --room 12x9x4.2
garage-audio multisub optimize --preset theater_quad_midpoints --room 12x9x4.2
```

The plan for two subs warns about a delay above 20 ms, more than a stored configuration accepts. Move a sub in that case.

**Coverage.** Describe where the speakers hang and where you work (`coverage_evaluate`). Hard surfaces make speech unclear here; turning
the speakers helps a little, absorption and shorter distances help more:

```sh
garage-audio coverage evaluate - <<'JSON'
{"room": {"length_m": 12, "width_m": 9, "height_m": 4.2, "surface_class": "concrete"},
 "speakers": [
   {"name": "left", "type": "horn", "x_m": 0.5, "y_m": 2.5, "z_m": 3.2, "azimuth_deg": 0, "elevation_deg": -20,
    "horizontal_deg": 90, "vertical_deg": 60, "di_db": 9},
   {"name": "right", "type": "horn", "x_m": 0.5, "y_m": 6.5, "z_m": 3.2, "azimuth_deg": 0, "elevation_deg": -20,
    "horizontal_deg": 90, "vertical_deg": 60, "di_db": 9}],
 "zones": [
   {"name": "workbench", "x_m": 5, "y_m": 4.5, "ear_height_m": 1.6, "primary": true},
   {"name": "vehicle bay", "x_m": 9, "y_m": 4.5, "ear_height_m": 1.6}]}
JSON
```

**Customize:** the coldest and hottest day measured inside; the operating temperatures of your amplifier; the cable route along the
trusses. With 16 AWG instead of 12, the same run gets a warning. Four subs need two more outputs than the Docker stack has. Let an
electrician check the grounding of the subpanel.

## Suburban neighbor-friendly garage

[suburban-neighbor-friendly.json](../../examples/garage-builds/suburban-neighbor-friendly.json): 6 x 5.8 x 2.6 m, one wall shared with a
bedroom, the property line 5 m away, a 2.1 system at 68 dBA.

| Check | Command | Ops MCP tool | Expect |
|---|---|---|---|
| `noise_floor` | `garage-audio noise-floor floor` | `noise_floor_assess` | Pass: 68 dBA is well above a quiet garage |
| `power_circuit` | `garage-audio power budget` | `power_circuit_budget` | Pass |
| `climate` | `garage-audio environment evaluate` | `environment_endurance_assess` | Pass |
| `line_cable` | None | `cabling_interconnect_run` | Pass: balanced, although a 120 V cable runs beside it |

```sh
payload suburban-neighbor-friendly noise_floor | garage-audio noise-floor floor -
payload suburban-neighbor-friendly power_circuit | garage-audio power budget -
payload suburban-neighbor-friendly climate | garage-audio environment evaluate -
```

**No advisor here calculates what gets through the wall or to the property line.** Bass passes through walls best. Play at your usual
level, and measure in the bedroom and at the line. Then use, in this order:

1. **Distance.** Sit close, keep the sub off the shared wall, and put it on an isolation pad.
2. **Less bass where nobody hears it.** A subsonic high-pass at 30 Hz on the sub (`limiter_design`):

   ```sh
   garage-audio limiter design --driver-preset sealed_sub_12 --amp-power 200 --amp-gain-db 26 --subsonic-hpf-hz 30
   ```

3. **Cuts only.** Lower the peaks of the room modes; do not fill the dips. Find the likely peaks first, then measure. From a
   measurement, `garage-audio target synthesize` or `target_peq_synthesize` works out the cuts.

   ```sh
   garage-audio room-modes analyze --length 6 --width 5.8 --height 2.6
   ```

4. **A quieter evening.** The preset plans a balance for 55 dB with cuts only:

   ```sh
   garage-audio loudness plan --preset late_night
   ```

**On a running system**, the built-in scene `late_night` cuts the bass, lowers the sub and limits the volume to 40 %. An agent can look
at it with `scene_preview`. `scene_apply` **changes the live system**, unlike everything else on this page; it is described under
[listening scenes](../listening-scenes.md), and quiet hours under [playback schedules](../playback-schedules.md).

**Customize:** the listening level and the ceiling, until both measurements are quiet enough; the background noise as you measured it.
Local noise rules and quiet hours come before every number here.

## Compact 1-car nearfield workbench

[compact-1car-nearfield-workbench.json](../../examples/garage-builds/compact-1car-nearfield-workbench.json): 5.5 x 3.2 x 2.5 m, small monitors
about 1 m from the ear, a 10 inch sub under the bench, a fanless stack in a wooden cabinet.

| Check | Command | Ops MCP tool | Expect |
|---|---|---|---|
| `signal_chain` | `garage-audio bom chain` | `bom_check_compatibility` | Pass |
| `cabinet_heat` | `garage-audio rack-thermal ventilation` | None | Pass: about 38 degrees C inside at 32 outside |
| `line_cable` | None | `cabling_interconnect_run` | Pass: 1.5 m unbalanced, away from mains cables |
| `noise_floor` | `garage-audio noise-floor floor` | `noise_floor_assess` | Pass, with a mini-split running |

```sh
payload compact-1car-nearfield-workbench signal_chain | garage-audio bom chain -
payload compact-1car-nearfield-workbench cabinet_heat | garage-audio rack-thermal ventilation -
payload compact-1car-nearfield-workbench noise_floor | garage-audio noise-floor floor -
```

**The walls are close.** Each surface near a speaker cancels one frequency and its neighbors (SBIR). Enter the distances from the woofer
(`room_sbir_analyze`). For the bench top, give the height of the woofer above it as `--floor`:

```sh
garage-audio room-modes sbir --front-wall 0.25 --side-wall 0.9 --floor 1.1
garage-audio room-modes sbir --front-wall 0.25 --floor 0.2
```

Never fill such a null with a boost. Move the monitors so that the distances differ, tilt them, or raise them off the bench. For the
reflections of the walls, floor and ceiling and the comb filtering they cause, an agent can use `imaging_mirror_points`; it does not
know the bench top.

**Customize:** the hottest day in the shop, the size of the cabinet and the free area of its vents. The model counts half of the area as
intake, low, and half as exhaust, high. A finer dust filter needs larger vents. Never cover the vents of a device.

## After the checks

1. Fix every failure, and decide about every warning.
2. Buy, then enter the values of the parts you really got, and run the checks again.
3. Wire with everything off: [hardware wiring and safety](hardware-wiring-and-safety.md).
4. Measure, correct with cuts and measure again: [measure, improve, verify](measure-improve-verify.md).

## Contribute your own garage build blueprint

Your garage is probably not one of these five. A blueprint of it helps the next person, and needs no code beyond a few lines in a test.

1. **Copy the closest file** to `examples/garage-builds/<name>.json`. The name is short, lower-case and hyphenated, and says what is special:
   `basement-studio-2x15.json`. `id` is the same without `.json`.
2. **Fill in every field** of [the format](#the-blueprint-format): `schema`, `schema_version`, `id`, `title`, `summary`, `room` with
   positive sizes in metres, `system`, `customize`, and 3 or 4 `checks`, each with `name`, `advisor`, `function`, `cli`, `mcp_tool`,
   `expect_not_fail` and `payload`.
3. **Keep it neutral.** Write "Class D stereo amplifier, 2 x 100 W", not a serial number or the name of your device. No IP or MAC
   address, user name, host name, home path, street address, password or token. The test finds some of these, not all: read the file again.
4. **Be honest.** Use values from data sheets and nameplates. Keep a warning that your garage deserves; do not adjust the numbers until
   it goes away. A check should not fail: change the plan instead.
5. **Add the build to this page**: a row in the table at the top, and a section with a link to the file, the commands, the MCP tools and what
   to customize.
6. **Add the name** to `EXPECTED` in the class `TestGarageBuildBlueprints` in `tests/docs_links.py`.
7. **Run the checks** from the root of the checkout:

   ```sh
   git add -N examples docs
   PYTHONPATH=. python3 -m unittest tests/docs_links.py
   python3 scripts/check-no-host-values.py
   ```

   The test runs every payload through the real advisor, audits the result, and looks up every command and MCP tool.
8. **Open a pull request.** Say which numbers are measured, which come from a data sheet and which are estimates, and what you have built
   already. The [pull request checklist](../../CONTRIBUTING.md#pull-request-checklist) has the rest.

Is a check missing for your garage? [Contribute an advisor](contributing-advisors.md).

## Related

- [Hardware blueprints](hardware-setups.md): four systems with parts lists and signal flow
- [Use-case cookbook](use-cases.md): recipes by goal
- The advisors: [BOM](../bom-advisor.md), [power and grounding](../power-grounding-advisor.md), [cabling](../cabling-advisor.md),
  [environment](../environment-advisor.md), [noise floor](../noise-floor-advisor.md), [rack thermal](../rack-thermal-advisor.md),
  [limiter](../limiter-advisor.md), [multi-sub](../multisub-optimizer.md), [coverage](../coverage-advisor.md) and
  [room acoustics](../room-acoustics.md)
