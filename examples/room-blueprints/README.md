# Room blueprints

Five complete CamillaDSP configurations for typical garages, and a script that checks them. **No audio hardware needed.** The script uses only
the standard library of Python 3.13 or newer. It writes no file and plays nothing.

## Quick start

From the root of the checkout:

```sh
python3 examples/room-blueprints/validate_blueprints.py
```

It ends with `PASS: 5 of 5 blueprints`.

| File | Room | Outputs | Worth knowing |
|---|---|---|---|
| [`01-townhouse-1car-workshop.yml`](01-townhouse-1car-workshop.yml) | Attached 1-car, shared wall | 3 | Evening shelf of -6 dB, limiter at -3 dBFS |
| [`02-detached-2car-woodshop.yml`](02-detached-2car-woodshop.yml) | Detached 2-car wood and auto shop | 3 | Ported sub tuned to 30 Hz, high-pass at 24 Hz |
| [`03-3car-bay-patio-multizone.yml`](03-3car-bay-patio-multizone.yml) | 3-car detailing bay and patio | 5 | Patio at -6 dB and 12 ms |
| [`04-biamp-active-2way-studio.yml`](04-biamp-active-2way-studio.yml) | Garage studio, active 2-way speakers | 4 | LR4 at 2200 Hz, tweeters on outputs 1 and 3 |
| [`05-weekend-350-retrofit.yml`](05-weekend-350-retrofit.yml) | Any garage, bookshelf speakers | 2 | About $350, no sub |

The room, the hardware, the reasons and agent prompts for each one are in
[case studies and room blueprints](../../docs/CASE_STUDIES_AND_ROOM_BLUEPRINTS.md).

## Options

| Option | What it does |
|---|---|
| `--blueprint NAME` | Checks one file. The name works with or without `.yml` |
| `--json` | Prints JSON: verdict, violations, warnings and invariant failures of each blueprint |

**Exit status:** 0 if everything passes, 1 if a check fails, 2 for an unknown blueprint or a file that cannot be read.

## What is checked

The [DSP linter](../../docs/dsp-linter.md) must find nothing, not even a warning. The script then checks these rules on its own:

| Rule | Value |
|---|---|
| Limiter, last on every output | -12.0 to -0.1 dBFS |
| Gains, EQ and shelves | At most 0 dB |
| Shelf Q | At most 0.7071 |
| Delay | 0 to 20 ms |
| Tweeter high-pass | At least 800 Hz |
| Subsonic high-pass of a ported sub | At least max(18 Hz, 0.7 x port tuning) |

## Use one

1. Copy the file to a place outside the repository, and replace both `hw:` placeholders, the format and the channel counts.
2. Replace the EQ values, trims and delays with your own measurements. Only cut.
3. Lint the finished copy with [`lint_dsp_config.py`](../dsp-linter/lint_dsp_config.py), and start with the amplifiers turned down.

**A pass judges the file, not your wiring or the loudness.** These configurations are for a CamillaDSP that you run yourself, not for the
Docker stack.

## Add yours

Add the YAML and an entry in `MANIFEST` in [`validate_blueprints.py`](validate_blueprints.py), then follow
[CONTRIBUTING](../../CONTRIBUTING.md). Questions and reports: [issues](https://github.com/blankenshipz/garage-audio/issues).
