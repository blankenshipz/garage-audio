# Real-world garage recipes

Pick the person who sounds like you, copy their CamillaDSP recipe, verify it with one command, then tune it with your
own ears and measurements. The files are in [examples/garage-audio-recipes](../examples/garage-audio-recipes/README.md).

**These are starting points, not measured results for your room.** No recipe was tuned on your speakers, and none
promises a sound level.

## Pick your persona

| Persona | Recipe | What it does | Outputs | Limiter | Play cap | Watch out for |
|---|---|---|---|---|---|---|
| Weekend woodworker | [01](../examples/garage-audio-recipes/01-weekend-woodshop.yaml) | Voice and podcast clarity, cut-only mud trim | 2 | -3 dBFS | 240 min | Tool noise; do not turn up to beat it |
| Car detailer | [02](../examples/garage-audio-recipes/02-detailing-bay-open-door.yaml) | Cuts for concrete bounce, bass roll-off | 2 | -4 dBFS | 180 min | An open door sends sound outside |
| Home gym lifter | [03](../examples/garage-audio-recipes/03-garage-home-gym.yaml) | Cut-only loudness contour, ported sub with subsonic filter | 2.1 | -3, sub -4 dBFS | 90 min | Loudness is easy to misjudge while training |
| Late-night mechanic | [04](../examples/garage-audio-recipes/04-late-night-wrenching.yaml) | Clear at low level, little bass | 2 | -6 dBFS | 60 min | Neighbors and quiet hours |
| Cookout host | [05](../examples/garage-audio-recipes/05-backyard-driveway-cookout.yaml) | Patio stereo, ported sub, delayed second zone | 4 | -3 dBFS | 240 min | Spill; guests close to speakers |

### Hearing first

NIOSH recommends no more than **85 dBA over 8 hours**, with a **3 dB exchange rate**: every 3 dB more halves the time,
so 88 dBA is 4 hours, 91 dBA is 2 hours and 94 dBA is 1 hour. Tools count toward the same daily dose as music.

A limiter at -6 dBFS limits the **digital signal, not the sound pressure level**. How loud the room gets depends on the
volume, the amplifier, the speakers, the distance and the room. Measure at your ear with a sound level meter. The play
cap is a note in the recipe's JSON file; CamillaDSP does not enforce it.

## Set up

1. Get the repository:

   ```sh
   git clone https://github.com/blankenshipz/garage-audio.git
   cd garage-audio
   ```

2. Verify the recipes:

   ```sh
   python3 examples/garage-audio-recipes/verify_recipes.py
   ```

