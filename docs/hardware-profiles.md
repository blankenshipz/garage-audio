# Hardware profiles: using your own USB DAC

A **hardware profile** is a small JSON file that describes a DAC *model*: how to recognise
it, how many channels it has, which sample format it takes and which outputs feed your
speakers. The profiles are in [`config/hardware-profiles/`](../config/hardware-profiles/).

A **device policy** describes *your* DAC: the values from a profile plus your unit's
identity. It is the root-owned file `/etc/garage-audio/docker-device.json`, and it is the
only one the audio system obeys. Profiles just help you write it; they are not read during
playback.

> **Tested so far:** only the Behringer UMC1820 has been used on real hardware. Every other
> DAC is covered by tests with synthetic devices only. Start with your amplifier off or its
> volume at minimum, and check each output before you listen.

You often do not need a new profile. An ordinary stereo USB DAC works with
`generic-usb-stereo`; go straight to [Set up your DAC](#set-up-your-dac).

## Built-in profiles

See [hardware compatibility](hardware-compatibility.md) for USB ids, possible layouts and buying advice.

| Profile | Channels | Format | Outputs (left, right) | With subwoofer | Status |
|---|---|---|---|---|---|
| `behringer-umc1820` | 12 | `S24_3LE` | 3, 4 | 3, 4, 5 | verified |
| `focusrite-scarlett-2i2` | 2 | `S32_LE` | 1, 2 | none | community |
| `generic-usb-multichannel` | 8 (or 4, 6) | `S32_LE` | 1, 2 | 1, 2, 3 | generic |
| `generic-usb-stereo` | 2 | `S32_LE` | 1, 2 | none | generic |
| `minidsp-flex` | 4 | `S32_LE` | 1, 2 | 1, 2, 3 | community |
| `motu-ultralite-mk5` | 10 | `S24_3LE` | 1, 2 | 1, 2, 3 | community |

All use 48000 Hz. **verified** means used on the reference installation. **community** means
not tested by the maintainers, so confirm every value. **generic** is a fallback starting
point.

## How a profile is chosen

The most specific match wins:

| Order | What matches |
|---|---|
| 1 | An explicit choice, `--profile <ID>`. An unknown id is an error, never a fallback |
| 2 | USB vendor and product id (VID:PID). A profile can list several product ids for one model |
| 3 | USB vendor id plus the ALSA card name or pattern |
| 4 | ALSA card name or pattern alone |
| 5 | PipeWire node name pattern |
| 6 | Fallback: `generic-usb-multichannel` for more than 2 channels, otherwise `generic-usb-stereo` |

* A USB id that contradicts a profile rules that profile out, even if the card name fits.
  For example, `focusrite-scarlett-2i2` lists the product ids of the 2i2 generations, so a
  Scarlett 4i4 with its own product id gets a generic profile.
* The bootstrap script matches on USB ids and card name. PipeWire patterns are available
  through the Python function `hardware_profile.match_profile(pipewire_node=...)`; the script
  does not look up PipeWire nodes.
* A match only supplies defaults. The channels, format and rate must still equal a mode your
  DAC really offers, otherwise setup stops and lists the available modes.

## Set up your DAC

### 1. Inspect it

Plug it in, switch it on, and run this from the repository root. It needs no root, plays
nothing and changes nothing:

```sh
python3 scripts/bootstrap-container-audio.py --inspect
```

Shortened output for a stereo DAC:

```json
[{"card": 1, "alsa_card": "DAC", "vendor": "30be", "product": "0101",
  "serial": "AB-12", "usb_port": "1-2.3",
  "playback": {"0": [{"interface": 1, "altset": 1, "channels": 2,
                      "formats": ["S32_LE"], "rates": [44100, 48000, 96000]}]},
  "serial_usable": true, "profile": "generic-usb-stereo", "profile_status": "generic"}]
```

Each entry under `playback` is one mode ("alternate setting"). Many DACs have several; pick
one and use its channels, format and rate together. Prefer 48000 Hz: the audio pipeline runs
at that rate, other rates are resampled, and room measurement needs 48000.

An empty list `[]` means that Linux sees no USB sound card. Check power and cable.

### 2. Check your description

Without `--apply` this only checks. Use the values from step 1:

```sh
python3 scripts/bootstrap-container-audio.py --serial <SERIAL> \
  --vendor 30be --product 0101 --card-id DAC \
  --channels 2 --format S32_LE --rate 48000 --outputs 1,2
```

`--outputs` is `left,right` or `left,right,sub`, numbered from 1. Instead of `--outputs`,
`--sub-output` takes the profile's subwoofer layout. Anything you leave out comes from the
matched profile.

Success prints JSON with `"inspect_only": true`. If you see
`no playback alternate setting offers ...`, choose one of the modes listed in the message.

### 3. Write the policy

Repeat the same command as root with `--apply` and its release arguments. Follow
[install step 5](operations/install.md#5c-apply): it explains those arguments, the
udev rules that are written, and why other sound servers must release the DAC first.

The result is a version 2 policy like this one:

```json
{"version": 2,
 "identity": {"vendor": "30be", "product": "0101", "alsa_card": "DAC", "pcm": 0, "serial": "AB-12"},
 "capabilities": {"channels": 2, "format": "S32_LE", "samplerate": 48000},
 "device_uid": 1002, "device_gid": 1003, "outputs": [1, 2], "profile_id": "generic-usb-stereo"}
```

A UMC1820 set up with only `--serial <SERIAL>` gets a version 1 policy. Existing version 1
policies keep working and need no change.

Policy limits: 2 to 32 channels, 44100 to 192000 Hz, two to four outputs.

**Four outputs need a `layout`**, because four socket numbers do not say which ones drive
tweeters. Pass `--outputs` and `--layout` to the bootstrap script, in this order:

| `--layout` | Order of the four `--outputs` |
|---|---|
| `2.2` | main left, main right, sub 1, sub 2 |
| `bi-amp` | **tweeter** left, **tweeter** right, woofer left, woofer right |

The policy then has, for example, `"outputs": [1, 2, 3, 4], "layout": "bi-amp"`. Check the
wiring before you write it: a wrong layout can send bass to a tweeter and destroy it. What each
layout plays is in [audio configuration](audio-configuration.md).

## Changing the speaker layout

Follow this order whenever you change which speaker is on which output, for example from two
subwoofers (`2.2`) to separate tweeters and woofers (`bi-amp`). A filter set made for the old
wiring can send bass to a tweeter and destroy it.

1. **Stop the service** and switch the amplifier off:

   ```sh
   sudo systemctl stop garage-audio-network.service
   ```

2. **Rewire** the speakers and check every cable against the order in the table above.
3. **Run the bootstrap** with the new `--outputs` and `--layout`, first without `--apply` to
   check, then with it as in [step 3](#3-write-the-policy). Use a new `--receipt` directory. While
   the service is running, or if that cannot be ruled out, the script refuses to change the outputs,
   layout, format or device, and writes nothing.
4. **Start the service** with the amplifier still off or at minimum:

   ```sh
   sudo systemctl start garage-audio-network.service
   ```

   A saved configuration that does not fit the new policy is set aside. The old correction, trims
   and headroom are then no longer active.
5. **Apply a configuration** for the new layout ([audio configuration](audio-configuration.md)).
   With `bi-amp`, Play is refused until you apply one with a tweeter high-pass that suits your
   tweeters. [Set the tweeter floor](#set-the-tweeter-floor) first.
6. **Identify each driver**, then **press Play** at a low volume. Measure again before you use a correction.

With an agent, steps 5 and 6 are: **apply a layout, then identify each driver, then Play.**

1. `audio_layout_apply` applies the layout and outputs of the policy. With `bi-amp` it needs your
   `tweeter_highpass_hz`.
2. `speaker_identify` plays three short tones on one driver. Do this for every driver, with the
   amplifier low. If the wrong one sounds, switch the amplifier off and correct the cables.
3. Press Play only when every driver is right.

The [walkthrough](guides/agent-workflows.md#set-up-bi-amped-speakers) has the details.

If the policy file is changed in another way while the service is running, the worker stops playback
(`device_changed`) and refuses Play and measurements (`device_policy_changed`) until the service is
restarted. Do not rely on this instead of step 1: the speakers may already be wired differently.

### Set the tweeter floor

**The built-in floor of 800 Hz is low for many tweeters.** With `bi-amp`, set
`protection.tweeter_highpass_hz` in the root-owned
[tuning policy](operations/install.md#10b-tuning-policy) to the minimum crossover frequency your
tweeter is rated for. A configuration below it is then refused, whoever asks for it. No tool can change this file.

If you have no tuning policy yet, note that the shipped example sets `hardware_apply` and `measurement` to
`false`. Set both to `true` if agents may apply a layout and play the test tones.

## Serial number or USB port?

The policy must identify one physical DAC. Choose one way:

| | `--serial <SERIAL>` (preferred) | `--usb-port 1-2.3` (opt-in) |
|---|---|---|
| Identifies | The DAC itself | The USB socket it is plugged into |
| Move the DAC to another port | Keeps working | **Stops working** until you repeat the setup |
| Swap in another unit of the same model | Refused | **Accepted** if it is in that port |
| Use it when | `serial_usable` is `true` | The DAC has no usable serial, or two DACs report the same one |

A serial may have 1 to 64 letters, digits and `-` `_` `.` `:`. Quotes, spaces and wildcard
characters are refused because the serial is written into a udev rule.

For the port, use the `usb_port` value from `--inspect`. Adding, removing or moving a hub
also changes it.

If two attached DACs both fit the policy, the system refuses to choose and reports
`ambiguous audio device`. Two identical DACs with different serials are fine.

## Add a profile

Add one when a model needs its own defaults. Save it as
`config/hardware-profiles/example-dac-8.json`:

```json
{
  "schema": 1,
  "id": "example-dac-8",
  "name": "Example DAC 8",
  "status": "community",
  "match": {
    "vendor": "abcd",
    "product": "1234",
    "alsa_card": "DAC8",
    "alsa_card_pattern": "^DAC8(_[0-9]+)?$",
    "pipewire_node_pattern": "usb-Example_DAC_8",
    "pcm": 0
  },
  "playback": {
    "channels": 8,
    "format": "S32_LE",
    "rate": 48000,
    "supported_channels": [2, 8],
    "supported_formats": ["S32_LE", "S24_3LE"],
    "supported_rates": [44100, 48000, 96000]
  },
  "outputs": [1, 2],
  "sub_outputs": [1, 2, 3],
  "capture_optional": true,
  "notes": "Say what you tested and what you did not."
}
```

JSON has no comments, so here is what each field means:

| Field | Required | Meaning |
|---|---|---|
| `schema` | yes | Always `1` |
| `id` | yes | Unique; lower-case letters and digits in words joined by single dashes |
| `name` | yes | Name for people |
| `status` | yes | Use `community`. `generic` profiles are never matched automatically by device |
| `match` | yes | How to recognise the model. Every field in it is optional |
| `match.vendor`, `match.product` | no | USB ids, four lower-case hex digits. `product` needs `vendor` |
| `match.products` | no | Instead of `match.product`, for one model sold under several USB product ids: a non-empty list of ids, each four lower-case hex digits, without duplicates, for example `["8006", "8016"]`. Needs `vendor` and cannot be combined with `product`. Any id in the list matches; a device with another product id is ruled out |
| `match.alsa_card` | no | Exact ALSA card id |
| `match.alsa_card_pattern`, `match.pipewire_node_pattern` | no | Regular expressions; they match anywhere in the name unless you add `^` and `$` |
| `match.pcm` | no | ALSA playback device number, default `0` (the key under `playback` in `--inspect`) |
| `playback.channels`, `.format`, `.rate` | yes | The default mode. It must be one real mode of the DAC |
| `playback.supported_channels`, `.supported_formats`, `.supported_rates` | no | Other values the model offers, for reference. Each list must include the default |
| `outputs` | yes | At least two different output numbers, left then right, counted from 1 |
| `sub_outputs` | no | The same outputs followed by the subwoofer output |
| `capture_optional` | no | `true` (the default) if the DAC may have no inputs |
| `notes` | no | Free text |

Unknown or misspelled fields are errors. Do not put your serial number in a profile. Check
that the file loads:

```sh
python3 -c "from garage_audio.hardware_profile import load_profile; print(load_profile('example-dac-8'))"
```

Then run `--inspect` again: `profile` should show your new id. To contribute the profile,
also add its row to `EXPECTED` in `tests/hardware_profiles.py`; that test lists every
built-in profile and fails until you do.

### Sample formats

Write the ALSA name, as `--inspect` shows it. It is converted for CamillaDSP 4.1.3:

| ALSA name (profile and policy) | CamillaDSP 4.1.3 name | Meaning |
|---|---|---|
| `S16_LE` | `S16_LE` | 16-bit integer |
| `S24_3LE` | `S24_3_LE` | 24-bit integer packed in 3 bytes |
| `S24_LE` | `S24_4_LE` | 24-bit integer in 4 bytes |
| `S32_LE` | `S32_LE` | 32-bit integer |
| `FLOAT_LE` | `F32_LE` | 32-bit float |

Other formats, including DSD, are not supported.

## If you switch the DAC off overnight

If the DAC is off or unplugged when the audio service starts, the service waits in the state
`waiting_for_device`. It tries again after 5, 30, 60 and 120 seconds, then every 300 seconds,
without giving up. Switch the DAC on and it continues within 5 minutes, or at once with
`sudo systemctl restart garage-audio-network.service`.

This wait applies only while the service is starting. If you switch the DAC off while the
service is running, playback stops and does not resume by itself: switch the DAC on, restart
the service, then press Play. A DAC that is present but does not match the policy is an
error, not a wait. See
[troubleshooting](guides/troubleshooting.md) for the messages.
