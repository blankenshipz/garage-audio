# DIY garage acoustic treatment kits

Four build plans for a garage or workshop, and a script that checks them and estimates how much they shorten the
reverberation time (RT60). The step-by-step instructions are in the
[DIY garage treatment guide](../../docs/DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md).

| Plan | What you build | What it is for | Budget (approx.) |
|---|---|---|---|
| [01 First-reflection panels](01-four-panel-first-reflection-kit.json) | Four 2x4 ft panels, 4 in thick, 2 in air gap | Wall reflections, 250 Hz and up | $480 |
| [02 Corner superchunks](02-corner-superchunk-bass-traps.json) | Two triangular traps, floor to near the ceiling | Ringing from about 100 Hz up; weak at 63 Hz | $900 |
| [03 Ceiling cloud](03-workbench-ceiling-cloud.json) | A suspended 4x8 ft cloud in four modules | Ceiling reflections and tool noise at the bench | $430 |
| [04 Door rattle damping](04-garage-door-rattle-damping.json) | Butyl pads, quiet hinges and rollers, new seals | Rattle and leakage at 40-160 Hz; **no** absorption | $240 |

## Run the estimator

From the root of the repository, with Python 3 and nothing else installed:

```sh
python3 examples/diy-acoustic-treatments/estimate_treatment_impact.py
```

It checks dimensions, costs, and fire and moisture data, scans the kit and the guide for host-specific details, and
prints added absorption, RT60 before and after, and cost per Sabin. All absorption is in metric Sabins (m2). It exits with
1 if a plan is invalid.

To try your own numbers, copy the four JSON files to another folder, edit them and pass `--plans-dir <folder>`. The room is
set by the constants at the top of the script. For any other room or mix of panels, use the
[treatment planner](../../docs/treatment-planner.md).

## Before you build

- **Coefficients and costs are approximate planning estimates**, not lab measurements or quotes.
- Sabine's formula assumes an even sound field. Do not trust it at 63 and 125 Hz in a garage; measure instead.
- **Never touch garage-door springs, cables or bottom brackets.** Fitting larger door springs is a job for a trained
  technician.
- Read the [safety rules](../../docs/DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md#safety-first) first.
