# Garage starter kits

Four CamillaDSP 4.1 configurations to copy, adapt and check. Each kit has a `camilladsp.yml` and a README with the output map, setup
steps and safety notes.

| Kit | For | Outputs | Crossover |
|---|---|---|---|
| [01-two-car-garage-2.1](01-two-car-garage-2.1/) | Stereo mains and one sealed sub in a concrete garage | 3 | 80 Hz |
| [02-woodshop-nearfield-sub](02-woodshop-nearfield-sub/) | Nearfield monitors and one ported sub at a workbench | 3 | 80 Hz |
| [03-home-gym-dual-sub](03-home-gym-dual-sub/) | Stereo mains and two sealed subs on opposite walls | 4 | 80 Hz |
| [04-active-biamp-2way](04-active-biamp-2way/) | Active 2-way speakers, one amplifier channel for each driver | 4 | 2200 Hz |

All kits only cut, have no negative delay, and end every output with a -1.0 dBFS limiter. Mono subs take L and R at -6.02 dB each.

**They are starting points, not tuned systems.** Device names, PEQ cuts, delays and trims are placeholders. Edit a copy outside the
repository, lint it after every edit, and start with the amplifiers turned down.

Need another layout? See the [starter DSP profiles](../dsp-profiles/) and
[their guide](../../docs/guides/starter-dsp-profiles.md).

Share your results in an [issue](https://github.com/blankenshipz/garage-audio/issues), or send an improvement or a new kit as a
[pull request](https://github.com/blankenshipz/garage-audio/pulls).
