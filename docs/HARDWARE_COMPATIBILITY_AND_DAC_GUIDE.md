# Hardware compatibility and DAC guide

For anyone with a shopping cart and a question: **will this DAC, amplifier and microphone work together?** Pick your speaker layout, check
the parts list on any computer in seconds, then follow the bring-up checklist when the box arrives.

> **Status:** only the Behringer UMC1820 has been used on real hardware, for stereo playback on one reference system. Other DACs,
> subwoofers, bi-amp and microphone capture are tested with synthetic devices only ([status](../README.md#status)). The kit on this page
> checks what you write down. It cannot see your hardware.

## Contents

- [Zero-hardware 10-second verification quickstart](#zero-hardware-10-second-verification-quickstart)
- [Topology-to-hardware matrix](#topology-to-hardware-matrix)
- [ALSA and UAC2 bring-up checklist](#alsa-and-uac2-bring-up-checklist)
- [Hard safety guardrails](#hard-safety-guardrails)
- [Drive it from an AI agent](#drive-it-from-an-ai-agent)
- [Help the next builder](#help-the-next-builder)

## Zero-hardware 10-second verification quickstart

You need a checkout and Python, and nothing else: no DAC, no Docker, no packages to install. From the repository root:

```sh
python3 examples/dac-mic-verify-kit/verify_hardware_profile.py --all
```

It checks six sample rigs and ends with `Result: 6 safe, 0 refused`. It plays nothing and changes nothing.

```sh
# The sample rigs, including two that must be refused
python3 examples/dac-mic-verify-kit/verify_hardware_profile.py --list

# One rig, and the same as JSON for a script or an agent
python3 examples/dac-mic-verify-kit/verify_hardware_profile.py --rig two_car_garage_2_1_sealed_sub
python3 examples/dac-mic-verify-kit/verify_hardware_profile.py --rig two_car_garage_2_1_sealed_sub --json

# A starter CamillaDSP configuration; the report goes to the standard error, so the file stays clean
python3 examples/dac-mic-verify-kit/verify_hardware_profile.py --rig active_biamp_4ch_pa_horns --emit-starter-yaml > starter.yml
```

### Check your shopping cart before you buy

1. Copy the rig that is closest to yours from [`sample_rigs.json`](../examples/dac-mic-verify-kit/sample_rigs.json) into a file of your own.
2. Replace the values with those from the data sheets: DAC output channels, sample rates, output voltage, amplifier input voltage, port tuning.
3. Check it:

   ```sh
   python3 examples/dac-mic-verify-kit/verify_hardware_profile.py --rig-file my-rig.json
   ```

A file holds one rig object, or several as `{"rigs": [...]}`.

| Result | Exit status | Meaning |
|---|---|---|
| `PASS` | 0 | The parts fit together on paper |
| `WARN` | 0 | Usable, but read the advice |
| `REFUSED` | 2 | A part is missing or a limit is broken. Unreadable input gives 2 as well |

Two warnings are worth knowing before you order:

- **`MIC_CALIBRATION_FILE_MISSING_WARN`**: the microphone has no calibration file. Music works, but do not trust an EQ made with it.
- **`HOT_DAC_GAIN_TRIM_WARN`**: the DAC can give more voltage than the amplifier input takes. The kit works out a trim that only cuts,
  `20 * log10(amp / DAC)` dB. For 4 Vrms into 0.775 Vrms that is about -14.26 dB, and the starter configuration already contains it.

`--bypass-channel-check`, `--bypass-safety-bounds` and `--disable-limiter` exist only to be refused.

**The starter configuration is a starting point, not a tuned system.** It passes the [DSP linter](dsp-linter.md) with no violations and no
warnings, but the device names are placeholders, and the crossover must suit your own drivers.

## Topology-to-hardware matrix

| Layout | Name in the kit | DAC outputs needed | DAC class to look for | Amplifier channels |
|---|---|---|---|---|
| **2.0 stereo** | `stereo_2_0` | 2 | 2-channel UAC2 DAC | 2 |
| **2.1, one sub** | `stereo_2_1` | 3 | 4-channel UAC2 interface | 2, plus a powered sub or a third channel |
| **2.2, two subs** | `dual_sub_2_2` | 4 | 4 or 8-channel UAC2 interface | 2, plus two powered subs or two more channels |
| **4-channel active bi-amp** | `active_biamp_4ch` | 4 | 4 or 8-channel UAC2 interface | 4, one for each driver |

Count **separate playback channels**. A headphone socket that repeats outputs 1 and 2 is not an extra pair. Bi-amp with subs needs six
outputs, and a CamillaDSP configuration of your own: the Docker stack routes up to four.

### What to look for in a USB DAC

- **USB Audio Class 2 (UAC2), class-compliant.** Linux then needs no vendor driver.
- **48000 Hz with all your channels at once.** Some interfaces drop channels at higher rates. The pipeline runs at 48000 Hz.
- **Settings that survive a power cycle** without the maker's desktop app.
- **Balanced outputs** for long cable runs, if the amplifier has balanced inputs too.
- **An output voltage your amplifier can take.** Pro interfaces can be much hotter than a consumer amplifier expects.
- **A usable serial number**, or a USB port that you never change.

### Measurement microphones

| | USB, calibrated | XLR with phantom power |
|---|---|---|
| **Also needs** | A stand and a USB extension | An interface input with 48 V, an XLR cable and a stand |
| **Calibration** | A file for its own serial number | Its own file, if the maker supplies one |
| **Clock** | Its own, so it drifts against the DAC | Shared, if the interface is also the DAC |
| **Good for** | Room curves and EQ, with little setup | The same, plus delay and phase work |

Turn the amplifier and the input gain down before you switch phantom power on.
[The safe order](guides/dac-and-mic-compatibility.md#xlr-microphone-the-order-matters).

### Linux host

| Host | Full Garage Audio stack | CamillaDSP on its own | Guidance |
|---|---|---|---|
| **x86_64 mini-PC** | The architecture fits | Yes | 8 GB RAM and an SSD are comfortable |
| **Used x86_64 laptop or desktop** | The architecture fits | Yes | Keep the fan away from sawdust, and stop a laptop from sleeping |
| **Raspberry Pi 5** (arm64) | **No**, the images are [amd64 only](operations/porting.md#amd64-only) | Possible, with a setup of your own | Use a proper power supply. The live safety layer of the stack is not there |

The RAM figure is ordinary advice, not a benchmark. More parts and prices: the [buyer's guide](HARDWARE_BUYERS_GUIDE.md).

## ALSA and UAC2 bring-up checklist

**Keep the amplifiers off until the last step.** None of the commands before it makes a sound.

- [ ] **Playback device.** The DAC appears in the list. `aplay` comes with `alsa-utils` on many distributions.

  ```sh
  aplay -l
  ```

- [ ] **Capture device.** An interface input or a USB microphone appears here:

  ```sh
  arecord -l
  ```

- [ ] **Channels, format and rate.** Find **one** mode with all your outputs, 48000 Hz and a supported format:

  ```sh
  python3 scripts/bootstrap-container-audio.py --inspect
  ```

- [ ] **48 kHz clock lock.** Set the interface to 48000 Hz. Use its internal clock, unless a digital input has to be the clock source.
- [ ] **One clock or two?** A digital input and a separate USB DAC have two clocks, which causes periodic clicks. The better repair is one shared
      clock. Otherwise set `enable_rate_adjust: true` in the CamillaDSP `devices` section. Between two hardware clocks it also needs an
      asynchronous resampler; with an ALSA loopback it does not. Leave it out if there is one clock.
      [The settings](guides/sample-rate-and-clock-sync-guide.md#fix-2-let-camilladsp-follow).
- [ ] **Device policy**, for the Docker stack only: see below.
- [ ] **Wiring.** Check every output at low level with the tweeters disconnected. A swapped cable sends bass to a tweeter.
- [ ] **First power-on.** Amplifier volume at minimum, then up slowly.

### The device policy file

The Docker stack opens exactly one DAC: the one described in `/etc/garage-audio/docker-device.json`. The file belongs to root, and other
users cannot write to it. If the DAC does not match, the service stops instead of guessing.

A version 2 policy looks like this. Every value in angle brackets is a placeholder:

```json
{
  "version": 2,
  "identity": {"vendor": "<VID>", "product": "<PID>", "serial": "<SERIAL>", "alsa_card": "<CARD>", "pcm": 0},
  "capabilities": {"channels": 4, "format": "S32_LE", "samplerate": 48000},
  "device_uid": 1002,
  "device_gid": 1003,
  "outputs": [1, 2, 3, 4],
  "layout": "2.2",
  "profile_id": "generic-usb-multichannel"
}
```

| Key | Meaning |
|---|---|
| `version` | 1 for the built-in UMC1820 model, 2 for any other interface |
| `identity` | USB vendor and product id, serial number, ALSA card name and PCM number of the DAC |
| `capabilities` | One playback mode that the DAC really has: channels, sample format and rate |
| `device_uid`, `device_gid` | The user and group that own the audio device for the worker |
| `outputs` | Sockets in use, **counted from 1**: left, right, then subs. For bi-amp: tweeter left, tweeter right, woofer left, woofer right |
| `layout` | Needed with four outputs: `2.2` or `bi-amp` |
| `profile_id` | The [hardware profile](hardware-profiles.md) that supplied the defaults |

**Do not write it by hand.** The [setup steps](hardware-profiles.md#set-up-your-dac) check your DAC first and then write it. A version 1
template is [`audio-device-policy.example.json`](../config/audio-device-policy.example.json), and
[host configuration migration](operations/host-config-migration.md) explains the validation. Keep the real file, with its serial number, out
of the repository and out of issues.

## Hard safety guardrails

These limits protect speakers. The "Kit" column says whether the offline check on this page tests the value in your rig file.

| Guardrail | Limit | Kit |
|---|---|---|
| **EQ only cuts** | Every gain is 0 dB or lower. Shelves: gain <= 0 dB and Q <= 0.7071, because a steeper shelf overshoots into a boost | Starter files contain no boost |
| **Limiter** | Last on every output, ceiling in [-12.0, -0.1] dBFS. There is no "off" | Checked |
| **Bi-amp tweeter high-pass** | Mandatory, >= 800 Hz. Your tweeter's data sheet may ask for more | Checked |
| **Ported sub, subsonic high-pass** | >= max(18.0, 0.75 * Fb) Hz, where Fb is the port tuning. At 28 Hz that is 21 Hz | Checked |
| **Measurement level** | At most -12 dBFS | Checked |
| **Direct identify tones** | At most -20 dBFS | Not part of a rig file |
| **Sub delay** | 0 to 20 ms, never negative. If a sub arrives late, delay the other speakers | Starter files use 0 ms |
| **Play cap** | 4 hours: <= 240 minutes | Checked |

**CamillaDSP on its own enforces neither the play cap nor these limits.** They hold on the Garage Audio stack. If you run a starter file
elsewhere, you are the safety layer: lint it after every edit and stop playback yourself. How the stack enforces them, and what they do not
promise: [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md) and [safety invariants](guides/safety-invariants.md).

## Drive it from an AI agent

Garage Audio speaks the Model Context Protocol (MCP), so an AI client can plan, measure and tune with you:

| Server | Tools | Use it for |
|---|---|---|
| **Garage Audio MCP** | 116 Garage Audio MCP tools | The live system: play, measure and tune within the limits |
| **Ops MCP** | 197 Ops MCP tools (136 read-only) | Planning and operations. Its planners work without speakers |
| **Remote MCP** | 3 Remote MCP tools | A small surface for remote clients |

Start with the [agent and MCP integration guide](AGENT_AND_MCP_INTEGRATION_GUIDE.md).

## Help the next builder

**A report about your DAC is the most useful thing you can give this project**, also when it did not work.

- **Tell us what happened.** Open an [issue](https://github.com/blankenshipz/garage-audio/issues) with the DAC model, its channels, format
  and rate at 48000 Hz, your layout and your Linux distribution. Leave out serial numbers, addresses and host names.
- **Send a rig or a fix.** Open a [pull request](https://github.com/blankenshipz/garage-audio/pulls). A hardware profile for your DAC is a
  good first one: [how to add a profile](hardware-profiles.md#add-a-profile).
- **New here?** [CONTRIBUTING.md](../CONTRIBUTING.md) shows how to run the tests, without any audio hardware.

## Related

- [Try it without hardware](TRY_WITHOUT_HARDWARE.md)
- [DAC and microphone compatibility](guides/dac-and-mic-compatibility.md)
- [DAC channel mapping and routing](guides/dac-channel-mapping-and-routing-guide.md)
- [Sample rate and clock sync](guides/sample-rate-and-clock-sync-guide.md)
