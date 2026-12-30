# Hardware Compatibility & Buyer's Guide

For builders who are choosing a computer, a USB DAC, a microphone and amplifiers for a garage or workshop system. This page is the
front door: one matrix per part, with links to the detailed guides.

It does not replace the generated [hardware compatibility](hardware-compatibility.md) table, which lists the built-in DAC profiles and
their exact values. For what to look for in each part, with worked examples, read the [hardware buying guide](guides/hardware-buying-guide.md).

> **Status: only the Behringer UMC1820 has been used on real hardware**, for stereo playback on one reference system. Every other DAC,
> and subwoofers, bi-amp and microphone capture, are tested with synthetic devices only ([status](../README.md#status)). Product names
> on this page are examples of a class, not recommendations.

## Help fill in this matrix

**Before you buy, run the [offline checks](#verify-your-hardware-with-offline-checks).** They are free, need no audio hardware and take the
numbers from a data sheet. They can show a missing channel or an overloaded amplifier while it is still a line on a shopping list.

**After you try it, tell us.** One garage has verified one DAC. Your report, also of a failure, saves the next builder a
wrong purchase: [share what you verified](#share-what-you-verified).

## Contents

| You want to | Go to |
|---|---|
| Know what works today | [Compatibility at a glance](#compatibility-at-a-glance) |
| Choose the computer | [Linux hosts](#linux-hosts) |
| Choose the DAC and count outputs | [Multichannel USB DACs and audio interfaces](#multichannel-usb-dacs-and-audio-interfaces) |
| Measure the room | [Measurement microphones](#measurement-microphones) |
| Choose amplifiers and protect tweeters | [Amplifiers, speakers and protection hardware](#amplifiers-speakers-and-protection-hardware) |
| Check a parts list | [Verify your hardware with offline checks](#verify-your-hardware-with-offline-checks) |
| Report or contribute hardware | [Share what you verified](#share-what-you-verified) |
| Read further | [Related pages](#related-pages) |

## Compatibility at a glance

| Part | Works with the full Docker stack | Does not |
|---|---|---|
| **Host** | Linux on x86_64 (amd64) with systemd, root access and Docker with Compose | arm64, such as a Raspberry Pi; Windows; macOS |
| **Network** | A wired LAN port that accepts a second MAC address | Usually not Wi-Fi |
| **DAC** | One USB DAC that Linux ALSA can drive, with 2 to 32 channels. Only the UMC1820 is verified | Two DACs together; a DAC that needs a vendor driver |
| **Layouts** | `2.0`, `2.1`, `2.2` and `bi-amp`, with at most four outputs. Only `2.0` has played on real hardware | Bi-amp with a sub, three-way active, separate zones on one DAC |
| **Microphone** | Optional. USB with calibration files, or XLR on an interface input. Not verified on real hardware | A phone |
| **Amplifiers, speakers** | Any that suit each other. The software cannot see them | |

## Linux hosts

**The full stack runs on amd64/x86_64 only.** The images contain CamillaDSP and an ALSA library for that architecture, and nothing in the
repository supports another one ([amd64 only](operations/porting.md#amd64-only)). Nobody has reported an installation on a second host
yet, so expect a [porting job](operations/porting.md) also on x86_64.

| Host | Architecture | Full stack | RAM, general guidance | Storage | Fan and dust |
|---|---|---|---|---|---|
| **Intel N100 class mini-PC** | x86_64 | Architecture fits; not verified | 8 GB is comfortable, 16 GB if it does other jobs too | SSD, often built in | Often available without a fan. Give it free air |
| **Other x86_64 mini-PC**, new or used | x86_64 | Architecture fits; not verified | 8 GB or more | SSD. Replace a spinning disk | Many have a small fan: put it outside the dust, or behind a filter that you clean |
| **Repurposed laptop** | x86_64, if it is not an Arm model | Architecture fits; not verified | 8 GB or more | SSD | The fan pulls in sawdust. Check that it has wired LAN and does not sleep with the lid closed. Do not keep a swollen or worn battery |
| **Old desktop** | x86_64, if 64-bit | Architecture fits; not verified | 8 GB or more | SSD | Several fans and more idle draw. Best in a clean room next door |
| **Raspberry Pi 4 or 5** | arm64 | **No** | Not applicable | SSD instead of an SD card, for any permanent job | Needs a proper power supply and a case |

**The project has no benchmark for a minimum CPU or RAM.** The RAM column is ordinary advice for a small Docker host. For the disk, the
[install prerequisites](operations/install.md#0-prerequisites) name the space that a build needs. An SD card wears out from
constant writing and suffers when the power is cut, which happens in a garage.

### What a Raspberry Pi can do

A Pi **cannot** run the full Docker stack. It is still useful in two roles:

- **Run the offline planners** from a checkout, with Python 3.13 or newer.
- **Be a separate player** in another room that Music Assistant groups with the garage. Garage Audio's DSP and limiter do not
  protect the speakers on that player.

### USB, ALSA and network

| Topic | What to look for | Why |
|---|---|---|
| **USB port** | One port for the DAC alone, directly on the computer. No hub | A hub adds a power supply, a connector and a shared bus that can fail. Adding, removing or moving one also changes the port path |
| **USB 2 or USB 3** | Either should work. Most audio interfaces are USB 2 devices | A USB 3 port does not make them better. If you get dropouts, try another port, if possible on another controller |
| **Identity** | A usable, unique serial number. Without one, **keep the DAC in the same port** | The device policy names one physical DAC by [serial number or USB port](hardware-profiles.md#serial-number-or-usb-port) |
| **ALSA** | The DAC appears in `aplay -l`, and its inputs in `arecord -l` | This shows that Linux has a driver for it. It does not prove that the mode you need exists |
| **Wired LAN** | Switch and DHCP server accept a second MAC address on the port | The stack has its own address on your network ([parent interface](operations/porting.md#parent_interface-validate_interface)). Managed switches may block this |
| **Climate** | An operating range on the data sheet that covers your winter and summer | Many consumer devices stop at 0 °C and 35 or 40 °C. Do not switch on anything with condensation on it |

`aplay` and `arecord` come with the package `alsa-utils` on many distributions. `garage-audio doctor` looks for sound devices too. To see the
exact channels, formats and rates, use [`--inspect`](hardware-profiles.md#1-inspect-it): it plays nothing and changes nothing.

### Why the audio service does not restart itself

The service that owns the audio containers ships with [`Restart=no`](../config/system/garage-audio-network.service). **This is a safety
feature, not an oversight.** It stops for good when something needs a person, for example when the DAC is not the one in the policy. A
blind restart would open the DAC again and again in a state that somebody must look at first, with the amplifier perhaps still on.

Only exit status 75, a temporary failure before anything started, is tried again, and only a few times
([terminal stops](guides/safety-invariants.md#terminal-stops)). Do not "fix" it with `Restart=always`:
[why](audio-recovery.md#why-systemd-restart-is-not-the-safety-net).

This is also why the port and the serial number matter when you buy. **With a stable identity, the service finds the same DAC after every
boot.** If the identity changes, music stays off until you have looked.

## Multichannel USB DACs and audio interfaces

### What makes a DAC work

| Need | Details |
|---|---|
| **Class-compliant USB audio** (UAC2, for most multichannel devices) | It has to work with Linux ALSA without a vendor driver. "Works with an iPad without a driver" is a good sign, but no proof |
| **No lock-in to Windows or macOS software** | Routing, clock and output level must be adjustable on the device, or stay as set. A DAC that needs a vendor's app at every start is a bad choice |
| **A 48000 Hz mode with all the channels you need** | The pipeline runs at 48000 Hz, and room measurement needs it |
| **A supported sample format** in that mode | `S16_LE`, `S24_3LE`, `S24_LE`, `S32_LE` or `FLOAT_LE` ([formats](hardware-profiles.md#sample-formats)) |
| **Separate playback channels on one device** | A headphone socket that repeats outputs 1 and 2 does not count. The system opens exactly one DAC |
| **Balanced TRS or XLR outputs** for long cables | They reject hum on long garage runs, if the amplifier input is balanced too. Good practice, not a requirement of the software |
| **A level that you can turn down by hand** | An output knob on the DAC, or an amplifier volume that you can reach. You need it for the first power-on |

**You do not need 96 kHz.** A device policy accepts 44100 to 192000 Hz, but the pipeline runs at 48000 Hz and other rates are only resampled.
Room measurement does not work at 96000 Hz, and some interfaces offer fewer channels there. Choose the 48000 Hz mode.

### Which size to buy

| Outputs | Good for | On the Docker stack |
|---|---|---|
| **2** | Stereo. A powered sub can only share the signal, without its own channel | `2.0` |
| **4** | Stereo with one or two subs, or active 2-way without a sub | `2.0`, `2.1`, `2.2`, `bi-amp` |
| **6 or 8** | Bi-amp with subs, or several zones | The same layouts, with up to four outputs. More needs a CamillaDSP configuration of your own |
| **More than 8** | Interfaces that also have digital outputs | As above. A USB channel is not always a socket on the back: check the manual |

### Channel budget

Count one DAC output and one amplifier channel for each driver that gets its own signal. A powered sub brings its own amplifier.

| System | Outputs | Signals | Smallest usual DAC | Docker stack layout |
|---|---|---|---|---|
| **2.0** stereo | 2 | Left, right | 2 channels | `2.0` |
| **2.1** | 3 | Left, right, sub | 4 channels | `2.1` |
| **2.2** | 4 | Left, right, sub 1, sub 2 | 4 channels | `2.2` |
| **Active 2-way** (bi-amp) | 4 | HF left, HF right, LF left, LF right | 4 channels | `bi-amp` |
| **Active 2-way and one sub** | 5 | LF left, HF left, LF right, HF right, sub | 6 or 8 channels | **None** |
| **Active 2-way and two subs** | 6 | The same, sub 1, sub 2 | 6 or 8 channels | **None** |
| **Two stereo zones** | 4 | Left and right for each zone | 4 channels | **None** |
| **Three stereo zones** | 6 | Left and right for each zone | 6 or 8 channels | **None** |
| **Two stereo zones, one sub each** | 6 | Left, right and sub for each zone | 6 or 8 channels | **None** |

**"None" means that you run a CamillaDSP configuration of your own.** Nothing then enforces the tweeter high-pass and the limiter for you.
The four outputs of a layout always play the same music, so `2.2` is no substitute for two zones
([not supported](recipes/README.md#not-supported)).

> **The table lists signals, not a wiring order.** For `bi-amp`, the device policy expects tweeter left, tweeter right, woofer left, woofer
> right. The channel planner lists the woofers first. A wrong order can send bass to a tweeter and destroy it, so compare
> [by role](hardware-profiles.md#3-write-the-policy), never by position.

If you may add a sub later, buy four channels now.

### Built-in profiles

A profile supplies starting values for a model. It does not prove that the model works.

| Profile | Channels | Status | What that means |
|---|---|---|---|
| `behringer-umc1820` | 12 | **verified** | Used on the reference system, in stereo. Subs and four-output layouts are not verified |
| `focusrite-scarlett-2i2` | 2 | community | Not tested by the maintainers |
| `minidsp-flex` | 4 | community | Not tested by the maintainers. It has a DSP of its own after USB: do not apply crossover or EQ twice |
| `motu-ultralite-mk5` | 10 | community | Not tested by the maintainers |
| `generic-usb-stereo` | 2 | generic | A fallback. It says nothing about your model |
| `generic-usb-multichannel` | 8 (or 4, 6) | generic | A fallback. Confirm channels, format and wiring |

USB ids, formats and default outputs are in the [generated table](hardware-compatibility.md#built-in-profiles). For models without a profile,
see the [DAC matrix](guides/dac-and-mic-compatibility.md#compatibility-matrix). **Buy from a shop that takes returns, and inspect the DAC on the
first day.**

## Measurement microphones

You need a microphone to measure, not to listen. Do not build an EQ without one.

| | USB measurement microphone | XLR measurement microphone |
|---|---|---|
| **Example** | UMIK-1 class | Omnidirectional condenser on an interface input |
| **Also needs** | A stand and a USB extension | A stand, an XLR cable and a preamp with phantom power |
| **Calibration** | Files for its own serial number. Without one for the angle in use, sweeps are refused | Its own file, if it has one. Without it the result is uncorrected |
| **Clock** | Its own: good for levels and EQ, not for fine delays | That of the interface, if this is also the DAC |
| **Choose it if** | You want the short way to a room curve | Your interface has a free microphone input |

**Phantom power:** turn the input gain and the amplifier down first, and switch it on only for the microphone. Switch off any direct monitoring that
sends the microphone to the speakers. The DSP limits do not see that feedback path.
[The safe order](guides/dac-and-mic-compatibility.md#xlr-microphone-the-order-matters).

### Which calibration file: 0° or 90°

A calibration file is a `.txt` table of frequency and correction in dB. The microphone is omnidirectional, but its treble still depends on
the angle, so many makers supply two files.

| File | Point the microphone | Use it for |
|---|---|---|
| **90°** | Straight up, at the ceiling | **Room sweeps** at the listening position, with several speakers. The project's default |
| **0°** (on-axis) | At the speaker | One speaker at a time, such as a check of a crossover or a driver up close |

The file and the direction must match. **The wrong file gives a wrong treble curve**, and an EQ built on it is wrong too. Install both, and keep
them out of public reports: file name and content often contain the serial number.

Sweeps play at -12 dBFS or lower, and no setting raises that. If the microphone hears too little, raise its gain or move it closer.

More: [USB microphone workflow](ops-mcp-measurement.md#umik-style-workflow-usb-calibrated-mic), [measurement QA](measurement-qa.md) and
the [calibration and sweep guide](guides/measurement-mic-calibration-and-sweep-guide.md#0-or-90).

## Amplifiers, speakers and protection hardware

> **Safety first.**
>
> - **Never lift the safety earth**: no "cheater" plug, no cut or taped pin, not even to test for hum.
> - **Work on mains wiring is for a licensed electrician.** Never fit a larger breaker, and never bypass a GFCI or RCD.
> - **Switch amplifiers on last and off first**, with the volume down.

### Class D or class AB in a garage

These are tendencies. The data sheet of your amplifier decides.

| | Class D | Class AB |
|---|---|---|
| **Efficiency** | High, also at normal levels | Low at normal levels |
| **Heat in summer** | Little. Often works without a fan | A lot. Needs free air, or a fan with a filter |
| **Idle draw** | Often low, but it varies by model | Usually higher, because of the bias current |
| **Cold** | Less warmth of its own, so check for condensation | Its warmth helps only after power-on. Check for condensation too |
| **Dust** | Easier to house, because it needs less air | Open heatsinks and fans collect sawdust |

For an unconditioned garage, class D is usually the easier start. A class AB amplifier that you already own is fine if it gets enough air. For both, look
for **protection against overheating, short circuit and direct current**. Treat thermal protection as a last resort: if it trips on a
hot day, fix the ventilation. Check a cabinet with the [rack thermal advisor](rack-thermal-advisor.md).

### How many amplifier channels

| Amplifier | Fits | Look for |
|---|---|---|
| **2 channels** | 2.0, or 2.1 with a powered sub | A volume knob that you can reach |
| **4 channels** | Active 2-way, or 2.0 and two passive subs | The same gain on all channels, and power per channel with all channels driven |
| **6 channels** | Active 2-way with two passive subs, or three stereo zones | The same, and enough air. The Docker stack still feeds at most four signals |

Compare the **minimum load** with the real impedance: an "8 ohm" speaker can dip to about 6.4 ohm, and two of them in parallel are a 4 ohm load.
Check the **input sensitivity** too, because a studio interface can drive a consumer amplifier into clipping. More:
[amplifier matching](amp-matching.md) and [gain staging](gain-staging.md).

### Low impedance or a 70 V line

| | Low impedance (4 to 8 ohm) | 70 V or 100 V line |
|---|---|---|
| **Best for** | One or two pairs of speakers, music, short runs | Many speakers, long runs, background music |
| **Needs** | An amplifier channel that can take the load | An amplifier with such an output, and a transformer at every speaker |
| **Limit** | Cable loss, and the minimum load of the amplifier | The sum of all taps, with some power in reserve |
| **Bass** | Up to the speaker | Transformers saturate at low frequencies, so a high-pass is mandatory |

**Never connect a plain 8 ohm speaker to a 70 V line.** Such a line can also give a shock: switch the amplifier off before you touch it, and
follow the local wiring rules. Compare both with numbers in the
[70 V or low impedance guide](guides/constant-voltage-70v-vs-low-impedance-guide.md).

### Bare tweeters: a capacitor and a high-pass

In an active 2-way system the tweeter is connected directly to an amplifier. A thump, a wrong cable or a wrong setting can destroy it in a moment.
**Both protections are mandatory:**

| Protection | Rule | What it covers |
|---|---|---|
| **Capacitor in series with every tweeter** | A **non-polarized film** type, such as polypropylene. Never a polarized electrolytic. Rated for at least twice the peak voltage of the amplifier | Direct current and low frequencies, also from faults after the DSP. The software cannot check that it is there |
| **High-pass in the DSP** | **At least 800 Hz.** The Docker stack refuses to play `bi-amp` without one | Normal playback |

**800 Hz is the lowest corner that the code accepts, not a recommendation. Many tweeters need much more.** Take the lowest crossover from the
data sheet, and make it the [tweeter floor](hardware-profiles.md#set-the-tweeter-floor) of your policy before you apply a layout.

For the capacitor, *C* = 1000000 / (2 x pi x *R* x *f*), in microfarads. Two octaves below a crossover of 2400 Hz, for example, *f* is 600 Hz, which gives about
33 microfarads for 8 ohm and 66 for 4 ohm. A real tweeter's impedance varies, so ask the maker if in doubt:
[size the capacitor](guides/hardware-wiring-and-safety.md#size-the-capacitor).

**A ported sub needs a subsonic high-pass.** Below the tuning of the port, nothing holds the cone. The Docker stack does not know that a box has a
port, so write down its tuning and use the [limiter advisor](limiter-advisor.md).

Before the first power-up, go through the [pre-power-on checklist](guides/hardware-wiring-and-safety.md#pre-power-on-checklist).

## Verify your hardware with offline checks

You need a checkout, Python 3.13 or newer and a shell such as bash, but no audio hardware. Run this once in the root of the checkout:

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }
```

The checks in this table read and calculate only. They play nothing, buy nothing and apply nothing. The tools are read-only tools of the
[ops MCP server](ops-mcp.md#tools), for an agent.

| Question | Command | Ops MCP tool |
|---|---|---|
| Is this Linux host ready? | `garage-audio doctor --phase preinstall` | None |
| Do DAC, amplifiers, speakers and cables fit together? | `garage-audio bom chain` | `bom_check_compatibility` |
| Does the DAC overdrive the amplifier? | `garage-audio gain-staging analyze` | `gain_staging_analyze` |
| Are there enough outputs, and what plays where? | `garage-audio gain-staging matrix` | `dac_channel_matrix` |
| Is the calibration file complete, and for the right angle? | `garage-audio mic-check calibration` | `mic_calibration_audit` |
| Is a sweep clean? | `garage-audio mic-check sweep` | `sweep_quality_audit` |
| May the equipment run in this climate? | `garage-audio environment evaluate` | `environment_endurance_assess` |
| Which limiter and high-pass does a driver need? | `garage-audio limiter design` | `limiter_design` |
| Does a CamillaDSP configuration protect the speakers? | `garage-audio lint-dsp check` | `dsp_lint_check` |

### Before you buy

An active 2-way system on a 4-channel DAC. Replace the values with those from your data sheets:

```sh
garage-audio bom chain - <<'JSON'
{"topology": "biamp", "distance_m": 3, "f_protect_hz": 600,
 "dac": {"channels": 4, "output_type": "balanced", "max_output_vrms": 4.9, "sample_rate_hz": 48000},
 "amps": [{"name": "4-channel amp", "channels": 4, "rated_watts_8ohm": 60, "rated_watts_4ohm": 100,
           "min_load_ohm": 4, "input_sensitivity_vrms": 1.4, "input_type": "balanced"}],
 "speakers": [
   {"name": "woofer left", "role": "woofer", "nominal_ohm": 8, "rms_watts": 80, "sensitivity_db_1w1m": 88},
   {"name": "woofer right", "role": "woofer", "nominal_ohm": 8, "rms_watts": 80, "sensitivity_db_1w1m": 88},
   {"name": "tweeter left", "role": "tweeter", "nominal_ohm": 8, "rms_watts": 40, "sensitivity_db_1w1m": 91},
   {"name": "tweeter right", "role": "tweeter", "nominal_ohm": 8, "rms_watts": 40, "sensitivity_db_1w1m": 91}],
 "cables": {"interconnect_length_m": 8, "interconnect_type": "balanced", "speaker_run_m": 4, "speaker_awg": 14},
 "bringup_accessories": {"gfci_circuit": true}}
JSON
```

It says `Compatible: yes`, but the status is `WARN`: no tweeter capacitor is stated, and it asks for about 33.2 uF. **`Compatible` does not mean safe to
switch on.** Read the warnings.

The same parts, one question at a time:

```sh
garage-audio gain-staging analyze --dac-preset studio_interface_16dbu --amp-sensitivity 1.4
garage-audio gain-staging matrix --topology biamp_2way --dac-channels 4
garage-audio limiter design --driver-preset compression_tweeter_1in --tweeter-hpf-hz 2500 --amp-power 60 --amp-gain-db 26
echo '{"ambient_temp_c": 36, "relative_humidity_pct": 60, "amp_max_ambient_c": 40, "dust_class": "woodshop",
  "equipment_ip_rating": "IP20", "has_fan_or_filter": true, "ventilation_clearance_cm": 15}' \
  | garage-audio environment evaluate -
```

The first finds that the DAC is 10.86 dB too hot for this amplifier. The last warns about sawdust and asks for an inspection every 14 days.

### When the parts arrive

With the amplifier **off**, on the audio host:

```sh
garage-audio doctor --phase preinstall
aplay -l
arecord -l
python3 scripts/bootstrap-container-audio.py --inspect
```

Look for one mode with enough channels, 48000 Hz and a supported format, all together. Then check the microphone file and your own DSP
configuration, if you have one. Here `<graph.json>` is a CamillaDSP configuration as JSON, and `tweeter` the label of the tweeter output:

```text
garage-audio mic-check calibration --file mic-90deg.txt --expected-orientation 90deg
garage-audio lint-dsp check <graph.json> --speaker-mode biamp --tweeter-channel tweeter --tweeter-hpf-floor 2500
```

**A check that passes is not an approval.** It says that your numbers fit together, not that they are right. More examples:
[check the list before you order](guides/hardware-buying-guide.md#check-the-list-before-you-order).

## Share what you verified

This project gets more useful with every garage that reports back. You do not have to write code, and **"it stopped at step 5" is as valuable as "it
works"**.

1. **Check.** Run the [offline checks](#verify-your-hardware-with-offline-checks), and `--inspect` with the DAC attached.
2. **Note** the DAC model, the profile id, channels, format, rate and layout, and the last step that you reached. Say what you heard on real
   speakers and what you only calculated.
3. **Redact.** See the box below.
4. **Report.** On GitHub, open a new issue and choose **Install or hardware report** ([the form](../.github/ISSUE_TEMPLATE/install_report.yml)).
5. **Contribute a profile**, if you like: a pull request that [adds a profile](hardware-profiles.md#add-a-profile) for your model, with the
   status `community`. Write in its `notes` what you tested and what you did not. Read [CONTRIBUTING.md](../CONTRIBUTING.md) first.

> **Remove serial numbers, MAC addresses, IP addresses, host names, user names and tokens before you post.** The output of `--inspect` and your device
> policy both contain the serial number of your DAC. A model name and the USB `vendor:product` id are fine.

Hosts, amplifiers and microphones count too. If sound started by itself or was louder than expected, say so in the form: that is a
safety problem. Report security problems [privately](../SECURITY.md#reporting-a-vulnerability), not as an issue.

## Related pages

| Page | For |
|---|---|
| [Hardware buying guide](guides/hardware-buying-guide.md) | What to buy and what to avoid, part by part |
| [Hardware compatibility](hardware-compatibility.md) | The generated table of built-in DAC profiles |
| [Hardware profiles](hardware-profiles.md) | Set up your DAC, or add a profile |
| [DAC and microphone compatibility](guides/dac-and-mic-compatibility.md) | More models, microphones and the device policy |
| [Hardware blueprints](guides/hardware-setups.md) | Complete example systems with signal flow |
| [Hardware wiring and safety](guides/hardware-wiring-and-safety.md) | When the parts have arrived |
| [Active bi-amp guide](guides/active-biamp-guide.md) | Crossover, capacitor and first power-on |
| [Recipes](recipes/README.md) | One page per supported speaker layout |
| [Safety invariants](guides/safety-invariants.md) | Every limit, and where the code enforces it |
| [Porting](operations/porting.md) and [install](operations/install.md) | The full stack on your own host |
