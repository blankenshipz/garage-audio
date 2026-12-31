# Migration guide and 15-minute quickstart

Bring the tuning you already have, from a miniDSP, REW, AutoEQ or an AVR, and see what Garage Audio makes of it. The first 3 minutes need
no audio hardware, and nothing on this page plays a sound by itself.

| You have | Go to |
|---|---|
| 15 minutes | [The quickstart](#15-minute-zero-to-calibrated-quickstart) |
| A miniDSP 2x4 HD or Flex | [Playbook 1](#playbook-1-minidsp-2x4-hd-or-flex) |
| A REW or AutoEQ text export | [Playbook 2](#playbook-2-rew-and-autoeq-text-exports) |
| An AVR, a Sonos Amp or a Bluetooth receiver | [Playbook 3](#playbook-3-avrs-sonos-amp-and-bluetooth-receivers) |
| Doubts about what the tool does | [Complete output](#complete-output) |

> **Status:** this is an early project with one reference installation, which plays Spotify in stereo. Subs, bi-amp, measuring and the
> limiter are tested in software only ([status](../README.md#status)). The configurations made from the three samples pass the linter and
> `camilladsp --check` 4.1.3. **They have not been played on speakers.**

## 15-Minute Zero-to-Calibrated Quickstart

After 15 minutes you have a checked, cut-only configuration for your system. "Calibrated" here means that your existing corrections
are carried over. Measuring your room, wiring and the first sound come after that, and take longer.

### Minute 0–3: look around without hardware

You need git and Python 3.13 or newer on Linux. There is nothing to install:

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/room-calibration-demos/run_calibration_demo.py
python3 examples/migration-kit/migrate_peq.py --verify
```

The first program takes you through three synthetic garages and ends with `PASS: 3 demos and every speaker-safety check.` The second one
migrates three sample exports and ends with `PASS: 3 of 3 samples`. [Try it without hardware](TRY_WITHOUT_HARDWARE.md) explains what you
see.

### Minute 3–8: find your DAC and check a starter configuration

Plug in the USB interface and list the ALSA devices. These commands only read:

```sh
aplay -l       # playback devices
arecord -l     # capture devices
ls -l /dev/snd
```

- **Your interface is listed:** note the card name, the word after `card N:`. Use it as `hw:CARD=Device`, with your name in place of
  `Device`. A card number can change after a restart.
- **It is not listed:** try another cable or port, then see [DAC and microphone compatibility](guides/dac-and-mic-compatibility.md).
- **`aplay` is not found:** install the package `alsa-utils`.
- **Permission denied:** your user may need to be in the group `audio`.

Now copy a starter configuration out of the checkout and lint it. This one is for two speakers and a **sealed** sub:

```sh
mkdir -p ../my-garage-audio
cp examples/garage-starter-kits/01-two-car-garage-2.1/camilladsp.yml ../my-garage-audio/starter.yml
python3 examples/dsp-linter/lint_dsp_config.py --config ../my-garage-audio/starter.yml --speaker-mode 2.1
```

Expect `Verdict: PASS`. The [starter kits](../examples/garage-starter-kits/README.md) have other layouts, also with a ported sub. The device
names in the file are placeholders, and the [notes of the kit](../examples/garage-starter-kits/01-two-car-garage-2.1/README.md#copy-and-adapt)
say how to replace them.

### Minute 8–15: bring your EQ and connect an agent

**1. Migrate your export.** Read the audit first, then write the YAML:

```sh
python3 examples/migration-kit/migrate_peq.py --input my-export.txt
python3 examples/migration-kit/migrate_peq.py --input my-export.txt --emit-dsp > ../my-garage-audio/migrated.yml
```

No export at hand? Use `examples/migration-kit/samples/rew_garage_21.txt` as the input. To create cuts from a measurement of your own, see
the [measurement walkthrough](guides/measurement-walkthrough.md).

**2. Connect an AI client.** The [agent and MCP quickstart](AI_AGENT_AND_MCP_QUICKSTART.md) does this in about 5 minutes once the dependencies
are installed, and starts read-only. [MCP client setup](guides/mcp-client-setup.md) covers Claude Desktop, Cursor and Claude Code. A good
first question:

> Call `get_ops_config` on garage-audio-ops. Which of `allow_write`, `allow_playback` and `allow_measure` are on?

**3. Choose how music gets in.** This decides who enforces the limits, so do not skip it:

| | Garage Audio Docker stack | Your own CamillaDSP |
|---|---|---|
| **Sources today** | Spotify Connect only. Music Assistant is inside, but its library and radio [do not open the DAC](STREAMING_AND_SOURCE_INTEGRATION.md#read-this-first-two-routes) | Whatever you install, for example your own [Music Assistant](STREAMING_AND_SOURCE_INTEGRATION.md#music-assistant) |
| **Uses the migrated YAML** | No. It builds its own configuration, and takes the cuts through its tools | Yes |
| **Limiter and 4-hour cap** | Enforced in code | The limiter is in the YAML. Nothing stops the music after 4 hours |
| **Effort** | [A porting job](guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job) | You maintain it |

### After the migration

Before the first sound, on either route:

1. Replace the placeholders in the YAML, and lint it again. For a ported sub, add `--ported-sub-channel sub --port-tuning-hz <Fb>`.
2. Go through the [pre-power-on checklist](guides/hardware-wiring-and-safety.md#pre-power-on-checklist), with the amplifiers turned down.
3. Measure again. Dropped boosts and clamped delays change the result, so do not trust the old prediction.

On the Docker stack, enter the [cuts through its tools](guides/rew-and-autoeq-interop.md#use-the-cuts-in-garage-audio-itself) instead. Its
ranges are tighter: cuts to -12 dB, and six peaking filters per speaker. The migration tool adds a `NOTE` when your tuning goes beyond them.

## Playbook 1: miniDSP 2x4 HD or Flex

**If your miniDSP does what you want, keep it.** Moving makes sense if you want an open configuration, more filters or an agent that can work
with it. The price is a Linux computer that runs whenever music plays.

**The tool cannot read miniDSP files.** You type the settings into a small JSON file, about ten values per output. First save your
configuration in the miniDSP software and take a screenshot of every page. Then copy
[the sample](../examples/migration-kit/samples/minidsp_2x4hd_export.json) and fill it in:

| On the miniDSP | In the JSON | What happens to it |
|---|---|---|
| PEQ: type, frequency, gain, Q | `peq` | Cuts stay, boosts are dropped, and a shelf Q ends at 0.7071 |
| PEQ on an **input** | `peq` of every output that this input feeds | The same |
| Biquad coefficients (advanced mode) | Not supported | They belong to the sample rate of the device. Look up frequency, gain and Q in the program that made them |
| Crossover: type, slope, frequency | `high_pass`, `low_pass` | Kept: Linkwitz-Riley 12, 24 or 48, Butterworth 6 to 48 dB per octave |
| Output gain | `gain_db` | At most 0 dB. If one output is trimmed, lower the others by the same amount |
| Delay | `delay_ms` | 0 to 20 ms. If one is clamped, align the speakers again |
| Inverted polarity | `invert` | Kept |
| Compressor | Not carried over | A limiter is added on every output. Set its level with `limiter_dbfs` |
| FIR, bi-amp | Not supported | See [the other converter](MIGRATING_FROM_REW_AND_MINIDSP.md) for bi-amp tweeters |

```sh
python3 examples/migration-kit/migrate_peq.py --input my-minidsp.json --format minidsp
```

**Is the sub ported? Say so.** Below the tuning of its port, the air no longer holds the cone back, and it can move too far at moderate power.
Set `enclosure` to `ported` and `port_tuning_hz` to the tuning (Fb). The tool then makes sure that there is a high-pass of 24 dB per octave
at **max(18 Hz, 0.7 x Fb)** or higher. For a port at 32 Hz, that is 22.4 Hz. Two things to know:

- 0.7 x Fb is a minimum. The [limiter advisor](limiter-advisor.md) is stricter, with 0.75. [Subwoofer
  enclosures](guides/subwoofer-enclosure-and-subsonic-protection.md) helps you choose.
- **The Docker stack does not know that your box has a port.** You have to set its subsonic filter yourself.

**A Flex as a DAC.** Garage Audio has a community [hardware profile](MIGRATION_AND_COMPARISON.md#what-about-a-minidsp-flex) for the Flex, which
the maintainers have not tested. Whichever model stays in the signal path, set its own EQ, crossover and delays to neutral first. Otherwise they
are applied twice. In a bi-amp system, keep the high-pass on the tweeters until the new one is checked.

## Playbook 2: REW and AutoEQ text exports

| From | What to export |
|---|---|
| **REW** | In the EQ window, choose the equaliser **Generic**, set the maximum boost to 0 dB, and export the filter settings as text |
| **AutoEQ** | The parametric EQ text, with a `Preamp:` line and lines that start with `Filter 1: ON` |

```sh
python3 examples/migration-kit/migrate_peq.py --input my-export.txt
```

Filters `PK`, `LS`, `LSC`, `HS` and `HSC` are read, and filters that are off are left out. Anything else stops the migration with
the number of the line, so nothing disappears silently. Left and right get the same filters. AutoEQ results are mostly made for
headphones: use a result for your speaker model, and expect the room to matter more in the bass.

### Why every boost is dropped

EQ in Garage Audio is strictly cut-only: no filter is above 0.0 dB.

- **A boost clips.** Music is often mastered close to 0 dBFS. A boost of 6 dB on top has nowhere to go.
- **A boost heats.** 6 dB more needs four times the amplifier power, and in the bass also twice the cone travel.
- **A boost often does not help.** Where a reflection cancels the direct sound, raising both leaves the dip where it was. Move the speaker or
  the seat instead.

**The result is not what REW or AutoEQ predicted**, because the filters were calculated together. It is better to match again in REW with a
maximum boost of 0 dB. See [why only cuts](guides/rew-and-autoeq-interop.md#why-only-cuts).

### Why shelves end at Q 0.7071

A shelf with a higher Q overshoots next to its corner. So even a shelf that cuts can boost a little there. At 0.7071 it does not.

### Why there is always a limiter

Every output ends in a limiter between -12.0 and -0.1 dBFS, by default at -1.0. It catches peaks that the EQ did not foresee. It is a last line
of defense and **not** a thermal protection: it distorts when it works, and does not stop sustained power. Match the amplifier to the
speakers with [gain staging](guides/gain-staging-and-limiter-guide.md).

### What happens to the preamp

A negative preamp makes room for boosts. The boosts are gone, but the tool keeps the preamp as a trim, down to -24 dB, because quieter is the
safe side. You can raise it towards 0 dB later. A positive preamp becomes 0 dB.

## Playbook 3: AVRs, Sonos Amp and Bluetooth receivers

**There is nothing to import.** Audyssey, YPAO, Dirac and Sonos Trueplay corrections are not read by this kit. You keep the speakers and
the wiring, and measure again. An AVR with analog inputs can often stay as the amplifier. Switch off its room correction then, so that
two corrections do not fight.

| What you gain | What that means |
|---|---|
| **You can read all of it** | Every filter, delay and limiter is text in a CamillaDSP configuration. You can compare, lint and version it |
| **An agent can operate it** | Through [MCP tools](guides/mcp.md). By default an agent changes the sound **directly, without an approval step**, within the speaker-safety limits. You can [make it read-only](AI_AGENT_AND_MCP_QUICKSTART.md#1-start-read-only-on-the-audio-host) or require approval |
| **Limits in code** | On the Docker stack, cut-only EQ, a limiter on every output, and a stop after 4 hours of playback. No agent tool can raise them |
| **No vendor lock-in** | MIT-licensed code on your own computer, without an account at this project. Streaming services and bundled parts [have their own terms](guides/comparing-garage-audio.md#no-lock-in) |

**What you give up:** HDMI, surround decoding, a remote control, a guided calibration that many people have proven, a warranty, and a system
that works after unpacking. From a Sonos Amp, also its grouped rooms and its app. Garage Audio is
[not a home-theater AVR replacement](guides/why-not-an-avr.md), and we do not claim that it sounds better.

A sensible order:

1. **Keep the old system connected** until the new one has played for some weeks.
2. **Plan offline:** [compare the options](guides/comparing-garage-audio.md), then pick
   [hardware](HARDWARE_BUYERS_GUIDE.md).
3. **Check the amplifier** against your speakers with [amplifier matching](guides/amp-matching-and-speaker-load.md).
4. **Measure and correct** with the [measurement walkthrough](guides/measurement-walkthrough.md), or in REW and then with
   [playbook 2](#playbook-2-rew-and-autoeq-text-exports).

More detail, step by step: [from an old AVR](MIGRATION_AND_COMPARISON.md#b-from-an-old-avr-to-a-usb-dac-camilladsp-and-music-assistant) and
[from a Bluetooth speaker](MIGRATION_AND_COMPARISON.md#a-from-a-bluetooth-speaker-to-a-budget-20-or-21-rig).

## Complete output

Copied from real runs on the synthetic samples. `KEPT` is unchanged. `DROPPED`, `CLAMPED`, `RAISED` and `ADDED` are changes, with the
reason in brackets. "Highest gain" is the highest level of the filters at any frequency.

### All samples, short

```sh
python3 examples/migration-kit/migrate_peq.py --verify
```

```text
PASS rew_garage_21.txt (rew): linter PASS, 0 violations, 0 warnings; 3 safety changes
PASS minidsp_2x4hd_export.json (minidsp): linter PASS, 0 violations, 0 warnings; 9 safety changes
PASS autoeq_bookshelf.txt (autoeq): linter PASS, 0 violations, 0 warnings; 4 safety changes
PASS: 3 of 3 samples migrated and linted with 0 violations and 0 warnings.
```

### REW

```sh
python3 examples/migration-kit/migrate_peq.py --input examples/migration-kit/samples/rew_garage_21.txt
```

```text
rew_garage_21.txt (format: rew)
  Outputs: left, right
  KEPT     Peaking 38.5 Hz: -7.2 dB, Q 5.1
  DROPPED  Peaking 52 Hz: +4.5 dB -> no filter (a boost costs headroom, amplifier power and cone travel; EQ is cut-only)
  KEPT     Peaking 76.3 Hz: -5.4 dB, Q 6.2
  KEPT     Peaking 118 Hz: -3.1 dB, Q 4
  DROPPED  Peaking 410 Hz: +2.2 dB -> no filter (a boost costs headroom, amplifier power and cone travel; EQ is cut-only)
  KEPT     Highshelf 9000 Hz: -1.5 dB, Q 0.7071
  ADDED    limiter: none -> -1 dBFS (mandatory last step on every output)
  Result: 4 EQ cuts kept, 1 switched off in the source, 3 safety changes
  Check:  linter PASS, 0 violations, 0 warnings, highest gain +0.00 dB
  Nothing was played or applied. Add --emit-dsp to print the CamillaDSP YAML.
```

### miniDSP

```sh
python3 examples/migration-kit/migrate_peq.py --input examples/migration-kit/samples/minidsp_2x4hd_export.json
```

```text
minidsp_2x4hd_export.json (format: minidsp)
  Outputs: left, right, sub
  DROPPED  left: Lowshelf 140 Hz: +3 dB -> no filter (a boost costs headroom, amplifier power and cone travel; EQ is cut-only)
  KEPT     left: Peaking 210 Hz: -3.5 dB, Q 3.2
  CLAMPED  left: Highshelf 8000 Hz: Q 1.1 -> Q 0.7071 (a steeper shelf overshoots, which is a boost next to its corner)
  KEPT     left: Highshelf 8000 Hz: -2 dB, Q 0.7071
  KEPT     left: output gain: -2 dB
  KEPT     left: delay: 4.2 ms
  KEPT     left: high-pass: LR24 80 Hz
  ADDED    left: limiter: none -> -1 dBFS (mandatory last step on every output)
  KEPT     right: Peaking 165 Hz: -4 dB, Q 4
  CLAMPED  right: Highshelf 8000 Hz: Q 1.1 -> Q 0.7071 (a steeper shelf overshoots, which is a boost next to its corner)
  KEPT     right: Highshelf 8000 Hz: -2 dB, Q 0.7071
  KEPT     right: output gain: -2 dB
  KEPT     right: delay: 3.6 ms
  KEPT     right: high-pass: LR24 80 Hz
  ADDED    right: limiter: none -> -1 dBFS (mandatory last step on every output)
  KEPT     sub: Peaking 43 Hz: -6.5 dB, Q 5
  DROPPED  sub: Peaking 28 Hz: +4 dB -> no filter (a boost costs headroom, amplifier power and cone travel; EQ is cut-only)
  CLAMPED  sub: output gain: +1.5 dB -> 0 dB (gain above 0 dB can clip; lower the other outputs to restore the balance)
  RAISED   sub: subsonic high-pass: BW24 15 Hz -> BW24 22.4 Hz (port tuned to 32 Hz: at least max(18, 0.7 x Fb) = 22.4 Hz, 24 dB/oct)
  KEPT     sub: low-pass: LR24 80 Hz
  CLAMPED  sub: limiter: 0 dBFS -> -0.1 dBFS (allowed are -12 to -0.1 dBFS)
  Result: 5 EQ cuts kept, 1 switched off in the source, 9 safety changes
  Check:  linter PASS, 0 violations, 0 warnings, highest gain -1.06 dB
  Nothing was played or applied. Add --emit-dsp to print the CamillaDSP YAML.
```

### AutoEQ

```sh
python3 examples/migration-kit/migrate_peq.py --input examples/migration-kit/samples/autoeq_bookshelf.txt
```

```text
autoeq_bookshelf.txt (format: autoeq)
  Outputs: left, right
  DROPPED  Lowshelf 105 Hz: +5 dB -> no filter (a boost costs headroom, amplifier power and cone travel; EQ is cut-only)
  KEPT     Peaking 180 Hz: -2.8 dB, Q 1.1
  KEPT     Peaking 1250 Hz: -1.9 dB, Q 1.8
  DROPPED  Peaking 2900 Hz: +2.4 dB -> no filter (a boost costs headroom, amplifier power and cone travel; EQ is cut-only)
  KEPT     Peaking 5600 Hz: -3.3 dB, Q 3.5
  CLAMPED  Highshelf 10000 Hz: Q 0.9 -> Q 0.7071 (a steeper shelf overshoots, which is a boost next to its corner)
  KEPT     Highshelf 10000 Hz: -2 dB, Q 0.7071
  KEPT     preamp: -5.2 dB
  ADDED    limiter: none -> -1 dBFS (mandatory last step on every output)
  Result: 4 EQ cuts kept, 0 switched off in the source, 4 safety changes
  Check:  linter PASS, 0 violations, 0 warnings, highest gain -5.20 dB
  Nothing was played or applied. Add --emit-dsp to print the CamillaDSP YAML.
```

## Help the next garage

The samples are synthetic, so your real export is the most useful thing you can bring:

- **Run it on your own export.** `python3 examples/migration-kit/migrate_peq.py --input <file>` changes nothing on your system.
- **Tell us how it went.** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with your interface, speaker layout, what
  you came from, and the audit. Remove names and notes first. Failures are as useful as successes.
- **Contribute a sample.** [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls) with a small export that shows something
  new. [CONTRIBUTING.md](../CONTRIBUTING.md) says how, and the [kit's README](../examples/migration-kit/README.md) describes the formats.
