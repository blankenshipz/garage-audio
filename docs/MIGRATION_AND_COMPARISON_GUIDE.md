# Migration and comparison guide: bring your DSP settings with you

You have a miniDSP, a Sonos Amp, a WiiM, a rack processor or a REW setup, and it works. This guide shows what you gain by moving to Garage
Audio, what you can keep, and how to move **while the old system keeps playing**. Start with a check of your settings that needs no hardware:

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/migration-kit/migration_audit.py --preset minidsp-2x4hd
```

| You want to | Go to |
|---|---|
| Decide whether to switch | [Why switch](#why-switch-to-garage-audio) and [what carries over](#features-and-hardware-carryover) |
| Move your system | [Five playbooks](#five-zero-downtime-playbooks) |
| Check your own EQ in 5 minutes | [The migration audit](#run-the-migration-audit) |
| Know the exact limits | [The safety bounds](#the-safety-bounds) |

> **Status.** This is an early project with one reference installation, which plays Spotify in stereo. Subs, bi-amp, the limiter and measuring
> are tested in software only ([status](../README.md#status)). The full Docker stack needs Linux x86_64 and is still
> [a porting job](guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job). The audit on this page needs only Python.

## Why switch to Garage Audio

- **Agent-first control.** An on-platform agent and MCP servers use typed tools: 116 in the Garage Audio server and 197 in the ops server
  (count them with `python3 scripts/check-mcp-docs.py`). You can ask for "less boom at the bench" and see which cut was proposed.
- **Your hardware, not ours.** Linux, CamillaDSP and Music Assistant, with a USB DAC that you choose. Keep your amplifiers, speakers and microphone.
- **Hard speaker-safety guardrails.** On the Docker stack the limits are in code below the agent, and no tool can raise them.
- **No vendor lock-in.** The code is [MIT licensed](../LICENSE), and the planners work without an account.
- **Reproducible tuning.** The audit writes plain CamillaDSP YAML. You can read it, compare it and keep it in version control.

### The safety bounds

Every bound includes its ends. "Audit" says what `migration_audit.py` does with an old setting that breaks it.

| Bound | Value | Source in `garage_audio/` | Audit |
|---|---|---|---|
| PEQ and shelf gain | Cut-only, <= 0 dB (-12 to 0 dB on the Docker stack) | `agent_policy_engine.py`: `MAX_GAIN_DB`; `audio_config.py`: `EQ_LIMITS`, `SHELF_LIMITS` | Converts the boost |
| Shelf Q | <= 0.7071 (at least 0.4 on the Docker stack) | `audio_config.py`: `SHELF_LIMITS` | Clamps it |
| Bi-amp tweeter high-pass | Mandatory, >= 800 Hz | `audio_config.py`, `agent_policy_engine.py`: `TWEETER_HIGHPASS_MIN_HZ` | Raises or adds it |
| Limiter | Last on every output, -12 to -0.1 dBFS | `audio_device.py`: `LIMITER_DB`; `agent_policy_engine.py`: `LIMITER_DBFS` | Adds or clamps it |
| Speaker and sub delay | Never negative, 0 to 20 ms | `audio_config.py`: `ALIGNMENT_LIMITS`; `agent_policy_engine.py`: `DELAY_MS` | Delays the others instead |
| Output trim | -24 to 0 dB | `audio_config.py`: `ALIGNMENT_LIMITS` | Clamps a gain above 0; notes one below -24 |
| Ported sub, subsonic high-pass | >= max(18 Hz, 0.75 x Fb), Fb being the port tuning | `agent_policy_engine.py`: `SUBSONIC_MIN_HZ`, `SUBSONIC_RATIO` | Raises or adds it, if you state the tuning |
| Measurement sweep | At most -12 dBFS | `agent_policy_engine.py`: `SWEEP_CEILING_DBFS` | Plays nothing |
| Speaker-identify tone | At most -20 dBFS | `audio_measure.py`: `IDENTIFY_MAX_DBFS`; `agent_policy_engine.py`: `IDENTIFY_CEILING_DBFS` | Plays nothing |
| Playback | Stops after 4 hours, <= 240 min | `audio_container.py`: `MAX_PLAY`; `agent_policy_engine.py`: `PLAY_CAP_MIN` | Not part of the YAML |

Three things to know before you rely on them:

- **They follow the Docker stack, not the YAML file.** If you run the YAML in a CamillaDSP of your own, nothing here enforces a limit while
  it plays, and nothing stops the music after 4 hours.
- **The subsonic rule is checked in plans only.** The live worker does not know that a box has a port. Other modules use lower shares than
  0.75; the policy engine and this audit use the strict one.
- **They bound the digital signal.** They are no loudness limit and do not know your drivers. Many tweeters need far more than 800 Hz.

More: [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md) and [safety invariants](guides/safety-invariants.md).

## Features and hardware carryover

The other columns describe the kind of product in general. We have not tested these models, and firmware changes, so check the current manual.

| | Garage Audio | miniDSP 2x4 HD / Flex | Sonos Amp / Port | WiiM Pro Plus / Ultra | Behringer DCX2496 / dbx DriveRack PA2 | REW + EqualizerAPO / PipeWire |
|---|---|---|---|---|---|---|
| **What it is** | Software on your Linux computer | DSP box | Streaming amplifier / streamer | Streamer | Rack loudspeaker processors | Measuring software and a PC equaliser |
| **EQ** | Cut-only PEQ and shelves | Flexible PEQ, boosts too | Simple tone controls, room tuning in the app | PEQ in the app | PEQ, boosts too | Whatever you configure |
| **Crossover, sub and delay** | 2.0, 2.1, 2.2 and two-way bi-amp | Yes, per output | Managed for its own setup | Sub output on some models | Yes, their main job | By hand |
| **Limits you cannot switch off** | Yes, on the Docker stack | You configure them | Chosen by the maker | Chosen by the maker | Limiters that you configure | None by default |
| **Agent and MCP control** | Built in | Through other tools | Through other tools | Through other tools | Not their purpose | You build it |
| **Settings as open text** | YAML and JSON | Its own format | In the app | In the app | On the device | Text files |
| **Runs without a computer** | No | Yes | Yes | Yes | Yes | No |
| **Speakers, sub and wiring** | - | Keep | Keep passive speakers | Keep | Keep | Keep |
| **Amplifier** | - | Keep | Amp: it is built in, so you need another, or its line input. Port: keep | Keep | Keep | Keep |
| **Microphone** | - | Keep a UMIK-1 and its calibration file | You need one | You need one | Keep it if it has a calibration file | Keep it |
| **The box itself** | - | Spare, or a USB DAC | Another room, and your fallback | Another room, and your fallback | Spare | The same PC, if it runs Linux x86_64 |
| **Settings** | - | Type them into the audit file | Start with a measurement | Type the bands into the audit file | Type them into the audit file | Use the REW text export |

**When to stay:** you want sealed hardware that runs without a computer, you need FIR filters, or you need HDMI. A miniDSP with REW is the
safer choice for many people. The longer comparison is in [Migrating to Garage Audio & how it compares](MIGRATION_AND_COMPARISON.md).

## Five zero-downtime playbooks

All five follow the same order, so there is music at every step:

1. **Write down** every setting of the old system, and photograph the wiring. The old system stays connected.
2. **Audit** the settings offline, as shown in each playbook.
3. **Build** the new host next to the old one, on spare amplifier inputs or a spare amplifier.
4. **Check** wiring and output order with the amplifiers down: the [pre-power-on checklist](guides/hardware-wiring-and-safety.md#pre-power-on-checklist).
5. **Switch over** when nobody needs music. Power the amplifiers off before you move a cable.
6. **Keep the old system** in the cupboard, unchanged, for some weeks. Moving the cables back is your rollback.

Never let two systems correct the same signal: apply EQ and crossover in one place only.

### Playbook 1: miniDSP 2x4 HD / Flex

**Keep** the speakers, sub, amplifiers and UMIK-1 with its calibration file. **Replace** the DSP box with a Linux host and a DAC that has one
output per speaker channel: three for 2.1, four for stereo bi-amp.

1. Write down for each output: PEQ, crossover, gain, delay and limiter. Garage Audio cannot read the device's own file.
2. See what happens to a boosted sub and a steep shelf:

   ```sh
   python3 examples/migration-kit/migration_audit.py --preset minidsp-2x4hd
   ```

3. Copy that preset into [a file of your own](#audit-your-own-settings) and enter your values. The audit makes crossovers of 24 dB per octave.
   If yours differ, edit the YAML, and lint it again.
4. Read the YAML. The +4.5 dB boost is now trim, not EQ:

   ```sh
   python3 examples/migration-kit/migration_audit.py --preset minidsp-2x4hd --emit-yaml
   ```

5. Put your card name in place of `hw:CARD=Device`, then follow steps 3 to 6 of the common order.
6. Measure with the UMIK-1 and fit new cuts, because [removing a boost changes the tone](#what-happens-to-a-boost).

A Flex can also stay as the USB DAC, with its own EQ and crossover off: see
[the note about the Flex](MIGRATION_AND_COMPARISON.md#what-about-a-minidsp-flex).

### Playbook 2: Sonos Amp / Port

**Keep** passive speakers, a line-level sub and the network. **Replace** the player with a Linux host and a USB DAC. A Sonos Amp is also the
amplifier, so you need another one. With a Port you keep the amplifier it feeds.

1. Leave Sonos playing. Note the tone settings and the sub level; there is no list of filters to carry over.
2. Check that your music services work in Music Assistant, and remember that
   [the reference setup](../README.md#status) has proven Spotify only.
3. Start with a clean cut-only file as your template:

   ```sh
   python3 examples/migration-kit/migration_audit.py --preset rew-cut-only
   ```

4. Try the new host on spare speakers or a spare amplifier. With an Amp, its line input can serve as a temporary test.
5. Switch the garage over, [measure the room](guides/measurement-walkthrough.md) and fit cuts.
6. Move the Sonos to another room. It is still your fallback.

You lose the Sonos app and its grouping in the garage. If grouping matters more than room correction, stay.

### Playbook 3: WiiM Pro Plus / Ultra

**Keep** the amplifier, speakers and sub. The WiiM can go on as a streamer in another room. **Add** a Linux host and a multichannel DAC.

1. Copy the 10 bands from the app: frequency, Q and gain. Enter 0 dB bands too, or leave them out; they do nothing.
2. Run the sample with a +3.0 dB vocal boost and no limiter:

   ```sh
   python3 examples/migration-kit/migration_audit.py --preset wiim-10band
   ```

   It converts the boosts and adds a -1 dBFS limiter to both outputs.
3. Reduce the bands. The Docker stack accepts 6 filters per speaker, and the audit says so. A measurement usually needs fewer than 10.
4. For more channels, such as 2.1, add a `sub` output and set `speaker_mode` to `2.1`.
5. Switch over, then use the guided calibration: a sweep, a proposal with cuts only, and a comparison. Each sweep plays sound, and
   [sweeps are not yet verified on real speakers](../README.md#status), so begin quietly and stay in the room.
6. [Connect an agent](guides/mcp-client-setup.md), read-only at first. Outside of that mode, changes apply without another question.

### Playbook 4: Behringer DCX2496 / dbx DriveRack PA2

**Keep** amplifiers, speakers, sub and balanced wiring. **Replace** the processor with a Linux host and a DAC with enough balanced outputs.

1. Write down crossover types and slopes, output gains, delays, limiters and polarity. The audit has no field for polarity: set
   `inverted: true` in the Gain filter of the YAML, and lint it again.
2. Run the sample with a 600 Hz tweeter high-pass and a sub delay of -2.5 ms:

   ```sh
   python3 examples/migration-kit/migration_audit.py --preset dcx2496-biamp
   ```

3. The tweeter high-pass goes to 800 Hz, and the audit warns about the gap that this leaves above the woofer. **Do not play it like that.**
   Take the crossover from the data sheets of both drivers and enter it for both.
4. The sub gets 0 ms, and all other outputs 2.5 ms. The alignment between them is the same as before.
5. Leave the tweeters disconnected until every output is identified, and
   [protect them with a capacitor](guides/hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters).
6. Match the levels again. Professional inputs often expect more voltage than a consumer DAC gives:
   [gain staging](guides/gain-staging-and-limiter-guide.md).

The Docker stack [does not support bi-amp together with a sub](recipes/README.md#not-supported). The sample is for a CamillaDSP of your own.

### Playbook 5: Manual REW + EqualizerAPO / PipeWire

**Keep** everything, REW included. You move from a desktop where any program can change the sound to a headless appliance.

1. In REW, choose the equaliser "Generic", set the maximum boost to 0 dB and export the filters as text.
2. Convert that text with the [existing kit](../examples/migration-kit/README.md). It **drops** boosts, while the audit converts them:

   ```sh
   python3 examples/migration-kit/migrate_peq.py --input examples/migration-kit/samples/rew_garage_21.txt
   ```

3. Compare it with a clean result, which has no findings:

   ```sh
   python3 examples/migration-kit/migration_audit.py --preset rew-cut-only
   ```

4. For EqualizerAPO, enter `Preamp` as `gain_db`. For PipeWire, enter each filter of the chain by hand.
5. Run the new host beside the desktop. Then switch the equaliser on the desktop off, before you send its sound to the new host.
6. On the Docker stack you get the hard ceilings and the 4-hour auto-stop. With a CamillaDSP of your own you get neither.

The step-by-step version: [migrating from REW and miniDSP](MIGRATING_FROM_REW_AND_MINIDSP.md).

## Run the migration audit

[`migration_audit.py`](../examples/migration-kit/migration_audit.py) reads one JSON file and prints text. It plays nothing, writes nothing,
applies nothing and uses no network. Run it from the root of the checkout:

```sh
python3 examples/migration-kit/migration_audit.py --list
```

```text
minidsp-2x4hd  2.1     miniDSP 2x4 HD, 2.1 with a boosted sub
wiim-10band    stereo  WiiM 10-band PEQ with a vocal boost, no limiter
dcx2496-biamp  biamp   Behringer DCX2496, active two-way with a sub
rew-cut-only   stereo  REW cut-only filters, stereo
```

### A boosted miniDSP

```sh
python3 examples/migration-kit/migration_audit.py --preset minidsp-2x4hd
```

```text
Preset: minidsp-2x4hd (miniDSP 2x4 HD, 2.1 with a boosted sub)
Speaker mode: 2.1

