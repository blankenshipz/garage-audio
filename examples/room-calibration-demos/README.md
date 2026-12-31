# Room calibration demos

Three synthetic rooms, planned and safety-checked by the real Garage Audio modules. No DAC, no microphone, no packages.

## 60-second quickstart

With Python 3.13 or newer on Linux, from the root of the checkout:

```sh
python3 examples/room-calibration-demos/run_calibration_demo.py
```

It ends with this line and exit status 0. If a check fails or a file is damaged, it exits with 1:

```text
PASS: 3 demos and every speaker-safety check.
```

It plays nothing, writes no file and applies nothing.

| File | Problem | What the demo shows |
|---|---|---|
| [`01-bare-two-car-garage-boom.json`](01-bare-two-car-garage-boom.json) | +11 dB room mode at 48 Hz, slap echo from a concrete wall, boundary dip at 220 Hz | EQ cuts the boom. It cannot remove the echo or fill the dip |
| [`02-woodshop-asymmetric-wall.json`](02-woodshop-asymmetric-wall.json) | Left speaker in a corner, right speaker beside an open bay | Separate cuts bring the two closer together, without a boost |
| [`03-home-gym-dual-sub-alignment.json`](03-home-gym-dual-sub-alignment.json) | Two subs, one with reversed polarity and 4 ms of latency | Delay and polarity make the bass more alike at both seats |

The runner then gives every speaker-safety limit values on and past the limit, and checks that the real code refuses the
unsafe ones.

## What is real and what is not

- **Synthetic:** all three rooms. They are drawn from formulas, and none is a measurement of a real room.
- **Real:** the diagnosis, EQ plans, subwoofer alignment, compiled configurations and safety verdicts come from
  `garage_audio`.
- **Predicted:** every "after" value. Only a new measurement shows what a change did.
- **Worked out in the runner:** the impulse response of the slap echo, and the average left/right gap.

## What to try next

- **Break it.** Change a level in a copy of the checkout, or move `front_wall_m`, and run it again. The first demo compares
  the diagnosis with `expected` and fails if they no longer agree.
- **Plan your own room.** Follow the [full walkthrough](../../docs/TRY_WITHOUT_HARDWARE.md), which also uses the command
  line on the first file.
- **Lint a CamillaDSP configuration** with the [linting guide](../../docs/guides/camilladsp-safety-linting-guide.md).
- **Tell us what happened.** [Open an issue](https://github.com/blankenshipz/garage-audio/issues), or [send a pull request](https://github.com/blankenshipz/garage-audio/pulls) with another room.
