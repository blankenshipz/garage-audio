# Commissioning runbook: day 0

From wiring with everything switched off to the first sound, the first sweep and the first week. Work from top to bottom and tick
what you have done. **If a step fails, stop there.**

| Step | Question | Can it make sound? |
|---|---|---|
| [1. Offline pre-flight](#1-offline-pre-flight) | Do the policy, the boot configuration and the DSP profile fit together? | No |
| [2. Power-off check](#2-power-off-physical-check) | Does every cable go to the right driver, and is the tweeter protected? | No, everything is unplugged |
| [3. Gain and channels](#3-amplifier-gain-and-channel-identification) | Which output is which speaker? | **Yes, quiet tones** |
| [4. First sweep](#4-microphone-check-and-first-sweep) | Can you trust the measurement? | **Yes, sweeps** |
| [5. Play cap and rollback](#5-play-cap-and-rollback) | Does it stop, and can you go back? | **Yes, music** |
| [6. First week](#6-the-first-week) | Does it still sound the way it did? | Only if you measure |

> **Status.** The commands on this page were run on the templates of the repository. Steps 2 to 6 need hardware, and **nobody has
> completed them for this page**. Only stereo playback has been reported to work on real hardware, on one system.

This page is the order of the day. It does not replace the [install procedure](../operations/install.md), and it links to the pages
with the reasons. Have you not set up power, cables and the host yet? Start with the
[first-time setup checklist](first-time-setup-checklist.md).

## 1. Offline pre-flight

[`preflight_check.py`](../../examples/commissioning/preflight_check.py) reads three files and prints a checklist. It needs Python
3.13 and nothing else: no network, no Docker, no DAC and no PyYAML. **It plays, writes and applies nothing.**

Run the commands on this page in the root of the checkout. First, the templates of the repository:

```sh
python3 examples/commissioning/preflight_check.py \
  --device-policy examples/deploy/docker-device.example.json \
  --boot-config examples/deploy/audio-boot.example.json \
  --dsp-profile examples/dsp-profiles/21-bookshelf-sealed-sub.yml
```

```text
[WARN] device policy: template placeholder, replace before install: identity.vendor, identity.product, identity.serial, identity.alsa_card
[PASS] device policy: valid version 2 structure
[PASS] policy outputs: 3 outputs, sockets 1, 2, 3 (from 1) of 8 channels, layout 2.1
... (shortened)
[PASS] dsp profile: linter verdict PASS (speaker mode 2.1)
... (shortened)
[PASS] channel map: 3 playback channels cover the policy's output sockets 1, 2, 3 (DSP channels 0, 1, 2)
... (shortened)
Pre-flight: PASS
Read-only: nothing was changed and no sound was played.
```

| Exit status | Meaning |
|---|---|
| 0 | `PASS`. Warnings are allowed: read them |
| 1 | `FAIL`: at least one `[FAIL]` line, also for a file that is missing or cannot be read |
| 2 | Usage error |

Add `--json` for a script. Its `verdict` is `PASS` or `FAIL`, and `checks` has the `name`, `status` and `message` of every line.

### Bi-amp

The template policy has three outputs, so it does not fit a bi-amp profile, and the check says `FAIL`. Make a copy with four outputs
and the layout `bi-amp`, outside of the repository:

```sh
work=$(mktemp -d)
python3 - "$work/docker-device.json" <<'PY'
import json, sys
with open('examples/deploy/docker-device.example.json') as file:
    policy = json.load(file)
policy.update(outputs=[1, 2, 3, 4], layout='bi-amp')    # tweeter left, tweeter right, woofer left, woofer right
with open(sys.argv[1], 'w') as file:
    json.dump(policy, file, indent=2)
PY
python3 examples/commissioning/preflight_check.py --biamp \
  --device-policy "$work/docker-device.json" \
  --boot-config examples/deploy/audio-boot.example.json \
  --dsp-profile examples/dsp-profiles/active-biamp-dual-sub.yml
```

This passes with a warning that matters: the profile also feeds two subs, on sockets 5 and 6. **A policy holds at most four outputs,
and the audio worker refuses bi-amp together with a sub.** That profile is only for a CamillaDSP that you run yourself, and nothing
checks the wiring of the two extra sockets.

### What is checked

| Check | Passes if | Whose rule |
|---|---|---|
| `device policy`, `policy outputs` | The structure is valid: 2, 3 or 4 different outputs within the channels of the DAC, and a `layout` for four | `validate_policy`, as in the service |
| `boot config` | Exact keys, valid pins and image ids; every pinned file has an absolute path and a sha256 | `validate_config`, as in the service, and the file entries that the service reads later |
| `play cap` | Nothing to set: the 4-hour cap is in the audio worker and is **not** a key of either file | See [step 5](#5-play-cap-and-rollback) |
| `dsp profile` and the `dsp` lines | The [linter](../dsp-linter.md) does not say `FAIL` | `lint_dsp_config` |
| `dsp limiter range` | Every limiter in use is from -12 to -0.1 dBFS, and nothing behind it raises the level above that | The audio worker. The linter alone accepts 0 dBFS |
| `dsp cut-only EQ` | No EQ filter in use has a gain above 0 dB, even if headroom covers it | The audio worker. The linter alone only warns |
| `channel map` | See below | `hardware_graph`, as in the audio worker |

**The channel rule.** The policy counts sockets from 1 and CamillaDSP counts channels from 0, so socket N is channel N - 1. That gives:

- The profile needs at least as many playback channels as the **highest socket number**, not the number of outputs. The outputs
  `[3, 4, 5]` need five channels.
- It cannot have more channels than the DAC mode in the policy. With fewer you get a warning: the worker always opens all channels of
  that mode, and most DACs accept nothing else.
- Every output of the policy has to get a signal, and the profile may not feed a socket that the policy leaves out. The one exception
  is a policy that already has four outputs: then it is the warning above.
- With the layout `bi-amp`, the **first two outputs are the tweeters**. Each needs a high-pass at 800 Hz or higher.

### Placeholders, and what a pass does not mean

- **A template placeholder such as `<VID>` is a warning** if the rest of the file is valid. That lets you check a plan early. Real
  mistakes still fail, also next to a placeholder. Channels, format and outputs have to be real values.
- **The files that you install must pass the stricter check too.** `python3 scripts/check-host-config` with `--boot-config` and
  `--device-policy` refuses every placeholder in the values that it validates, and with `--installed` it also checks owner and mode:
  [check the candidates](deployment-and-operations.md#check-the-candidates). It does not look at the sha256 of the pinned files, so
  let the pre-flight show no placeholder warning either.
- **`[SKIP]` does not mean passed.** A ported sub is never recognized: the profile does not say that the box has a port. If yours is
  ported, run `garage-audio lint-dsp check` with `--ported-sub-channel` and `--port-tuning-hz`:
  [starter profiles](starter-dsp-profiles.md#check-a-profile).
- **The audio worker does not load your DSP profile.** It builds its own configuration from the
  [audio configuration](../audio-configuration.md), inside the same limits. The profile is what plays only if you run CamillaDSP
  yourself.
- 800 Hz is the floor of the software and **too low for many tweeters**. The data sheet of yours decides.
- The YAML reader knows what CamillaDSP profiles use. It refuses the rest, such as anchors and values like `yes` or `1e3`, instead of
  guessing. A JSON profile works too.

- [ ] The pre-flight says `PASS` for **your** three files, and you decided about every warning.

## 2. Power-off physical check

> **Everything is off and unplugged.** Wait a few minutes before you touch a terminal: amplifiers store energy. Never lift or bypass
> the safety ground of a mains plug.

- [ ] **Polarity.** Plus goes to plus and minus to minus, at both ends of every cable. No loose strand touches the other terminal.
- [ ] **Speaker wire.** Copper, not CCA, and thick enough for its length: there and back at most 5 % of the load. For a 4 ohm speaker
      at 10 m, 14 AWG is enough and 18 AWG is not. [Table and calculation](hardware-wiring-and-safety.md#speaker-cable-and-load).
- [ ] **Load.** The lowest impedance of the speakers is not below the minimum of the amplifier.
- [ ] **Labels.** Both ends of every cable name the output, the amplifier channel and the driver. A second person traced each one from
      the DAC to the driver and compared it with the `outputs` of the policy.
- [ ] **A powered sub** is on its line input, with its gain at minimum, its low-pass fully open and auto-standby off.

Only for active bi-amp:

- [ ] The metal links between the tweeter and woofer terminals are removed.
- [ ] **Each tweeter has a capacitor in series**, in the plus wire: non-polarised, and rated for at least twice the peak voltage of the
      amplifier. It is the only protection that also works when an amplifier fails or thumps. It does **not** replace the high-pass.
- [ ] **The tweeters stay disconnected** until step 3 says otherwise.

This sizes the capacitor. The numbers are an example: enter those of your tweeter and amplifier.

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.passive_crossover_advisor import size_tweeter_protection_cap

report = size_tweeter_protection_cap({'tweeter_impedance_ohm': 8, 'dsp_crossover_hz': 2500, 'amp_rated_w': 100,
                                      'cap_type': 'polypropylene_film'})
print(report['verdict'], report['standard_cap_uf'], 'uF, at least', report['min_cap_voltage_v'], 'V')
PY
```

```text
suitable 16.0 uF, at least 80.0 V
```

More: [protect the tweeters](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters).

## 3. Amplifier gain and channel identification

### Switch on

- [ ] Every amplifier and powered sub is at **minimum** gain. Somebody can reach its power switch at any time.
- [ ] Order: DAC, host, service, and **amplifiers last**. Starting the service can make sound, because an earlier Spotify session can
      [resume by itself](../operations/install.md#9-first-start).
- [ ] Nothing hums loudly, smells or gets hot. Otherwise switch it off.

Amplifiers go on last and off first, always. The DSP cannot stop a thump that the DAC makes.

### Identify every output

On the Docker stack, ask a connected agent for one speaker at a time. The Ops MCP tool is `dsp_identify_speaker`; on the Garage Audio MCP
server it is `speaker_identify`. [Prompt 5](agent-prompt-library.md#5-identify-every-output-supervised) is ready to copy.

- **The level is never above -20 dBFS**, and -30 dBFS by default. The worker chooses the frequency: 60 Hz for a sub, 440 Hz for a main
  speaker, and at least 800 Hz for every driver of a bi-amp system.
- It is refused while music plays, and if the [tuning policy](../operations/install.md#10b-tuning-policy) says `"measurement": false`,
  as the shipped example does.

- [ ] You say which driver you heard. **The software cannot hear it.**
- [ ] Too quiet? Raise the amplifier a little, not the tone.
- [ ] Bi-amp: woofers first, then a cheap test speaker in place of each tweeter. Then switch the amplifiers off, connect the real tweeters
      with their capacitors, and repeat all four: [the exact order](../recipes/bi-amp.md#identify-each-output).
- [ ] Wrong driver? Amplifiers off, correct the cable, start step 2 again. **Do not press Play.**
- [ ] You wrote down which socket plays which driver, and it matches the policy.

### The legacy native installation

It has no identification tones. There, a person opens a short commissioning window for one branch, which plays a clip that you prepared:
at most 3 seconds, with the software master at -60 dB and the other branches muted. A hard timer of 1 to 5 seconds ends it. Repeat it
for each branch only after you confirmed the one before, and never automate it. If it is too quiet to tell, **stop; do not raise the
master**. The command and the conditions: [attended commissioning](../commissioning.md).

## 4. Microphone check and first sweep

- [ ] The microphone has its own calibration file, and points the way that the file expects: straight up for 90°, at the speakers for 0°.
      `measure_calibration_status` shows it as active.
- [ ] You are in the room with a hand near the power switch, wear hearing protection, and warned everybody else.
- [ ] The agent goes in this order: `measure_noise_check` (silent), `measure_level_check`, and only then `measure_sweep`.
- [ ] **No sweep peaks above -12 dBFS.** That is a ceiling, not a target. Without a tuning policy file the worker already stops at
      -18 dBFS, and the shipped example policy sets the same. If the microphone hears too little, raise its preamp gain, not the sweep.

Judge the numbers of your sweep before you use it. **This command calculates; it plays and records nothing:**

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli mic-check sweep \
  --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

```text
Sweep quality: PASS
  [pass] Playback level is -18.0 dBFS, the ceiling is -12 dBFS
... (shortened)
```

- [ ] The verdict is not `FAIL`, and nothing that you need is `skipped`.
- [ ] Repeated sweeps agree within about 1 dB. If not, lower the noise and measure again; do not make EQ from them.

The whole path with its pass criteria is the
[commissioning order L1 to L7](measure-improve-verify.md#commissioning-order-l1-to-l7). More:
[guided measurement](../ops-mcp-measurement.md) and [measurement QA](../measurement-qa.md).

## 5. Play cap and rollback

### First music

- [ ] Press Play at a very low volume, and raise it slowly. Tweeters play only treble, and a sub only bass.
- [ ] Press Stop once and hear that it stops.

### The 4-hour play cap

The audio worker stops playback 4 hours (240 minutes) after it started. A pause does not extend that, and no timer, scene or agent can. A
new Play starts a new 4 hours. **There is nothing to configure:** do not add a key for it to a host file, because an unknown key stops the
start.

- [ ] While music plays, `playback_status` of the Garage Audio MCP server shows `play_cap` with `limit_seconds` 14400, `extendable` false,
      and a `remaining_seconds` that goes down.
- [ ] Once in the first week, let it run out while you are there. The worker stops with `playback_cap_reached`.

With a CamillaDSP of your own, **nothing enforces this cap**.

### Rollback, before you need it

- [ ] You copied [`ROLLBACK.example.md`](../../examples/deploy/ROLLBACK.example.md) out of the repository, to the backup directory, and
      filled in the record. It names your host's values, so keep it private.
- [ ] The images, the host files and the state are backed up, with a second copy on another machine:
      [stop and back up](deployment-and-operations.md#2-stop-and-back-up).
- [ ] You read [go back if you have to](deployment-and-operations.md#4-go-back-if-you-have-to), and know when **not** to roll back:
      `waiting_for_dhcp` and `waiting_for_device` are the router and the DAC.
- [ ] You know that an old device policy is never copied back after a change of the wiring. It can send bass to a tweeter.

On the first installation there is no earlier release. Your way back is then to stop the service, with the amplifiers off first.

## 6. The first week

**On day 0**, when all speakers are right, make the reference: a sweep per channel at the listening position, stored with
`acoustic_history_record`. Note the microphone position, the level and the amplifier setting. Later sweeps mean nothing if one of these
differs.

| When | Do |
|---|---|
| Every day | Listen at your usual volume. Note rattle, hum, a side that is quieter, or an amplifier that is hot |
| After day 1 | Check the terminals with everything off and unplugged |
| Day 3 | The first prompt below |
| Day 7 | The same sweeps as on day 0, then the second prompt |

Daily look, read-only:

```text
Check my garage audio system. Use only read-only tools. Change nothing, and play nothing.

1. Call get_status and diagnostics_analyze. Tell me in one sentence whether something needs me.
2. Call tuning_status and dsp_get_config. Compare the layout, outputs, limiter and crossover with what I wrote down:
   [layout, outputs, limiter in dBFS, crossover]. List every difference.
3. This is what I heard this week: [rattle at low bass, left quieter than right, nothing]. Say what fits and what I can check
   with the amplifiers off.
Never suggest an EQ boost, a weaker limiter or a lower tweeter high-pass.
```

Drift after a week:

```text
Check whether my system drifted since day 0. Use only read-only tools. Do not measure, record or change anything.

1. Call acoustic_history_list. Use the snapshot [label of day 0] as the reference and [label of day 7] as the new one.
2. Call acoustic_history_compare, then acoustic_history_drift with the same reference. Show the largest differences.
3. Call maintenance_drift. Day 0: [80 dB, 0.5 % distortion, noise -78 dBFS, balance 0.2 dB].
   Today, same microphone position and level: [79.6 dB, 0.5 %, -77 dBFS, 0.3 dB].
4. Separate what the room or the temperature explains from what looks like a loose cable or a tired driver.
Do not make up for drift with EQ or gain, and do not take the new values as the new reference.
```

- **One channel that changed alone** is a cable, an amplifier channel or a driver until you know better. Look there before the EQ.
- **A few hertz in the bass** can be the season. [Prompt 13](agent-prompt-library.md#13-seasonal-climate-and-drift-check) checks it.
- Drift is calculated from the numbers that you store. It is only as good as the microphone position.

- [ ] After a week without a surprise: keep the notes, and go on with the [first correction](measure-improve-verify.md).

## Related

- [First-time setup checklist](first-time-setup-checklist.md) and [hardware wiring and safety](hardware-wiring-and-safety.md)
- [Deployment and operations](deployment-and-operations.md) and the [install procedure](../operations/install.md)
- [Safety invariants](safety-invariants.md): every limit, and where it is enforced
- [Agent prompt library](agent-prompt-library.md) and [everyday operations](everyday-operations.md)
- [Troubleshooting](troubleshooting.md) and [sound troubleshooting](sound-troubleshooting.md)