Findings: 3
  [SHELF_Q_CLAMPED] left: highshelf 8000 Hz: 1.2 -> 0.7071
      a shelf with a higher Q overshoots, which is a boost next to its corner
  [SHELF_Q_CLAMPED] right: highshelf 8000 Hz: 1.2 -> 0.7071
      a shelf with a higher Q overshoots, which is a boost next to its corner
  [POSITIVE_PEQ_BOOST_CONVERTED] sub: peaking 35 Hz: 4.5 -> 0
      EQ is cut-only: this output is trimmed by 4.5 dB and all its filters are 4.5 dB lower

Converted outputs:
  left (main): trim 0 dB, delay 1.2 ms, high-pass 80, low-pass none, limiter -1 dBFS
      EQ gains in dB: -3, -2
  right (main): trim 0 dB, delay 1.2 ms, high-pass 80, low-pass none, limiter -1 dBFS
      EQ gains in dB: -3, -2
  sub (sub): trim -6.5 dB, delay 0 ms, high-pass 20, low-pass 80, limiter -1 dBFS
      EQ gains in dB: 0, -10.5

Check yourself:
  - sub: the tone changes. The EQ differs from the old curve by up to -7.22 dB, at 51.7 Hz. Measure again and fit new cuts.
  - The outputs were not all trimmed by the same amount, so the balance between them changed. Match the levels again.

