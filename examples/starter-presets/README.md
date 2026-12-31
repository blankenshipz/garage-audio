# Starter presets

Six CamillaDSP 4.1 configurations to copy and adapt, and a script that checks them and your edits.

| Preset | For | Outputs | Crossover | Limiter |
|---|---|---|---|---|
| [01-workshop-nearfield-stereo](01-workshop-nearfield-stereo.yml) | Two monitors on a workbench, bare concrete | 2 | - | -1.0 dBFS |
| [02-two-car-garage-2.1-sealed-sub](02-two-car-garage-2.1-sealed-sub.yml) | Mains and one sealed sub | 3 | 80 Hz | -1.0 dBFS |
| [03-two-car-garage-2.1-ported-sub-28hz](03-two-car-garage-2.1-ported-sub-28hz.yml) | Mains and one ported sub, tuned to 28 Hz | 3 | 80 Hz | -1.0 dBFS |
| [04-active-biamp-4ch-protected-tweeter](04-active-biamp-4ch-protected-tweeter.yml) | Active two-way speakers, one amplifier channel for each driver | 4 | 2200 Hz | -1.0 dBFS |
| [05-late-night-neighbor-friendly](05-late-night-neighbor-friendly.yml) | 2.1 with less low bass | 3 | 80 Hz | -6.0 dBFS |
| [06-garage-door-open-party-profile](06-garage-door-open-party-profile.yml) | 2.1 with the garage door open | 3 | 80 Hz | -1.0 dBFS |

**They are starting points, not tuned systems.** Device names, EQ, trims and delays are placeholders, and nobody has measured or heard
them in your garage. A pass is not permission to play loud.

## Quick start

From the root of a checkout, with Python 3.13 or newer. Nothing is played and nothing else needs to be installed:

```sh
python3 examples/starter-presets/validate_presets.py
```

Copy a preset **outside** the repository, so that your device names are never committed. Edit the copy, then check it:

```sh
mkdir -p ../my-garage-audio
cp examples/starter-presets/02-two-car-garage-2.1-sealed-sub.yml ../my-garage-audio/
python3 examples/starter-presets/validate_presets.py ../my-garage-audio
```

## What to change

1. **Devices:** replace both `hw:AudioInterface,0`. Set `format` and `samplerate` to what your interface supports.
2. **Channels:** `playback: channels` and the mixer's `out` stay equal. To move a speaker, change its `dest`, the position of its label
   and the `channels` of its pipeline step together.
3. **Crossover:** change the high-pass and the low-pass together.
4. **EQ, trims and delays:** replace them with your own measurements. Cuts only, and delays from 0 to 20 ms.
5. **The `garage-preset` line:** the script cannot see your speakers, so this comment has to be true.

```yaml
# garage-preset: mode=2.1 sub=ported port_tuning_hz=28
```

| Field | Values |
|---|---|
| `mode` | `stereo`, `2.1`, `2.2` or `biamp` |
| `sub` | `none`, `sealed` or `ported` |
| `port_tuning_hz` | The tuning of the port. Only for `ported`, and required there |

The labels of the mixer matter too: start them with `tweeter`, `woofer` or `sub` for those drivers.

## What the script checks

Each preset has to pass the [DSP linter](../../docs/dsp-linter.md) without a violation **or a warning**, and then a second set of checks
that does not use the result of the linter:

| Check | Limit |
|---|---|
| EQ and gains | 0 dB or below, also for filters that are not used |
| Shelves | Q at most 0.7071 |
| Limiter | Last on every output, -12.0 to -0.1 dBFS |
| Mixer | The sources of an output add up to at most 1.0; use -6.02 dB each for a mono sub |
| Delays | 0 to 20 ms, also added up on one output |
| Tweeters | Own high-pass, at least 800 Hz |
| Woofers and subs | Own low-pass |
| Ported subs | Subsonic high-pass, at least 18 Hz and at least 0.7 × the port tuning |

The passes that protect a driver must be second order or steeper. What the script cannot verify, such as a compressor, a convolution, a
bypassed step or a second mixer, fails.

| Exit status | Meaning |
|---|---|
| 0 | Every preset passes |
| 2 | A preset is unsafe or cannot be read, there is no preset, or an option is wrong |

`--json` prints the same report as JSON, with `ok`, `error` and one entry in `presets` for each file.

More: the [preset library guide](../../docs/PRESET_LIBRARY_AND_RECIPES.md), with recipes, the agent and how to contribute a preset.
