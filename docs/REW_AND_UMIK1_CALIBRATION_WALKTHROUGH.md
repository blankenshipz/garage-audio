# REW and UMIK-1 calibration walkthrough

Measure your garage with [REW](https://www.roomeqwizard.com/) and a UMIK-1, export the curve as text, and turn it into a **cut-only** CamillaDSP
configuration that the [DSP linter](dsp-linter.md) has checked. No hardware yet? The kit has sample curves, so you can try all of it now.

| You want to | Go to |
|---|---|
| See it work | [10-Second Zero-Hardware Quickstart](#10-second-zero-hardware-quickstart) |
| Measure your garage | [Step-by-Step REW + UMIK-1 Field Guide](#step-by-step-rew--umik-1-field-guide) |
| Know why your boosts are refused | [Why Garage Audio Refuses REW Auto-EQ Positive Boosts](#why-garage-audio-refuses-rew-auto-eq-positive-boosts) |
| Let an agent do it | [Copy-Paste Agent Prompts](#copy-paste-agent-prompts) |
| Help the next garage | [Share your garage](#share-your-garage) |

**Status:** the importer is tested with synthetic curves only, not with a real garage. It reads files and prints text. It plays nothing, opens no audio
device and applies nothing.

## 10-Second Zero-Hardware Quickstart

You need Python 3 and a checkout of this repository. There is nothing to install.

```sh
python3 examples/rew-calibration-kit/import_rew_curve.py --all
```

The first two of five results:

```text
PASS  two_car_garage_workbench_55hz_boom
  Input      240 points, 1 position(s), sealed, sweep at -12 dBFS
  Cut        55 Hz  -9.3 dB  Q 5.28
  Cut        109.9 Hz  -6.4 dB  Q 4.64
  Null       82.3 Hz: skipped, never boosted
  Limiter    -1 dBFS, last
  Linter     0 violations, 0 warnings

PASS  open_door_driveway_bright_horns
  Input      240 points, 1 position(s), sealed, sweep at -15 dBFS
  Cut        3133.6 Hz  -4.7 dB  Q 1.62
  Limiter    -1.5 dBFS, last
  Linter     0 violations, 0 warnings
```

The 82 Hz dip lies between two peaks. The importer reports it and leaves it alone.

### More commands

```sh
python3 examples/rew-calibration-kit/import_rew_curve.py --list
python3 examples/rew-calibration-kit/import_rew_curve.py --sample two_car_garage_workbench_55hz_boom --json
python3 examples/rew-calibration-kit/import_rew_curve.py --sample ported_15in_sub_28hz_room_peaks --emit-yaml
```

`--json` gives the same facts to a script or an agent. An excerpt:

```text
      "filters": [
        {
          "freq_hz": 55.0,
          "q": 5.28,
          "gain_db": -9.3
        },
        {
          "freq_hz": 109.9,
          "q": 4.64,
          "gain_db": -6.4
        }
      ],
      "nulls_skipped_hz": [
        82.3
      ],
      "subsonic_hpf_hz": null,
```

`--emit-yaml` prints the configuration. This is its end, for the ported sub. The high-pass is first and the limiter last:

```yaml
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -3.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, cut_1, cut_2, output_limiter]
```

### Your own export

```sh
python3 examples/rew-calibration-kit/import_rew_curve.py --rew-txt my-garage.txt --sweep-level -12
```

```text
PASS  my-garage
  Input      240 points, 1 position(s), sealed, sweep at -12 dBFS
  Cut        55 Hz  -9.3 dB  Q 5.28
  Cut        109.9 Hz  -6.4 dB  Q 4.64
  Null       82.3 Hz: skipped, never boosted
  Limiter    -1 dBFS, last
  Linter     0 violations, 0 warnings

1 of 1 passed. Nothing was played or applied.
```

This output is from the text of the first sample, saved as `my-garage.txt`. For a ported speaker, add `--enclosure ported --fb 28` with your own port
tuning. `--limiter` sets the limiter, -1 dBFS by default.

| Exit status | Meaning |
|---|---|
| 0 | Every curve gave a configuration with 0 linter violations and 0 warnings |
| 2 | The file cannot be used, or the request is unsafe. The reason is on stderr |

### The samples

All curves are synthetic: a smooth target plus Gaussian peaks and dips. They are in
[sample_rew_exports.json](../examples/rew-calibration-kit/sample_rew_exports.json).

| Bundle | Situation | Result |
|---|---|---|
| `two_car_garage_workbench_55hz_boom` | Closed door, peaks at 55 and 110 Hz, null at 82 Hz | Two cuts, null skipped |
| `open_door_driveway_bright_horns` | Open door, 2 to 5 kHz glare, weak sub-bass | One broad cut, no bass boost |
| `ported_15in_sub_28hz_room_peaks` | Port at 28 Hz, peaks at 42 and 68 Hz | High-pass at 21 Hz, two cuts |
| `multi_point_umik1_spatial_average` | Workbench, lift and barstool | Power average, two gentle cuts |
| `already_flat_treated_garage` | Treated room | No cut, only the limiter |
| `unsafe_positive_boost_rew_filter` | Asks for +6 dB at 82 Hz | **Refused, exit 2** |
| `unsafe_sweep_above_neg12_dbfs` | Sweep at -6 dBFS | **Refused, exit 2** |

## Step-by-Step REW + UMIK-1 Field Guide

REW's menu names differ a little between versions.

### 1. Load the 90 degree calibration file

1. Download the calibration files for the serial number printed on **your** microphone from miniDSP. There are two: 0 and 90 degrees.
2. Connect the UMIK-1 and start REW. When it asks for a calibration file, choose the **90 degree** one. You can change it later in the preferences.
3. Put the microphone on a stand and point it **straight up at the ceiling**, at ear height. Use the 0 degree file only if you point it at one speaker.

The wrong file mostly bends the treble. The [UMIK-1 checklist](../examples/hardware-profiles/umik1-calibration-checklist.md) has more checks.

### 2. Set a safe sweep level

1. Turn the amplifier down and wear hearing protection for the first sweep.
2. In REW's measurement window, set the sweep level to **-12 dBFS or lower**. Start at -30 dBFS and go up only if the noise hides the curve.
3. Raise the amplifier slowly. Stop if you hear distortion, rattling or a driver that hits its stops.
4. For a bare tweeter on its own amplifier, do not sweep the full range. Follow the [commissioning guide](commissioning.md) first.

**REW plays this sweep, so Garage Audio cannot limit it.** The importer only checks the level you give with `--sweep-level`; without it the report
says that no level was given.

### 3. Measure 3 to 5 positions

One spot tells you about that spot. Measure where people are:

| Position | Where |
|---|---|
| Workbench | Head height, where you stand to work |
| Lift | Beside the car |
| Barstool | Seated ear height |
| 1 or 2 more, optional | About 30 cm from the most used spot |

- Turn off the compressor, heater and fans.
- Keep the gain, the volume and the direction of the microphone the same.
- Keep the garage door the same too. Open and closed are two different rooms, so they need two sets of measurements.
- Sweep left and right separately if you can.

Then average the positions in REW, in the **All SPL** view, and export the average. `--rew-txt` takes one file. For how alike the positions are, use the
[multi-mic averaging engine](multi-mic-spatial-averaging-engine.md).

### 4. Export the curve as text

1. Select the measurement or the average.
2. Choose **File > Export > Measurement as text**.
3. Choose logarithmic spacing, a decimal **point**, and spaces or tabs between the columns. The importer smooths the curve itself.

The file looks like this, and the phase column is optional:

```text
* Freq(Hz) SPL(dB) Phase(deg)
20.000 74.12 -32.1
20.586 74.55 -35.9
```

This is the **measurement**, not the filter settings. For a list of EQ filters from REW, use the
[REW and miniDSP migration guide](MIGRATING_FROM_REW_AND_MINIDSP.md).

### 5. Import, listen, measure again

1. Run the importer with your file and read the cuts. Do they match what you hear?
2. Print the configuration with `--emit-yaml`. Replace both `PLACEHOLDER` devices and check the sample rate and the channels.
3. Load it with the amplifier turned down, then measure the same positions again. The new curve is the proof, not the prediction.

**The configuration is for plain stereo outputs.** It has no crossover, so do not use it for active bi-amped speakers: their tweeters would get no
high-pass. With `--enclosure ported` both outputs get the subsonic high-pass.

## Why Garage Audio Refuses REW Auto-EQ Positive Boosts

REW's EQ window can propose boosts to reach a target. In a garage that often costs a lot and gives little.

| Rule in this kit | Value | Why |
|---|---|---|
| **Cut-only EQ** | Gain from -12 to 0 dB, Q from 1 to 10 | +6 dB takes four times the amplifier power |
| **Phase nulls are skipped** | Listed, never filled | See below |
| **Subsonic high-pass for a port** | At least `max(18.0, 0.75 * Fb)` Hz | Below its tuning, a port no longer holds the cone back |
| **Limiter last** | -12.0 to -0.1 dBFS | It catches what the filters let through |
| **Measurement sweep** | At most -12 dBFS | A sweep is a long, steady tone |
| **Direct identify tone** | At most -20 dBFS | It can reach a single driver. This kit plays none; the device worker has this limit |

**Why a null stays.** At 82 Hz the direct sound and a reflection cancel. A boost raises both, so they still cancel, while the amplifier and the cone
work harder. Move the speaker, the sub or the seat instead.

**Why cuts are anchored to the trend.** The importer compares the curve with its own running median, not with a fixed target. A rolled-off
sub or an open door therefore does not turn into a request for bass. A peak counts from 2 dB, a dip from 4 dB.

There is no way around the rules: `--allow-positive-boost`, `--disable-limiter` and `--bypass-safety-bounds` exist only to be refused with exit status 2.
The 0.75 share of Fb is the rule of this kit; other tools here use their own share. See
[the safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md) for what protects a running system.

## Copy-Paste Agent Prompts

| Server | Tools | Use it for |
|---|---|---|
| Garage Audio MCP | 116 tools | Playback, rooms, measurement sessions and corrections |
| Ops MCP | 197 tools, 136 of them read-only | Diagnosis, planning and checks |
| Remote MCP | 3 tools | Access from outside; source only, not deployed |

[Connect a client](AGENT_AND_MCP_INTEGRATION_GUIDE.md) first, or use the chat of the [on-platform agent](agent-sdk.md). **Agents can apply changes
without asking again**, so say when you only want a proposal.

### Any agent with a checkout, no hardware

```text
Run python3 examples/rew-calibration-kit/import_rew_curve.py --rew-txt my-garage.txt --sweep-level -12 --json
in this repository. Explain each cut in one sentence, and say which nulls were skipped and why.
Do not add boosts and do not apply anything.
```

### The on-platform agent or a Garage Audio MCP client

```text
Here is a REW text export of my garage, measured with a UMIK-1 and its 90 degree file, at the workbench
with the door closed. The sweep level was -12 dBFS.

1. Import it with measurement_import as a rew-response. Mark it as measured, orientation 90.
2. Run room_correction_propose and show me every filter. Changes nothing audible.
3. Stop there. Do not call room_correction_apply until I say so.

[paste the export here]
```

After you have read the proposal:

```text
Apply the correction we just discussed with room_correction_apply, then read back the DSP status.
If I say it sounds worse, undo it with dsp_revert.
```

The import takes up to 262,144 characters. If your file is larger, export it with fewer points per octave.

### Check a configuration with the Ops MCP

```text
Check this CamillaDSP configuration with dsp_lint_check. It feeds a ported sub tuned to 28 Hz.
List every violation and warning. Do not change anything.

[paste the output of --emit-yaml here]
```

## Share your garage

**Real curves are what this kit is missing.** Every sample is synthetic, so your export can show us what the importer gets wrong.

- **Post a REW export or a calibration recipe** in a [GitHub issue](https://github.com/blankenshipz/garage-audio/issues): the text file, the size of
  the garage, door open or closed, sealed or ported, and what the importer printed.
- **Add a sample or fix a rule** with a [pull request](https://github.com/blankenshipz/garage-audio/pulls). Start with [CONTRIBUTING.md](../CONTRIBUTING.md).
- **Did a cut make it worse?** Tell us that too. A failed calibration with its curve is as useful as a good one.

Before you post, remove names, notes, file paths and the serial number of the microphone from the header of the export.

If this saved you an evening, star the repository so that the next person with a booming garage finds it.

## Related pages

- [DIY acoustic measurement guide](DIY_ACOUSTIC_MEASUREMENT_GUIDE.md): how to read the curve
- [Zero to calibrated](ZERO_TO_CALIBRATED_WALKTHROUGH.md): the whole path from the first cable
- [Garage acoustic treatment](DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md): lower the peaks without EQ