dsp_linter: PASS, 0 violations, 0 warnings
Nothing was applied and no sound was played.
```

The part of the sub in the YAML (`--emit-yaml`), with the limiter last:

```yaml
  sub_eq_1:
    type: Biquad
    parameters:
      type: Peaking
      freq: 35.0
      q: 1.0
      gain: 0.0
  sub_eq_2:
    type: Biquad
    parameters:
      type: Peaking
      freq: 52.0
      q: 4.0
      gain: -10.5
  sub_trim:
    type: Gain
    parameters:
      gain: -6.5
      inverted: false
  sub_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: true
```

### An active two-way with a sub

```sh
python3 examples/migration-kit/migration_audit.py --preset dcx2496-biamp
```

```text
Preset: dcx2496-biamp (Behringer DCX2496, active two-way with a sub)
Speaker mode: biamp

Findings: 3
  [TWEETER_HPF_RAISED_TO_800HZ] tweeter_left: high-pass: 600 -> 800
      the lowest corner allowed; many tweeters need far more, see the data sheet
  [TWEETER_HPF_RAISED_TO_800HZ] tweeter_right: high-pass: 600 -> 800
      the lowest corner allowed; many tweeters need far more, see the data sheet
  [NEGATIVE_SUB_DELAY_REVERSED_TO_NON_NEGATIVE] sub: delay: -2.5 -> 0
      nothing can play early: every output waits 2.5 ms longer, so the alignment stays

