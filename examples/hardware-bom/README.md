# BOM rig selector

Turns a budget into a parts list, an ALSA channel map and a CamillaDSP starting point. It needs Python 3.13 or newer and this checkout, and no audio
hardware. It plays nothing, writes no file and looks up no prices.

**Prices are approximate, and the tiers are examples, not tested builds.** The [hardware buyer's guide](../../docs/HARDWARE_BUYERS_GUIDE.md#four-budget-tiers)
explains the choices.

## Use it

Run it from the root of the checkout:

```sh
python3 examples/hardware-bom/rig_selector.py
```

```text
Garage Audio BOM tiers (approximate USD, not quotes)

#  Tier       Target   All new        Host reused    Layout     Docker layout
1  starter    $180     $245-510       $155-310       2.0        2.0
2  workshop   $450     $530-870       $400-670       2.1        2.1
3  biamp      $1,100   $1,010-1,745   $860-1,495     biamp      bi-amp
4  multizone  $2,200   $1,610-3,225   $1,430-2,925   2.1 + 2.0  none (own config)

Next: --tier starter, --budget 500 --sub, --tier biamp --emit-dsp, or --verify
```

| Command, after `rig_selector.py` | What it does |
|---|---|
| `--budget 500` | Highest tier with a target within 500 USD |
| `--sub` | Only tiers with a separate subwoofer output |
| `--biamp` | Only tiers for active 2-way speakers |
| `--channels 4` | Only tiers whose DAC has at least 4 outputs |
| `--tier biamp` or `--tier 3` | One tier, without a search |
| `--tier biamp --json` | The same as JSON |
| `--tier biamp --emit-dsp` | CamillaDSP YAML. Add `--json` for JSON, which `garage-audio lint-dsp check` reads |
| `--verify` | Builds and lints the configuration of every tier |

`--budget`, `--sub`, `--biamp` and `--channels` can be combined, but not with `--tier`. The exit status is 0 for success, 1 if no tier fits or a check fails,
and 2 for wrong arguments.

## Check every tier

```sh
python3 examples/hardware-bom/rig_selector.py --verify
```

```text
ok   starter    2 outputs  linter: 0 errors, 0 warnings  project limits: 0 problems
ok   workshop   3 outputs  linter: 0 errors, 0 warnings  project limits: 0 problems
ok   biamp      4 outputs  linter: 0 errors, 0 warnings  project limits: 0 problems
ok   multizone  5 outputs  linter: 0 errors, 0 warnings  project limits: 0 problems
All generated configurations passed.
```

`--verify` reads the printed YAML back and gives it to `garage_audio.dsp_linter`. It then checks the project's own limits, which are partly stricter:
limiter from -12 to -0.1 dBFS and last, no boost, shelf Q up to 0.7071, tweeter high-pass from 800 Hz, and delays from 0 to 20 ms.

## Before you use a configuration

- **Replace both device names**, and match channel count, sample format and sockets to your DAC.
- **Crossover, tweeter pad, port tuning and delays are placeholders.** Take them from data sheets and measurements.
- **Fit a film capacitor in series with every tweeter** before the first power-on.
- **CamillaDSP alone has no 4-hour play cap.** Only the Garage Audio stack stops playback for you.
- **The full Docker stack does not load this file.** It builds its own from a [device policy](../../docs/hardware-profiles.md), on x86_64 only.

Then follow the [pre-power-on checklist](../../docs/guides/hardware-wiring-and-safety.md#pre-power-on-checklist).

## What is in `tiers.json`

| Field | Meaning |
|---|---|
| `target_usd`, `budget_basis` | Target price, and whether it assumes a `new` computer or `reuse` of yours |
| `bom` | Parts with `approx_usd` as low and high. `optional` parts are not in the totals |
| `dac_outputs` | Outputs of the DAC class, which can be more than the tier uses |
| `docker_layout` | Matching layout of the Docker stack, or `null` if there is none |
| `alsa` | Channel counts, and for each output its label, role, capture `sources` and what it feeds. Channels count from 0 |
| `dsp` | Values for the CamillaDSP pipeline |

To add a tier that you have built, edit the file, run `--verify` and open a pull request. Leave out serial numbers, addresses and host names.
