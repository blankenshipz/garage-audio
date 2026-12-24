# DAC and microphone compatibility

Will this USB audio interface work, which microphone do you need to measure, and how do you turn the answers into a device policy?
This page joins the pieces. The reference pages are [hardware compatibility](../hardware-compatibility.md) and
[hardware profiles](../hardware-profiles.md).

> **Status: only the Behringer UMC1820 has been used on real hardware.** Everything else is tested with synthetic devices only, and
> measuring with a simulated room. This guide is not a verification: a model named here is not a promise that it works. No DAC or
> microphone was used to write it.

| You want to | Go to |
|---|---|
| Know what a DAC needs | [What makes an interface compatible](#what-makes-an-interface-compatible) |
| Look up a model | [Compatibility matrix](#compatibility-matrix) |
| Choose and connect a microphone | [Measurement microphones](#measurement-microphones) |
| Write `docker-device.json` | [Generate the device policy](#generate-the-device-policy) |
| Start from an example file | [Use the example blueprints](#use-the-example-blueprints) |
| Let an agent check it | [Agent prompts](#agent-prompts) |

Placeholders: `<VID>` and `<PID>` are the USB vendor and product id, `<CARD>` the ALSA card id, and `<SERIAL>` the serial number of
your unit.

## What makes an interface compatible

| Need | Why |
|---|---|
| **Class-compliant USB audio** | It has to work with Linux ALSA without a driver of the maker |
| **A 48000 Hz mode with all the channels you need** | The pipeline runs at 48000 Hz, and measuring needs it. Some interfaces have fewer channels at higher rates |
| **A supported sample format in that mode** | `S16_LE`, `S24_3LE`, `S24_LE`, `S32_LE` or `FLOAT_LE` |
| **Enough separate playback channels** | A headphone socket that repeats outputs 1 and 2 does not count. All outputs must be on one DAC |
| **A stable serial number, or a USB port you can keep** | The policy names one physical unit. [How to choose](../hardware-profiles.md#serial-number-or-usb-port) |
| **Line outputs that suit your amplifiers** | In level and connector |

A device policy accepts 2 to 32 channels and 44100 to 192000 Hz.

**Balanced outputs are general advice, not a requirement of the software.** TRS or XLR rejects hum on the long cable runs of a
garage, but only if the amplifier has balanced inputs too. More: [line cables](hardware-buying-guide.md#line-cables).

### Outputs and layouts

| Outputs used | Layout | Order in the policy |
|---|---|---|
| 2 | `2.0` | Left, right |
| 3 | `2.1` | Left, right, sub |
| 4 | `2.2` | Main left, main right, sub 1, sub 2 |
| 4 | `bi-amp` | **Tweeter** left, **tweeter** right, woofer left, woofer right |

Four outputs always need an explicit `layout`.

> **A wrong bi-amp order can send bass to a tweeter and destroy it.** Check every cable, and
> [set the tweeter floor](../hardware-profiles.md#set-the-tweeter-floor) first.

**There is no layout with more than four outputs.** A DAC with more channels works, but the policy uses at most four of them. Bi-amp
with two subs needs six outputs and a CamillaDSP configuration of your own:
[blueprint 3](hardware-setups.md#blueprint-3-active-bi-amp-2-way-with-two-subs).

## Compatibility matrix

"Profile" means a file in [`config/hardware-profiles/`](../../config/hardware-profiles/). It supplies starting values and does not
prove that a model works. The tiers are for orientation: where this repository has no value for a model, the table says so.

| Tier | Model | Built-in profile | Status | USB id in the profile | Channels, format | You must verify |
|---|---|---|---|---|---|---|
| 2 channels | Focusrite Scarlett 2i2 | `focusrite-scarlett-2i2` | community | `1235`, five 2i2 product ids | 2, `S32_LE` | Everything, with `--inspect` |
| | Behringer UMC204HD | None | | | Confirm with `--inspect` | Everything, with `--inspect` |
| | MOTU M2 | None | | | Confirm with `--inspect` | Everything, with `--inspect` |
| 4 channels | Focusrite Scarlett 4i4 | None, [see below](#which-scarlett-and-minidsp-models-match) | | | Confirm with `--inspect` | Everything, with `--inspect` |
| | Behringer UMC404HD | None | | | Confirm with `--inspect` | Everything, with `--inspect` |
| | MOTU M4 | None | | | Confirm with `--inspect` | Everything, with `--inspect` |
| | miniDSP Flex | `minidsp-flex` | community | `2752:*` | 4, `S32_LE` | Everything, and which USB channels its own DSP uses |
| 8 or more | Focusrite Scarlett 18i20 | None, [see below](#which-scarlett-and-minidsp-models-match) | | | Confirm with `--inspect` | Everything, with `--inspect` |
| | Behringer UMC1820 | `behringer-umc1820` | **verified** | `1397:0514` | 12, `S24_3LE` | Your serial and your wiring. Default outputs are 3 and 4, sub on 5 |
| | MOTU UltraLite-mk5 | `motu-ultralite-mk5` | community | `07fd:000b` | 10, `S24_3LE` | Everything, with `--inspect` |

**verified** covers use on the reference installation, not every layout: subs and four outputs are
[still unverified on real hardware](../hardware-compatibility.md#what-each-status-means).
`*` means that the profile leaves the product id open.

**A model without a profile** normally gets a generic one, by its channel count:

| Channels | Fallback |
|---|---|
| 2 | `generic-usb-stereo` |
| More than 2 | `generic-usb-multichannel`. Its default is 8 channels, so give your real count |

The fallback says nothing about your model. A setup with values that the DAC does not offer stops with a list of its modes.

### Which Scarlett and miniDSP models match

The `focusrite-scarlett-2i2` profile lists the USB product ids of the 2i2 generations: `8006`, `8016`, `8202`, `8210` and `8219`. **A
4i4, an 18i20 or another Scarlett has a different product id and gets a generic profile, whatever its card name is.** Without a
product id, only a card name that contains the model, such as `Scarlett2i2`, selects the 2i2 profile. The name `Scarlett` alone does
not say which model it is, so it gets a generic profile too.

The `minidsp-flex` profile now matches only a card name that starts with `Flex`, such as `Flex` or
`miniDSPFlex`. Other miniDSP devices, such as a UMIK-1 or a 2x4 HD, do not match it and get a generic profile.

Look at `profile` in the output of `--inspect`. If it does not name your model, choose the profile yourself, and give the channels,
format, rate and outputs too. This example is for an interface with 4 channels:

```sh
python3 scripts/bootstrap-container-audio.py --serial <SERIAL> --profile generic-usb-multichannel \
  --vendor <VID> --product <PID> --card-id <CARD> \
  --channels 4 --format S32_LE --rate 48000 --outputs 1,2,3
```

### miniDSP 2x4 HD

It is normally used as an external DSP **after** the DAC, and is not in the built-in profiles. This repository has no facts about it
as a USB device. As an external DSP it is not part of the device policy, and this project neither sees nor checks its settings.
Make sure that crossover and EQ are not applied twice.

## Measurement microphones

You need a microphone only for measuring, not for listening. Phone microphones are not supported.

| | USB, calibrated | XLR, on an input of the interface |
|---|---|---|
| Example | UMIK-1, UMIK-2 | Omnidirectional measurement microphone with phantom power |
| `measurement.mic.kind` | `usb_calibrated` | `interface_input` |
| Calibration | Two files for its serial number, 0° and 90° | Its own file, if it has one |
| Without a calibration for the orientation | Level check and sweep are refused with `calibration_required` | Allowed by default. The result is uncorrected |
| Clock | Its own. Good for levels and EQ, not for fine delays | That of the interface, if this is also the DAC |

### USB microphone: two files, two directions

| File | Point the microphone | Typical use |
|---|---|---|
| **90°** (the default) | Straight up at the ceiling | The whole room, several speakers |
| **0°** | At the speakers | One speaker on its axis |

**Install both files.** Each is active only for its own orientation. The two differ in the treble, so the wrong one gives a wrong
curve, and an EQ built on it is wrong as well.

1. `measure_calibration_status` shows what is active for 0° and 90°.
2. `measure_mic_detect` looks for the microphone. A serial number it finds is only a candidate: compare it with the one printed on
   the microphone.
3. `measure_calibration_fetch` downloads and installs the files. It needs `allow_write` and is the only tool that uses the internet:
   it sends the serial number to the provider, by default the maker miniDSP. That download has not been verified with a real serial.
4. If you do not want that, or it fails, download the files in a browser and use `measure_import_calibration` once for each.

Then use the [checklist](../../examples/hardware-profiles/umik1-calibration-checklist.md) before each session.

### XLR microphone: the order matters

1. Turn the **input gain to minimum**, and the amplifier down.
2. Check the **direct monitor** of the interface. It must not send the microphone to the speakers: that is a feedback path that the
   limits of the DSP do not see.
3. Connect the microphone, then switch **phantom power on, only for the microphone input**. Never use it on an input that has an
   electrical loopback cable.
4. Raise the gain until the [input level](#levels-to-aim-for) is right.

If one switch feeds phantom power to several inputs, unplug the loopback first. In worker mode, which the Docker stack uses,
`measurement.loopback` has to be `null` anyway.

### Levels to aim for

| Value | Good | Warning | Failure |
|---|---|---|---|
| Sweep playback level | At or below **-12 dBFS** | | Above -12 dBFS |
| Input peak, too high | Below -3 dBFS | From -3 dBFS | From -0.5 dBFS |
| Input peak, too low | -35 dBFS or more | Below -35 dBFS | Below -45 dBFS |
| Signal-to-noise ratio | 25 dB or more | Below 25 dB | Below 15 dB |

These are the limits of [measurement QA](../measurement-qa.md#sweep-quality). Identify tones have a lower ceiling of **-20 dBFS**. No
setting or approval raises either ceiling, and your own configuration may set lower ones.

**If the microphone hears too little, raise its gain or move it closer. Never raise the sweep above the ceiling.**

### Sound level in dB SPL

Leave `measurement.mic.dbfs_at_94db_spl` at `null` until somebody has checked it with a calibrator. All levels are then relative. With
a value there and a `Sens Factor` in the calibration file you get an estimate only, marked `"spl_basis": "nominal_unverified"`.
**Do not use it to decide what is safe for your ears.**

## Generate the device policy

Two kinds of JSON file are easy to confuse:

| | Hardware profile | Device policy, version 2 |
|---|---|---|
| Describes | A **model** | **Your unit** |
| Where | `config/hardware-profiles/*.json` | `/etc/garage-audio/docker-device.json`, owned by root |
| Marked by | `"schema": 1` | `"version": 2` |
| Serial number | Never | Yes, or a USB port |
| Used during playback | No | Yes, it is the only one obeyed |

**Let the bootstrap write the policy.** It also makes the udev rule, the `garage-dac` account and the lock file from the same values.
Run it from the root of the checkout.

**1. Inspect.** This needs no root, plays nothing and changes nothing:

```sh
python3 scripts/bootstrap-container-audio.py --inspect
```

Choose one mode under `playback`, and use its channels, format and rate together.

**2. Check.** Without `--apply`, the script only compares your description with the DAC. Here for a 4-channel DAC with a sub:

```sh
python3 scripts/bootstrap-container-audio.py --serial <SERIAL> \
  --vendor <VID> --product <PID> --card-id <CARD> \
  --channels 4 --format S32_LE --rate 48000 --outputs 1,2,3
```

Success prints JSON with `"inspect_only": true`. For a DAC without a usable serial, use `--usb-port` with the `usb_port` from step 1
instead of `--serial`. For four outputs, add `--layout 2.2` or `--layout bi-amp`.

**3. Apply.** Switch the amplifier off, and read [install step 5c](../operations/install.md#5c-apply) first. Then repeat the command as
root:

```sh
sha=$(sha256sum /absolute/path/to/frozen-inventory.json | cut -d' ' -f1)
sudo python3 scripts/bootstrap-container-audio.py --apply \
  --frozen-inventory /absolute/path/to/frozen-inventory.json \
  --candidate-sha256 "$sha" \
  --receipt /root/garage-audio-receipts/device-bootstrap-1 \
  --serial <SERIAL>          # and every other option you used in step 2
```

The `--receipt` directory must not exist yet. To change the wiring later, stop the service first and follow
[changing the speaker layout](../hardware-profiles.md#changing-the-speaker-layout).

**To review a policy file**, use the validator of the service. It checks the form, not whether the DAC is attached:

```sh
python3 scripts/check-host-config --device-policy /path/to/docker-device.json
```

The unedited [template](../../examples/deploy/docker-device.example.json) **fails on purpose**, because `<VID>` and the other
placeholders are not valid values. More: [device policy](deployment-and-operations.md#device-policy).

## Use the example blueprints

| Blueprint | Model |
|---|---|
| [`focusrite-scarlett-4i4.example.json`](../../examples/hardware-profiles/focusrite-scarlett-4i4.example.json) | Focusrite Scarlett 4i4 |
| [`behringer-umc404hd.example.json`](../../examples/hardware-profiles/behringer-umc404hd.example.json) | Behringer UMC404HD |
| [`motu-m4.example.json`](../../examples/hardware-profiles/motu-m4.example.json) | MOTU M4 |

They have the shape of a hardware profile, for reference. **They are not installed profiles**: `--profile motu-m4` is refused as
unknown. All three have the same **unverified placeholders**: 4 channels, `S32_LE`, 48000 Hz, outputs 1 and 2, and a sub on 3. They
contain no USB ids and no card name, because nobody has confirmed them here.

This turns a blueprint into a policy that you can read and compare. It opens no device and writes no file. Replace the four
placeholders and the `capabilities` with your values from `--inspect`, and run it from the root of the checkout with
`PYTHONPATH=. python3 -B`:

```python
import json
from pathlib import Path
from garage_audio.hardware_profile import load_profile

profile = load_profile(Path('examples/hardware-profiles/motu-m4.example.json'))
policy = profile.to_policy_dict(
    {'vendor': '<VID>', 'product': '<PID>', 'alsa_card': '<CARD>', 'pcm': 0, 'serial': '<SERIAL>'},
    capabilities={'channels': 4, 'format': 'S32_LE', 'samplerate': 48000},
    outputs=[1, 2, 3])
print(json.dumps(policy, indent=2))
```

- With the placeholders still in it, it stops with `identity.vendor: four lower-case hex digits required`.
- `outputs` is left, right, sub. Without it you get `[1, 2]`, which is stereo.
- For four outputs, add `layout='2.2'` or `layout='bi-amp'`.
- **A policy that validates is not a DAC that works.** Only the check in step 2 compares it with the real device. Use the bootstrap for
  the installed file.

If your model works, you can [add a real profile](../hardware-profiles.md#add-a-profile). Never put a serial number in it.

## Agent prompts

For an agent connected to the [ops MCP server](../ops-mcp.md). Prompts 1, 3 and 4 use read-only tools. **Prompt 2 records, and one
step of it makes sound.** Replace the values in angle brackets, and check the answer against your data sheets.

### 1. Check the calibration (read-only)

> Check my measurement microphone. Use `measure_status`, `measure_mic_detect`, `measure_calibration_status` and
> `measure_list_calibrations`. Tell me which calibration is active for 0 and for 90 degrees, and ask me to compare the serial with the
> one printed on the microphone. Then I paste the text of my 90 degree file: run `mic_calibration_audit` on it with
> `expected_orientation` `90deg`. List every warning. Do not download, import or play anything.

To install a missing file, ask separately. `measure_calibration_fetch` needs `allow_write` and uses the internet;
`measure_import_calibration` stores the file on the server.

### 2. Check noise and level (records; one step is audible)

> The microphone is at my seat and points straight up. First run `measure_noise_check` and tell me the result. Then stop and ask me
> whether everybody is ready. Only after I say yes, run `measure_level_check` for the left channel, and then one `measure_sweep` for
> it. Never go above -12 dBFS. If the signal is too weak, tell me to raise the microphone gain, not the sweep. Then pass the levels you
> got to `sweep_quality_audit`. Do not guess a value that you do not have.

All three `measure_` tools need `allow_write` and `allow_measure`. The noise check plays nothing. **The level check and the sweep are
audible.** `measure_abort` stops them. For three or more sweeps from the same spot, let the agent use `measurement_session_audit`.

### 3. Check the gain from DAC to amplifier (read-only)

> Check my gain staging with `gain_staging_analyze`. The DAC delivers `<DBU>` dBu at 0 dBFS, the amplifier needs `<VRMS>` Vrms for full
> power and has `<GAIN>` dB of gain, the speakers have `<SENSITIVITY>` dB at 1 W and 1 m and `<OHM>` ohm, and I sit `<METRES>` m away. Tell me
> whether the DAC overdrives the amplifier, how loud the hiss is, and which analog pad would help. Then run `gain_staging_audit` on the
> analysis. Only cuts, no boosts. If I left out a value, ask me and do not assume it.

This calculates from data sheets and measures nothing. While music plays, `dsp_get_levels` reads levels, peaks and clipped samples.
In worker mode, which the Docker stack uses, it returns the status of the worker instead.

### 4. Check the channel map (read-only)

> Plan the outputs of my DAC with `dac_channel_matrix`: topology `2.1`, `<CHANNELS>` DAC channels, `index_base` 1, left on 1, right on 2,
> sub on 3. Run `gain_staging_audit` on the matrix. Show me a table of output numbers counted from 1, and compare it with the `outputs`
> of the device policy that I paste without its serial number. Apply nothing.

> **For bi-amp, the order is different.** This planner lists the woofers first, the device policy the **tweeters** first. Compare by
> role, never by position. The matrix contains no high-pass.

### Then identify each speaker (audible)

A plan does not prove the wiring. Before you play music, with the volume low, let the agent play short tones on one speaker at a time
and tell it which one you heard. The tool is `speaker_identify` on the [Garage Audio MCP server](mcp.md#garage-audio-mcp), and
`dsp_identify_speaker` on the ops server. The ceiling is -20 dBFS.

## Related pages

| Page | For |
|---|---|
| [Hardware profiles](../hardware-profiles.md) | Every profile field, serial or USB port, layouts |
| [Hardware compatibility](../hardware-compatibility.md) | The generated table of built-in profiles, and how to report a result |
| [Hardware buying guide](hardware-buying-guide.md) | What to buy, and what to avoid |
| [Hardware blueprints](hardware-setups.md) | Four complete example systems |
| [Deployment and operations](deployment-and-operations.md) | Both host files, upgrades and health checks |
| [Install procedure](../operations/install.md#5-device-bootstrap) | The bootstrap in full |
| [Room measurement](../ops-mcp-measurement.md) | Microphone configuration, safety limits and the guided session |
| [Measurement QA](../measurement-qa.md) | The checks for calibration files, sweeps and sessions |
| [Sweep advisor](../sweep-advisor.md) | Sweep length, signal-to-noise ratio and the reflection gate |
| [UMIK-1 checklist](../../examples/hardware-profiles/umik1-calibration-checklist.md) | Right before a measurement |
