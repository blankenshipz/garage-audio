# DIY builds: four tiers from about $250 to $2,000

Pick a budget, copy the parts list, and make it yours. Each recipe is one JSON file with the parts, prices, outputs, filters and limits
of a whole garage audio system.

| Recipe | About | For |
|---|---|---|
| [Budget 2.0 workshop](01-budget-2.0-workshop.json) | $250 | Stereo at the workbench, from used parts |
| [Two-car garage 2.1](02-two-car-garage-2.1.json) | $600 | Real bass, and a microphone to measure the room |
| [Active bi-amp woodshop](03-active-biamp-woodshop.json) | $1,200 | An active two-way pair in a dusty shop |
| [Dual-sub gym + driveway](04-dual-sub-gym-driveway.json) | $2,000 | Even bass in a home gym, and a quieter driveway zone |

The [hardware compatibility and builds guide](../../docs/HARDWARE_COMPATIBILITY_AND_BUILDS.md) explains the choices.

> **These are designs on paper.** Nobody has built or listened to them for this project, and the prices are approximate estimates.
> The files are **not configuration**: Garage Audio cannot load them. The driveway zone also needs a CamillaDSP setup of your own.

## Check the recipes

From the root of the checkout, with Python 3 and nothing installed:

```sh
python3 examples/diy-builds/verify_builds.py
```

It prints a comparison table and exits with 1 if any recipe fails. It checks:

- the fields, and that the interface has enough channels for the outputs
- amplifier load and power against the speakers
- the limiter (-12.0 to -0.1 dBFS), EQ that only cuts, and delays of 0 to 20 ms
- a high-pass of at least 800 Hz and a series capacitor on every bi-amp tweeter
- the sweep level (-12 dBFS or lower), the identify level (-20 dBFS or lower) and the play cap (240 minutes or less)
- the parts total, within 10 % of the budget
- common private values, such as IP and MAC addresses

A pass means that the numbers fit together. It does not mean that a build is safe, loud enough or quiet enough for the neighbors.

## Share your build

**Built something? Your parts list can save the next person a wrong purchase.** Small and cheap builds are just as welcome.

1. Fork the repository and copy the closest recipe to a new file, such as `05-my-build.json`. Give it a new `id`.
2. Enter your own parts, prices and values. Set `status` to `community-built` only if you really built it, and say in `notes` what
   you tested and what went wrong.
3. Remove serial numbers, addresses, host names and user names. The privacy check does not catch everything.
4. Run `python3 examples/diy-builds/verify_builds.py`, and add a row to the table above.
5. Open a [pull request](https://github.com/blankenshipz/garage-audio/pulls). The [contributing guide](../../CONTRIBUTING.md) has the rest.

Not comfortable with JSON or Git? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with your parts list instead.
