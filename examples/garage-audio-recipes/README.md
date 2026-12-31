# Garage audio recipes

Five CamillaDSP starting points for real garage situations. They are **not measured results** for your room,
speakers or yard: nobody has tuned them to your equipment. Start quiet, listen, measure, and only cut.

The [adoption cookbook](../../docs/REAL_WORLD_GARAGE_RECIPES.md) compares them and has AI-agent prompts.

## What each recipe is for

Each recipe is a CamillaDSP file (`.yaml`) and a JSON file of the same name with what CamillaDSP cannot hold: the
persona, the play cap, the output roles, the speaker assumptions (such as the sub's tuning, Fb), and the hearing and
neighbor notes. The JSON file does not repeat the DSP settings; the verifier checks that its outputs and tuning fit
the `.yaml` file.

| Recipe | For | Outputs | Limiter | Play cap |
|---|---|---|---|---|
| `01-weekend-woodshop` | Voice and podcasts between cuts, cut-only mud trim | 2 | -3 dBFS | 240 min |
| `02-detailing-bay-open-door` | Concrete bay, door open, less bass for the neighbors | 2 | -4 dBFS | 180 min |
| `03-garage-home-gym` | Energetic music, cut-only contour, ported sub with subsonic filter | 2.1 | -3, sub -4 dBFS | 90 min |
| `04-late-night-wrenching` | Clear at low level, little bass | 2 | -6 dBFS | 60 min |
| `05-backyard-driveway-cookout` | Patio stereo, ported sub and a delayed second zone | 4 | -3 dBFS | 240 min |

The play cap is a note to you and your automation. **CamillaDSP does not enforce it.** Set a timer.

## Verify

Python 3 and this repository are enough. From the repository root:

```sh
python3 examples/garage-audio-recipes/verify_recipes.py
```

It runs the repository's [DSP linter](../../docs/dsp-linter.md) on every recipe, needs the verdict `pass` without a
single warning, and checks these bounds:

- a limiter between -12 and -0.1 dBFS as the last filter of every output (recipe 04: exactly -6 dBFS)
- no positive gain anywhere: filters, shelves, mixer sources, the sum of a mixer output, the volume fader; processors
  are not accepted at all
- shelf Q at most 0.7071
- a tweeter output (bi-amped) has a high-pass at 800 Hz or higher
- delay from 0 to 20 ms
- a ported sub has a high-pass at 0.7 times its tuning or higher, and at least 18 Hz
- a play cap of at most 240 minutes

A missing recipe fails. So does any other `.yaml` or `.yml` file in the folder, and any recipe file in a subfolder,
because it was not verified. A recipe `.yaml` file may use only plain spaces and LF line ends: tabs, CR, other control
characters, Unicode line separators, byte order marks and unusual spaces fail, even in a comment.

If `camilladsp` is on your `PATH`, it also runs `camilladsp --check` on each recipe that passed. If it is not, it
prints `skipped`: that check has then not been made. A pass says nothing about your wiring, your device names or how
loud the room gets.

No CamillaDSP installed? On Linux x86-64 you can use the one this repository vendors
([provenance](../../vendor/dsp/PROVENANCE.md); it needs the ALSA library, `libasound.so.2`). From the repository root:

```sh
mkdir -p ../camilladsp-bin
tar -xzf vendor/dsp/camilladsp-linux-amd64-v4.1.3.tar.gz -C ../camilladsp-bin
PATH="$PWD/../camilladsp-bin:$PATH" python3 examples/garage-audio-recipes/verify_recipes.py
```

## Adapt devices and channels

1. Copy the whole folder outside the repository, so that all five recipes and your changes stay together. Do this
   once: `mkdir` stops the command if the copy is already there, so your edits are not overwritten or nested.

   ```sh
   mkdir ../my-garage-recipes && cp -r examples/garage-audio-recipes/. ../my-garage-recipes
   ```

2. In the recipe you use, replace `hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER`, and set `format` and
   `samplerate` to what your interface supports. `aplay -l` and `arecord -l` list ALSA devices.
3. **More hardware outputs than the recipe has** (for example 3 used on an 8-channel card): raise
   `devices.playback.channels`, the mixer's `channels.out` and its `labels`, add a mapping with `sources: []` for each
   unused output, give each a filter step with a limiter, and add it to `outputs` in the JSON file with the role
   `full_range`. Recipes without a mixer need one for this.
4. Set `port_tuning_hz` to your sub's tuning and raise its subsonic high-pass if needed. A sealed sub has the role
   `sub` and `port_tuning_hz: null`.
5. Verify your copy, then check it with CamillaDSP:

   ```sh
   python3 examples/garage-audio-recipes/verify_recipes.py --dir ../my-garage-recipes
   camilladsp --check ../my-garage-recipes/01-weekend-woodshop.yaml
   ```

The verifier reads a deliberately small part of YAML and accepts only the settings the recipes use. Anything else
fails instead of passing unchecked.

Before the first sound, turn the amplifiers down and test each output on its own. A wrong channel can send full-range
signal to a tweeter or a sub.

## Back out

The recipes change nothing until you load one into CamillaDSP yourself.

1. **Before** loading a recipe, save a copy of the configuration that is running now.
2. To go back, turn the amplifiers down, load that copy (or point CamillaDSP at it and restart it), and check each
   output again at low level.

Do not overwrite a configuration that the Garage Audio appliance manages with one of these files; on the appliance,
use its own [DSP snapshots](../../docs/guides/mcp.md) and controls.