3. Copy them outside the repository **once**, and set your devices, channels and, for a ported sub, its tuning, as
   [Adapt devices and channels](../examples/garage-audio-recipes/README.md#adapt-devices-and-channels) says. Edit only
   that copy.
4. Verify your copy, and let CamillaDSP check the file you will use:

   ```sh
   python3 examples/garage-audio-recipes/verify_recipes.py --dir ../my-garage-recipes
   camilladsp --check ../my-garage-recipes/01-weekend-woodshop.yaml
   ```

   No CamillaDSP installed? The repository vendors one for Linux x86-64:
   [how to run the check with it](../examples/garage-audio-recipes/README.md#verify).

5. Save the configuration that runs now, turn the amplifiers down, load your file, and test one output at a time.
   [How to back out](../examples/garage-audio-recipes/README.md#back-out).

## What the verifier prints

This is its output when `camilladsp` is not on the `PATH`. `skipped` means that `camilladsp --check` was not run.

```console
$ python3 examples/garage-audio-recipes/verify_recipes.py
PASS  01-weekend-woodshop: linter pass, 0 warnings; 2 outputs; limiter -3 dBFS; play cap 240 min
PASS  02-detailing-bay-open-door: linter pass, 0 warnings; 2 outputs; limiter -4 dBFS; play cap 180 min
PASS  03-garage-home-gym: linter pass, 0 warnings; 3 outputs; limiter -4, -3 dBFS; play cap 90 min
PASS  04-late-night-wrenching: linter pass, 0 warnings; 2 outputs; limiter -6 dBFS; play cap 60 min
PASS  05-backyard-driveway-cookout: linter pass, 0 warnings; 4 outputs; limiter -3 dBFS; play cap 240 min
camilladsp --check: skipped (camilladsp is not installed). This is not a pass.
Verified 5 of 5 recipes.
```

## Ask your AI agent

The prompts use tools of the two local MCP servers in this repository, described in the
[MCP guide](guides/mcp.md): the **ops server** (`dsp_lint_check`, `dsp_lint_diff`, `noise_exposure_plan`,
`loudness_contour_plan`) and the **Garage Audio server** (`hardware_inspect`, `audio_volume_get`,
`playback_sleep_timer_set`). Which of them your agent sees depends on the server you connect and on its settings.

The Garage Audio server's tools act on the appliance's own DSP and playback. None of these prompts loads a recipe
file into CamillaDSP: you do that yourself. `playback_sleep_timer_set` stops playback through the appliance only.

### Weekend woodworker

```text
Read examples/garage-audio-recipes/01-weekend-woodshop.yaml and .json. Check the configuration with dsp_lint_check
and tell me every warning. Then ask me which tools I will run, for how many minutes, their level in dBA if I have
measured it, and what hearing protection I wear, and put that into noise_exposure_plan. Where I have no
measurement, use one of the tool's presets and say that it is an estimate. Do not change anything.
```

### Car detailer

```text
Read examples/garage-audio-recipes/02-detailing-bay-open-door.yaml. I will give you the frequencies where my bay rings.
Propose changed Peaking filters that only cut, then compare the old and new configuration with dsp_lint_diff, and
show me the diff. Do not boost, do not raise the limiter and do not apply anything.
```

### Home gym lifter

```text
Read examples/garage-audio-recipes/03-garage-home-gym.yaml and .json. Ask me for my sub's port tuning and do not
assume it. Run dsp_lint_check with ported_sub_channels [2] and port_tuning_hz set to my answer, and say whether the
subsonic high-pass is at least 0.7 times it and at least 18 Hz. Use loudness_contour_plan for comparison only, and suggest cuts only.
```

### Late-night mechanic

```text
Use audio_volume_get to read the current volume, then ask me before you change anything. If I say I am starting now,
set playback_sleep_timer_set to 60 minutes. Remind me that the -6 dBFS limiter is not a sound level limit, and ask me
to check outside with the door closed.
```

### Cookout host

```text
Use hardware_inspect to tell me how many outputs are present. Read
examples/garage-audio-recipes/05-backyard-driveway-cookout.yaml and .json and say what has to change for my hardware.
Lint the changed configuration with dsp_lint_check, with ported_sub_channels [2] and my port_tuning_hz. Keep all
gains at 0 dB or below and all delays between 0 and 20 ms. Do not load it for me.
```

After an agent has edited a copy, run the verifier yourself with `--dir`. An agent saying "safe" is not a check.

## Make it yours, then give it back

Your garage is different, and that is the point. This project gets better when real owners share what did and did not
work.

- **Tried a recipe?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues/new) with the recipe, your
  room and speakers, what you changed and why. Say what you measured and with what; "sounded better to me" is welcome
  too, labeled as such.
- **Built a better one, or a new persona?** [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls)
  with a `.yaml` and `.json` pair that keeps the bounds. Read [CONTRIBUTING.md](../CONTRIBUTING.md) first.
- **Found a way past the verifier?** [Report it](https://github.com/blankenshipz/garage-audio/issues). A recipe that
  can hurt a speaker or an ear is a bug.
- **Looking for something to pick up?** Browse the [open issues](https://github.com/blankenshipz/garage-audio/issues).

Leave host names, addresses, tokens and other private details out of what you share.
