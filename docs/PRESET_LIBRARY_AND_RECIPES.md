# Preset library and recipes

Six CamillaDSP starter presets for typical garages, how to fit one to your system, and how to check every edit before it reaches a
speaker. The files are in [examples/starter-presets](../examples/starter-presets/README.md).

> **The presets are starting points, not tuned systems.** Nobody has measured or heard them in your garage. A pass covers the file, not
> your wiring, amplifier, speakers or volume, and is not permission to play loud.

- [Try it in one minute](#try-it-in-one-minute)
- [Choose a preset](#choose-a-preset)
- [Fit it to your DAC](#fit-it-to-your-dac)
- [Change the crossover](#change-the-crossover)
- [Verify every edit](#verify-every-edit)
- [Recipes](#recipes)
- [Load it](#load-it)
- [Ask the agent](#ask-the-agent)
- [Contribute a preset](#contribute-a-preset)

## Try it in one minute

You need Python 3.13 or newer. No audio hardware, and nothing is played:

```sh
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
python3 examples/starter-presets/validate_presets.py
```

Real output, without the columns for the sub, the delay and the peak:

```text
Preset                                     Mode    Outputs  Crossover Hz  Limiter dBFS  Result
01-workshop-nearfield-stereo.yml           stereo  2        -             -1.0          PASS
02-two-car-garage-2.1-sealed-sub.yml       2.1     3        80            -1.0          PASS
03-two-car-garage-2.1-ported-sub-28hz.yml  2.1     3        80            -1.0          PASS
04-active-biamp-4ch-protected-tweeter.yml  biamp   4        2200          -1.0          PASS
05-late-night-neighbor-friendly.yml        2.1     3        80            -6.0          PASS
06-garage-door-open-party-profile.yml      2.1     3        80            -1.0          PASS

6 of 6 presets pass. Nothing was played or applied.
```

## Choose a preset

| Your system | Preset | Playback channels |
|---|---|---|
| Two monitors or bookshelf speakers, no sub | [01](../examples/starter-presets/01-workshop-nearfield-stereo.yml) | 2 |
| Two speakers and a **sealed** sub | [02](../examples/starter-presets/02-two-car-garage-2.1-sealed-sub.yml) | 3 |
| Two speakers and a **ported** sub | [03](../examples/starter-presets/03-two-car-garage-2.1-ported-sub-28hz.yml) | 3 |
| Two-way speakers **without** passive crossovers | [04](../examples/starter-presets/04-active-biamp-4ch-protected-tweeter.yml) | 4 |
| 2.1 with a sealed sub, late in the evening | [05](../examples/starter-presets/05-late-night-neighbor-friendly.yml) | 3 |
| 2.1 with a sealed sub, and the door open | [06](../examples/starter-presets/06-garage-door-open-party-profile.yml) | 3 |

- **A port in the cabinet means ported.** Below its tuning the port no longer holds the cone back, so that sub needs its subsonic
  high-pass. Presets 05 and 06 are for sealed subs; [this recipe](#use-05-or-06-with-a-ported-sub) adapts them.
- **Speakers with two binding posts are usually not active.** If the passive crossover is still inside, preset 04 is wrong for them.
- **Two subs, or a woodshop?** See the [garage starter kits](STARTER_KITS_GUIDE.md).

All six only cut. An open door loses bass, and preset 06 does not boost it back: it turns the mains down by 3 dB, so the sub is stronger
in comparison and the headroom stays.

## Fit it to your DAC

Work on a copy **outside** the repository, so that your device names are never committed:

```sh
mkdir -p ../my-garage-audio
cp examples/starter-presets/02-two-car-garage-2.1-sealed-sub.yml ../my-garage-audio/
aplay -l      # playback devices
arecord -l    # capture devices
```

1. **Replace both `hw:AudioInterface,0`.** Prefer `hw:CARD=<NAME>`: a card number can change after a restart.
2. **Set `format` and `samplerate`** to what the interface supports.
3. **Match the channel count.** Many interfaces only open with all their channels. Raise `playback: channels` and the mixer's `out`
   together, and add a label for each new output. An output without a mapping stays silent.
4. **Match the outputs.** CamillaDSP counts from 0, while many cases print numbers from 1.

For example, a 4-channel interface with the sub on the last output. The lines that change:

```diff
   playback:
-    channels: 3
+    channels: 4
 mixers:
     channels:
-      out: 3
+      out: 4
-    labels: [main_left, main_right, sub]
+    labels: [main_left, main_right, unused_2, sub]
     mapping:
-      - dest: 2
+      - dest: 3
 pipeline:
     description: Sealed sub
-    channels: [2]
+    channels: [3]
```

**The easy mistake is to forget the last line.** The sub then plays full range without its limiter, and the validator fails. More wiring
maps are in the [DAC channel mapping guide](guides/dac-channel-mapping-and-routing-guide.md).

## Change the crossover

| Preset | Filters, always changed together | Limits |
|---|---|---|
| 02, 03, 05, 06 | `main_highpass`, `sub_lowpass` | 60 to 120 Hz suits most mains; check their data sheet |
| 04 | `tweeter_highpass`, `woofer_lowpass` | **Never below 800 Hz**, and never below what the tweeter data sheet allows |

800 Hz is the lowest value that the validator accepts, not a safe value for your tweeter. Most dome tweeters need 2000 Hz or more. The
[crossover guide](guides/active-biamp-crossover-guide.md) shows how to commission one.

**Ported sub:** change `sub_subsonic` and `port_tuning_hz` in the `garage-preset` line together. The high-pass has to be at least 18 Hz
and at least 0.7 × the port tuning:

| Port tuning | Lowest subsonic high-pass |
|---|---|
| 25 Hz | 18 Hz |
| 28 Hz | 19.6 Hz (the preset uses 20 Hz) |
| 35 Hz | 24.5 Hz |

## Verify every edit

**1. Validate the copy.** This runs the DSP linter and a second, independent set of checks:

```sh
python3 examples/starter-presets/validate_presets.py ../my-garage-audio
```

Exit status 0 means that every file passes, and 2 that one is unsafe or cannot be read. In a script:

```sh
python3 examples/starter-presets/validate_presets.py ../my-garage-audio --json > report.json || exit 1
```

A boost of 3 dB on `main_peq_1`, for example, gives (shortened):

```text
  - cut_only: main_peq_1: boosts, gain 3; the highest allowed is 0 dB
```

**2. Look at the linter's report** for the peak, limiter and high-pass of each output. Name the drivers, or it skips their checks:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config ../my-garage-audio/02-two-car-garage-2.1-sealed-sub.yml --speaker-mode 2.1
```

| Preset | Options |
|---|---|
| 01 | `--speaker-mode stereo` |
| 02, 05, 06 | `--speaker-mode 2.1` |
| 03 | `--speaker-mode 2.1 --ported-sub-channel sub --port-tuning-hz 28` |
| 04 | `--speaker-mode biamp --tweeter-channel tweeter_left --tweeter-channel tweeter_right` |

`garage-audio lint-dsp check` runs the same linter, but reads JSON only; see [DSP linter](dsp-linter.md).

**3. Ask CamillaDSP itself**, if it is installed: `camilladsp --check FILE`. It says whether CamillaDSP accepts the file. It also
accepts a boost or a missing limiter, so it does not replace the first two.

## Recipes

Validate again after each one.

### Use your own measurement

Measure at the listening position ([walkthrough](guides/measurement-walkthrough.md)), then replace the `..._peq_...` and `sub_mode_...`
filters. Cut clear peaks. A dip is a cancellation: move the speaker, the sub or the seat instead of filling it.

### Less bright

In preset 01, lower the gain of `concrete_brightness_shelf` from -3 to -4 dB. To use it in a 2.1 preset, copy the filter and add its name
to both mains **before** `output_limiter`. Keep its Q at 0.7071 or below: a steeper shelf overshoots and boosts.

### Use 05 or 06 with a ported sub

1. Change the comment line to `# garage-preset: mode=2.1 sub=ported port_tuning_hz=<your tuning>`.
2. Set `sub_subsonic` to at least 18 Hz and at least 0.7 × the tuning. Their 25 Hz is enough up to a tuning of 35 Hz.

### Align the sub or the drivers

`sub_delay`, `tweeter_delay` and `woofer_delay` take 0 to 20 ms. A negative delay does not exist: delay the output that arrives first.
10 cm are about 0.29 ms.

## Load it

> **The Garage Audio device worker does not load these files.** On the supported Docker stack it builds its own configuration, with the
> same kind of limits; see [audio configuration](audio-configuration.md). There, use the [agent](#ask-the-agent) to get the same settings.
> The files are for a CamillaDSP that you run yourself.

With your own CamillaDSP, the file is all the protection there is: nothing stops the music after four hours, and a later edit is not
checked for you. Before the first sound:

1. Turn every amplifier down, and mute it before you load a changed file.
2. Bi-amp: leave the tweeters disconnected until every output is identified. A swapped cable can destroy a tweeter at once.
3. Go through the [pre-power-on checklist](guides/hardware-wiring-and-safety.md#pre-power-on-checklist).
4. Play quietly, one output at a time.

## Ask the agent

On the Docker stack, the built-in agent or any [MCP client](AI_AGENT_AND_MCP_QUICKSTART.md) can switch the sound:

> Save the sound as "before party", then switch to the open-door party scene.

**A change applies directly by default.** There is no confirmation step, so ask for a preview if you only want to look. It stops playback
and takes effect at the next Play. An operator can require approval ([optional](ops-mcp.md#human-approval)).

There is no tool that loads a preset file. These come closest:

| Preset | Closest built-in | Tool |
|---|---|---|
| 01 | `builtin:soft-treble`, a high shelf of -3 dB at 4 kHz | `audio_preset_apply` |
| 05 | Scene `late_night`, less bass and a volume ceiling | `scene_apply` |
| 06 | Scene `garage_party`, a small cut around 500 Hz | `scene_apply` |

`scene_preview` shows what a scene would change, and `scene_revert` goes back. A built-in replaces the correction EQ, also a measured one,
so save a snapshot first.

To rebuild a preset with your own values, ask for each part. The names are those of the
[Garage server](guides/mcp.md); the [Ops server](ops-mcp.md) has others for some of them:

| Part | Garage server | Ops server, worker mode |
|---|---|---|
| Way back | `dsp_snapshot_save`, `dsp_snapshot_restore` | The same |
| Layout with its crossover | `audio_layout_apply` | - |
| Crossover | `audio_layout_apply`, `audio_biamp_crossover_set` | `dsp_set_crossover` |
| EQ | `dsp_eq_set`, `dsp_filters_apply` | `dsp_update_peq` |
| Delay and trim | `audio_speaker_align_set` | `dsp_set_channel_delay`, `dsp_set_channel_gain` |
| Lint a configuration given as JSON | - | `dsp_lint_check` |

For example, for preset 02:

> Save a snapshot named "before preset 02". Set the crossover to 80 Hz. On the mains, cut 3 dB at 125 Hz with Q 4. On the sub, cut 4 dB at
> 28 Hz and 3 dB at 56 Hz, both with Q 5, and delay it by 1 ms. Then tell me what changed.

### Limits that the agent cannot change

Applying directly does not mean without limits. The device worker enforces these, whatever anybody asks for:

| Limit | Value |
|---|---|
| EQ | Cuts only, -12 to 0 dB; shelves with Q up to 0.7071 |
| Limiter | Always on, last on every output, -12 to -0.1 dBFS |
| Delay | 0 to 20 ms |
| Bi-amp tweeter high-pass | At least 800 Hz, or the higher floor of the owner |
| Playback | Stops 240 minutes after Play at the latest. No timer or scene extends it |

The limiter ceiling and the subsonic high-pass come from the owner's policy on the device, not from a tool. So the -6 dBFS of preset 05 is
a setting for the owner, not for the agent. A sleep timer can stop the music sooner: `playback_sleep_timer_set`.

**Without the device worker, in [legacy mode](ops-mcp.md#two-modes-worker-docker-stack-and-legacy), nothing enforces the 240 minutes.**

## Contribute a preset

Did you adapt a preset to a layout that is missing here? Others can start from it.

1. **Copy the closest preset** to `examples/starter-presets/` with the next number, for example `07-one-car-garage-stereo.yml`.
2. **Remove everything about your host:** `hw:AudioInterface,0` as the device, and no serial numbers, host names or addresses.
3. **Write the header:** the `garage-preset` line, the outputs, what the preset is for, and which values are placeholders.
4. **Add it** to the table in the [README](../examples/starter-presets/README.md) and to `PRESETS` in `tests/starter_presets_kit.py`.
5. **Run the checks:**

   ```sh
   python3 examples/starter-presets/validate_presets.py
   python3 tests/starter_presets_kit.py
   python3 scripts/check-no-host-values.py
   ```

6. **Send a [pull request](https://github.com/blankenshipz/garage-audio/pulls).** Say which speakers and interface you used, and whether
   you measured the result. [CONTRIBUTING](../CONTRIBUTING.md) has the rest.

No time for a pull request, or did a preset not work? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the preset,
the room size, the speaker types and what you had to change. If the library helped, a
[star](https://github.com/blankenshipz/garage-audio) helps other garage builders find it.

## More

- [Starter kits guide](STARTER_KITS_GUIDE.md): four kits with setup steps
- [CamillaDSP safety linting](guides/camilladsp-safety-linting-guide.md): every rule, and how to fix a failure
- [Listening scenes](listening-scenes.md)
- [Speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md)
