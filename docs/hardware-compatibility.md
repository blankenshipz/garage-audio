# Hardware compatibility

What is known about each USB audio interface (DAC) that has a built-in profile, and what to check
before you buy one. To set up a DAC you already have, go to
[hardware profiles](hardware-profiles.md).

> **Only the Behringer UMC1820 has been used on real hardware.** Everything else on this page is
> tested with synthetic devices only. A row in the table is not a promise that the DAC works.

## Built-in profiles

This table is generated from the files in
[`config/hardware-profiles/`](../config/hardware-profiles/). Do not edit it by hand: change the
profile, then run `python3 scripts/gen-hardware-compat.py --write`.

<!-- BEGIN GENERATED: profiles -->
| Name | Profile id | Status | USB id | Channels | Format | Rate (Hz) | Default outputs | With subwoofer | Layouts the channel count allows | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Behringer UMC1820 | `behringer-umc1820` | verified | `1397:0514` | 12 | `S24_3LE` | 48000 | 3, 4 | 3, 4, 5 | 2.0, 2.1, 2.2, bi-amp | Reference interface. Main speakers on OUT3/4, optional powered subwoofer on OUT5. |
| Focusrite Scarlett 2i2 | `focusrite-scarlett-2i2` | community | `1235:*` | 2 | `S32_LE` | 48000 | 1, 2 | none | 2.0 | Not tested by the maintainers. Matches the USB product ids of the 2i2 generations, or a card name that contains 2i2. A card named only Scarlett, without a product id, gets a generic profile. |
| Generic multichannel USB DAC | `generic-usb-multichannel` | generic | any | 8 (or 4, 6) | `S32_LE` | 48000 | 1, 2 | 1, 2, 3 | 2.0, 2.1, 2.2, bi-amp | Fallback for USB DACs with 4, 6 or 8 channels. Confirm the channel count, format and output wiring against the device. |
| Generic stereo USB DAC | `generic-usb-stereo` | generic | any | 2 | `S32_LE` | 48000 | 1, 2 | none | 2.0 | Fallback for ordinary two-channel USB DACs (Schiit, Topping, JDS Labs, SMSL, Apple USB-C). Confirm the format against the device's USB descriptor. |
| miniDSP Flex | `minidsp-flex` | community | `2752:*` | 4 | `S32_LE` | 48000 | 1, 2 | 1, 2, 3 | 2.0, 2.1, 2.2, bi-amp | Not tested by the maintainers. Matches a card name Flex or miniDSPFlex; other miniDSP devices, such as a UMIK-1 or a 2x4 HD, do not match. The Flex applies its own DSP and output routing after USB; confirm which USB channels it uses. |
| MOTU UltraLite-mk5 | `motu-ultralite-mk5` | community | `07fd:000b` | 10 | `S24_3LE` | 48000 | 1, 2 | 1, 2, 3 | 2.0, 2.1, 2.2, bi-amp | Not tested by the maintainers. Confirm the channel count, format and output wiring before use. |
<!-- END GENERATED: profiles -->

How to read it:

* **USB id** is `vendor:product`. `*` means that the profile leaves the product id open, and `any`
  that it is a fallback which is not tied to a model. The id names a model, not your unit.
* **Channels**, **Format** and **Rate** are the profile's defaults. Your DAC must really offer that
  combination; [`--inspect`](hardware-profiles.md#1-inspect-it) shows what it offers.
* **Default outputs** are left, right. **With subwoofer** adds the subwoofer output. Both are
  numbered from 1.
* **Layouts the channel count allows** is arithmetic, not a test result. `2.0` needs two outputs,
  `2.1` three, and `2.2` and `bi-amp` four each. A layout is listed if the default channel count is
  at least that number. If your DAC runs in a mode with fewer channels, fewer layouts fit. A USB
  channel is also not always a socket on the back: check the DAC's manual.
* Profiles have no default outputs for `2.2` and `bi-amp`. You name all four outputs and the layout
  yourself, [in a fixed order](hardware-profiles.md#3-write-the-policy).

> **Bi-amp can destroy tweeters if it is wired wrongly.** It always needs a tweeter high-pass at or
> above the floor in the root-owned tuning policy. Set that
> [tweeter floor](hardware-profiles.md#set-the-tweeter-floor) for your tweeters first.

## What each status means

| Status | Meaning |
|---|---|
| `verified` | The interface was used on the reference installation. This does not cover every layout or feature: the [README](../README.md) lists what is still unverified on real hardware, including subwoofers and the four-output layouts |
| `community` | Not tested by the maintainers. Confirm every value against your DAC |
| `generic` | A fallback starting point for DACs without a profile of their own. It says nothing about a particular model |

A DAC that is not in the table may still work: a device policy can describe a USB DAC with 2 to 32
output channels, a rate from 44100 to 192000 Hz and a
[supported sample format](hardware-profiles.md#sample-formats).

## What else you need

| Piece | Requirement | Details |
|---|---|---|
| Host | Linux x86_64 with systemd, root access and Docker with Compose. arm64, such as a Raspberry Pi, is not supported | [Install prerequisites](operations/install.md#0-prerequisites), [amd64 only](operations/porting.md#amd64-only) |
| Network | A wired LAN port that accepts a second MAC address and gives it its own DHCP lease. The phone running Spotify must be on the same network | [Parent interface](operations/porting.md#parent_interface-validate_interface) |
| Amplification | An amplifier or powered speaker for each output you use, with a volume or mute control you can reach | [Planning your own system](guides/building-your-own-system.md) |
| Microphone (optional) | Only for room measurement: a USB calibrated microphone with its 0° and 90° calibration files, or an analogue microphone on an interface input. Measurement also needs the DAC to run at 48000 Hz | [Measurement microphones](ops-mcp-measurement.md#umik-style-workflow-usb-calibrated-mic) |

## What to look for when buying

* **Class-compliant USB audio.** The DAC should work on Linux without a vendor driver. "Works with
  iPad without a driver" is a good sign, but not proof for Linux.
* **Enough outputs for the layout you want.** Two for `2.0`, three for `2.1`, four for `2.2` or
  `bi-amp`. They must be separate playback channels over USB. A headphone socket that repeats
  outputs 1 and 2 does not count. All outputs must be on one DAC: the system opens exactly one.
* **A 48000 Hz mode** in a supported sample format, with all the channels you need in that mode.
  Some interfaces offer fewer channels at higher rates.
* **A stable, unique serial number, or a USB port you can keep.** The serial is the better way to
  identify your DAC. Without a usable one, you can tie the setup to
  [a fixed USB port](hardware-profiles.md#serial-number-or-usb-port).
* **Line outputs that suit your amplifiers**, in level and connector.
* **DC-coupled outputs are not needed.** They matter for modular synthesizers, not for loudspeakers.

If you can, buy from a shop that takes returns, and run
[`--inspect`](hardware-profiles.md#1-inspect-it) on the first day. It plays nothing and changes
nothing.

## Report a result

Reports are welcome, also when it did not work. On GitHub, open a new issue and choose **Install or
hardware report** ([the form](../.github/ISSUE_TEMPLATE/install_report.yml)). Say which DAC model
you have, which profile id you used, the channels, format and rate, the layout, and the last step
you reached.

> **Do not post serial numbers.** The output of `--inspect` and your device policy both contain your
> DAC's serial number. Remove it before you paste anything, together with MAC and IP addresses, host
> names, user names and tokens. A model name and the `vendor:product` id are fine to post.

To contribute a profile, see [add a profile](hardware-profiles.md#add-a-profile). A new profile uses
the status `community`.