Converted outputs:
  woofer_left (woofer): trim 0 dB, delay 2.5 ms, high-pass 80, low-pass 600, limiter -3 dBFS
      EQ gains in dB: -3
  woofer_right (woofer): trim 0 dB, delay 2.5 ms, high-pass 80, low-pass 600, limiter -3 dBFS
      EQ gains in dB: -3
  tweeter_left (tweeter): trim -4 dB, delay 2.5 ms, high-pass 800, low-pass none, limiter -6 dBFS
      EQ gains in dB: -2
  tweeter_right (tweeter): trim -4 dB, delay 2.5 ms, high-pass 800, low-pass none, limiter -6 dBFS
      EQ gains in dB: -2
  sub (sub): trim 0 dB, delay 0 ms, high-pass 20, low-pass 80, limiter -3 dBFS
      EQ gains in dB: -5

Check yourself:
  - woofer_left: the low-pass at 600 Hz leaves a gap up to the tweeter at 800 Hz. Choose a crossover that suits both drivers.
  - woofer_right: the low-pass at 600 Hz leaves a gap up to the tweeter at 800 Hz. Choose a crossover that suits both drivers.

dsp_linter: PASS, 0 violations, 0 warnings
Nothing was applied and no sound was played.
```

### What the findings mean

| Code | What was changed |
|---|---|
| `POSITIVE_PEQ_BOOST_CONVERTED` | A boost became trim, see below |
| `SHELF_Q_CLAMPED` | Shelf Q lowered to 0.7071 |
| `TWEETER_HPF_RAISED_TO_800HZ` | Tweeter high-pass raised to 800 Hz, or added |
| `NEGATIVE_SUB_DELAY_REVERSED_TO_NON_NEGATIVE` | The sub plays at once and the others wait |
| `MISSING_LIMITER_ADDED` | A limiter at -1 dBFS added |
| `NEGATIVE_DELAY_REVERSED_TO_NON_NEGATIVE` | The same for an output that is not a sub |
| `DELAY_CLAMPED_TO_20MS` | More than 20 ms; the alignment is lost |
| `POSITIVE_OUTPUT_GAIN_CLAMPED` | Output gain above 0 dB set to 0 |
| `LIMITER_CLAMPED` | Limiter moved into -12 to -0.1 dBFS |
| `SUBSONIC_HPF_RAISED` | Subsonic high-pass of a ported sub raised or added |

### What happens to a boost

For each output, B is the highest gain of any of its filters. The trim and **every** filter on that output go down by B. With +4.5 dB and
-6 dB on the sub, B is 4.5: the trim falls by 4.5 dB, and the filters become 0 and -10.5 dB. No gain is above 0 dB, and the two filters are
still 10.5 dB apart.

**The sound does not stay the same.** A filter at 0 dB does nothing, so the bump at the highest boost is gone, and the cuts are deeper
compared with frequencies that have no filter. The audit prints the largest deviation: here -7.22 dB, near 52 Hz. The sub is also quieter
against the mains. Take the result as a safe starting point, match the levels, measure, and fit new cuts.

### Audit your own settings

1. Copy [sample_legacy_configs.json](../examples/migration-kit/sample_legacy_configs.json) to a place outside of the checkout. Keep the preset
   that is closest to yours, delete the others and enter your values. The start of the script explains every field.
2. Run the audit on it:

   ```text
   python3 examples/migration-kit/migration_audit.py --input my-legacy.json
   python3 examples/migration-kit/migration_audit.py --input my-legacy.json --json
   python3 examples/migration-kit/migration_audit.py --input my-legacy.json --emit-yaml > my-camilladsp.yml
   ```

3. Read "Check yourself" as carefully as the findings.

The exit status is 0 on success. It is 2 for wrong arguments, an unknown preset, input that is not valid, or a result that the linter does not
pass. **A pass is not permission to play loud:** the linter does not know your drivers, amplifier or room.

## Try it, then share it

1. **Run the 5-minute audit** on your own old EQ. Did it surprise you, or get something wrong? That is worth reporting.
2. **Share your before and after.** Send your garage as a blueprint in a [pull request](https://github.com/blankenshipz/garage-audio/pulls):
   the old settings, the audit result, the room size and a measurement if you have one. Leave out names, addresses and serial numbers.
   [CONTRIBUTING.md](../CONTRIBUTING.md) has the steps, and [the existing blueprints](guides/garage-build-blueprints.md) show the format.
3. **Is your hardware missing?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) for a new migration playbook, with the
   model and a list of the settings it has.

## Related

- [Migration guide and 15-minute quickstart](MIGRATION_AND_15_MIN_QUICKSTART.md): from a text export to a checked configuration
- [Migrating to Garage Audio & how it compares](MIGRATION_AND_COMPARISON.md): costs, maturity and more starting points
- [DSP linter](dsp-linter.md): what is checked, and what is not
- [Commissioning runbook](guides/commissioning-runbook.md): the first power-on
