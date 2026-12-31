# Speaker safety architecture

Should you let an AI agent, a family member or a workshop automation control the amplifiers in your garage?

The usual worries are concrete: a tweeter burned by bass it was never meant to see, a ported sub driven until the cone hits its stop, the
neighbours woken at midnight. Garage Audio does not answer them by asking the agent to be careful. **The limits are in code, below the
agent, and no agent tool can raise them.** An agent that is confused, misled or simply wrong meets the same refusal as anyone else.

This page shows each layer, the file that enforces it, what happens when somebody tries, and how to check it yourself.

> **What this is not.** The limits bound the *digital signal*. They are **not a loudness limit and do not protect your hearing**. They do
> not know your amplifier, wiring or drivers. They are tested in software; the limiter, bi-amp, subs and measuring have **not been confirmed
> on real speakers**, and there has been **no independent safety review**.
> See [what this does not promise](guides/safety-invariants.md#what-this-does-not-promise).

| You want to | Go to |
|---|---|
| Decide whether this fits your system | [Where the protection applies](#where-the-protection-applies) |
| See every limit on one screen | [The layers at a glance](#the-layers-at-a-glance) |
| Know what really happens when things go wrong | [What happens if...](#what-happens-if) |
| Check your own CamillaDSP configuration now | [Audit a configuration before you deploy it](#audit-a-configuration-before-you-deploy-it) |
| Set up a system that others may control | [Before you hand over control](#before-you-hand-over-control) |

## Where the protection applies

There are three situations, and they are not equally protected. This matters more than any single number.

| Situation | What protects the speakers |
|---|---|
| **Docker stack** (the supported deployment) | The **device worker** builds the CamillaDSP configuration itself, checks it, and is the only process that opens the DAC. Clients send a few bounded numbers, never a configuration, a path or a command. The limits hold for every client |
| **Your own CamillaDSP** | Nothing in this project stands between your file and your speakers, unless you run the **DSP linter** on it. It is read-only: it reports, and you decide |
| **Ops MCP server in legacy mode**, writing to a CamillaDSP of your own | [Limits of its own](ops-mcp.md#speaker-protection-limits), and fewer of them: no tweeter high-pass is required, no limiter is added if none is there, **nothing stops the music after 4 hours**, and EQ is cut-only unless `require_approval` is on, which allows boosts up to the configured limit (3 dB by default, 6 dB at most) |

Below, **Live** means enforced by the device worker, and **Linter** means reported by the DSP linter for a file that you give it. The two
are separate. **The worker does not run the linter, and the linter does not look at the running system.**

### Five gates on the live path

A change passes several gates, each written to refuse rather than to guess:

1. **The tool schema.** The gain of an EQ filter has a maximum of 0. A boost is refused, not clamped.
2. **The worker's validation.** `validate_spec` in `garage_audio/audio_config.py` checks every value again, whoever sent it.
3. **The compiler.** `compile_graph` builds the configuration and puts the limiter last. CamillaDSP's own `--check` must accept it too.
4. **The last look.** Just before the DAC opens, `hardware_graph` in `garage_audio/audio_device.py` inspects the *finished* result: outputs,
   headroom, limiter last, tweeter high-pass. If one is missing, the DAC is not opened.
5. **The guardian and the device monitor.** While music plays, `garage_audio/audio_container.py` watches the time, the DAC, the DSP and
   clipping. If the guardian thread itself fails, the worker silences the audio and exits.

## The layers at a glance

| Layer | Limit | Live | Linter |
|---|---|---|---|
| [1. EQ only cuts](#1-eq-and-shelves-only-cut) | Gains at most 0 dB | -12 to 0 dB per filter; trims -24 to 0 dB; at least 6 dB of headroom | The whole chain at most 0 dB at any frequency |
| [2. Limiter](#2-a-limiter-last-on-every-output) | Last on every routed output | -12.0 to -0.1 dBFS, no "off" | Ceiling at most 0 dBFS |
| [3. Test signals](#3-measurement-and-identify-ceilings) | Quiet sweeps and tones | At most -12 dBFS; identify tones at most -20 dBFS | - |
| [4. Tweeter high-pass](#4-tweeter-high-pass-in-a-bi-amp-system) | At least 800 Hz | Required in the bi-amp layout | Checked on outputs that you name |
| [5. Ported sub](#5-subsonic-protection-for-ported-subs) | High-pass at 0.65 x port tuning or higher | **Not checked.** A general 20 Hz high-pass by default | Checked on outputs that you name |
| [6. Delay](#6-delays-are-never-negative) | Never negative | 0 to 20 ms | Negative fails; no 20 ms cap |
| [7. Play cap](#7-the-4-hour-play-cap) | 4 hours (240 minutes) | Always | - |
| [8. Fail-closed stops](#8-stops-that-stay-stopped) | A fault silences the audio | Always | - |

The complete list, with amplifier, mains, rack and mounting rules, is in the [safety invariants](guides/safety-invariants.md#the-table).

## The layers in detail

### 1. EQ and shelves only cut

**Protects against:** clipping, and a woofer or amplifier asked for power it does not have. Filling a dip with +6 dB takes four times the
power.

**Live.** The constants are in `garage_audio/audio_config.py`:

| What | Limit | Constant |
|---|---|---|
| Peaking filters | -12 to 0 dB, Q 0.5 to 10, at most 6 filters per speaker (shelves included) | `EQ_LIMITS` |
| Low and high shelf | -12 to 0 dB, Q 0.4 to 0.7071, at most one of each; no high shelf on a sub | `SHELF_LIMITS` |
| Trim | -24 to 0 dB | `ALIGNMENT_LIMITS['trim_db']` |
| Headroom | -60 to -6 dB, so at least 6 dB is always taken off | `validate_spec`, and again `hardware_graph` |

The shelf Q ends at 0.7071 for a reason: above 1/√2 a shelf overshoots, which is a small boost beside its corner.

**Linter.** `_check_cut_only` in `garage_audio/dsp_linter.py` does not look at single filters. It follows every way from the inputs to each
output, through all gains, mixers and filters, and finds the highest level. So it catches boosts that nobody typed as a boost:

- **A mono sub.** Left and right added at 0 dB each reach +6.02 dB, and fail.
- **A resonant crossover.** A high-pass or low-pass with a Q above 0.7071 peaks near its corner.

| Result | When |
|---|---|
| **Fail** | An output gets above 0 dB (with 0.01 dB of tolerance), or its level cannot be calculated |
| **Warn** | A filter boosts on its own, but a cut elsewhere in the chain covers it. Someone may remove that cut later |

`--max-gain-db` can raise the limit, up to 12 dB. The report then says `max_gain_db is above 0: this chain was not checked to be cut-only.`
The verdict can still be `PASS`, so do not use that option in a safety gate.

**Check it:** `dsp_status` (MCP) shows the accepted filters and the limits in force. For a file, use `garage-audio lint-dsp check`.

### 2. A limiter, last on every output

**Protects against:** peaks without any bound, from a wrong source level, a dropped microphone or a mistake further up the chain.

**Live.** `LIMITER_DB = (-12.0, -0.1)` in `garage_audio/audio_device.py`, with a default of -1 dBFS. There is no "off": 0 dB and `null` are
outside the range. `with_limiter` appends it, and `_protected` later requires it to be the final, unbypassed step on exactly the routed
outputs. Otherwise the worker raises `speaker protection missing` and does not open the DAC. Only the owner's root-owned policy file can move
the ceiling, and only inside that range.

**Linter.** `_check_limiter` fails an output without a limiter, one with a ceiling above 0 dBFS, or one where a later step raises the ceiling
above 0 dBFS. Filters behind the limiter that do not raise it above 0 dBFS give a warning. This is looser than the live range: a file with a
ceiling of 0 dBFS passes the linter, but the worker would never use it.

**Know its limits.** This is a clamp for peaks, not a look-ahead limiter. It distorts while it works, and **it does not stop sustained
power**, which is what overheats a voice coil. Work out a ceiling for your driver with the [limiter advisor](limiter-advisor.md).

**Check it:** `protection.limiter_db` in `dsp_status`, or the `limiter` figure per output in the linter's report.

### 3. Measurement and identify ceilings

**Protects against:** a loud sweep or tone. Test signals are harder on a driver than music, because they hold one frequency at full level.

**Live**, in `garage_audio/audio_measure.py`:

- **Sweeps and tones: -12.0 dBFS or lower** (`HARD_CAP_DBFS`). The owner's policy can only lower it. Without a policy file, the cap is
  -18 dBFS.
- **Tones that identify a speaker: -20.0 dBFS or lower** (`IDENTIFY_MAX_DBFS`). The client names the speaker and the level, and **the worker
  picks the frequency**. In a bi-amp system no output gets a tone below the tweeter floor, not even a "woofer" output. The wiring is what is
  being checked, so it cannot be trusted yet.

A louder request is refused before any sound. A program lasts at most 45 seconds, and a segment that includes the sub stays at or below
300 Hz. The signal goes through the same crossover, headroom and limiter as music. Clipping ends the run.

**Check it:** `limits.measurement_dbfs` in `dsp_status`, or run
`python3 scripts/run-synthetic-tests audio_measure.py speaker_identify.py`. These tests make no sound.

### 4. Tweeter high-pass in a bi-amp system

**Protects against:** bass in a tweeter. In a bi-amped speaker the passive crossover is gone, and the tweeter hangs directly on an amplifier.
Damage can take seconds, at a level that sounds harmless.

**Live.** A `bi-amp` configuration without `tweeter_highpass_hz` is refused. So is one below 800 Hz (`TWEETER_HIGHPASS_MIN_HZ`) or above
8000 Hz. When the DAC is about to open, `_tweeters_protected` checks that the high-pass is the first thing after the router on every tweeter
output; if not, the worker raises `tweeter protection missing`. A bi-amp system that has no configuration yet does not play at all: the
corner is never guessed.

This depends on the owner's device policy saying `bi-amp` and listing the tweeter outputs first. Software cannot see a swapped cable.

**Linter.** It cannot know what is connected either, so **name the tweeters**:

| You give | What the linter does |
|---|---|
| `--tweeter-channel` for each tweeter | Checks each one: a high-pass at 800 Hz or higher on every way to it, and nothing later that undoes it, such as a low shelf |
| Only `--speaker-mode biamp` | Guesses the tweeters from the filters. The verdict is at best `WARN`, and an output that could be an unprotected tweeter fails |
| Neither | The check is `skipped`, and the verdict can still be `PASS`. **Skipped is not passed** |

**800 Hz is a floor, not a recommendation.** Many tweeters need 2000 Hz or more. Take the value from the data sheet, and raise the floor:
`--tweeter-hpf-floor` in the linter, `tweeter_highpass_hz` in the [owner's policy](hardware-profiles.md#set-the-tweeter-floor) on the live
system. Neither can go below 800. For active speakers, also fit
[a capacitor in series with the tweeter](guides/active-biamp-guide.md#2-fit-the-capacitor).

### 5. Subsonic protection for ported subs

**Protects against:** an unloaded cone. Below the tuning of the port, the air no longer holds the cone back. It travels further while you hear
less, until it bottoms out.

**Live: this is a gap you must fill yourself.** The worker does not know whether your sub has a port. It gives every sub a general high-pass
at 20 Hz by default (`protect_sub_hp`), which the owner can set from 10 to 40 Hz or switch off. For a box tuned to 35 Hz, 20 Hz is too low.
Set `sub_highpass_hz` in the policy to suit your box.

**Linter.** `_check_subs` needs two facts from you: `--ported-sub-channel` and `--port-tuning-hz`. It then requires a high-pass at **0.65 times
the port tuning** or higher (`SUBSONIC_SHARE`): 19.5 Hz for a port at 30 Hz. If you name the sub but not the tuning, the check fails. If you
do not name the sub, it is `skipped`.

Read 0.65 as an alarm limit. The enclosure guide recommends
[0.8 times the tuning](guides/subwoofer-enclosure-and-subsonic-protection.md#why-a-ported-sub-unloads).

### 6. Delays are never negative

**Protects against:** a timing plan that cannot exist. Nothing can play a sound before it arrives, so a negative delay means that the
alignment you calculated is not the one you get.

- **Live:** 0 to 20 ms per speaker or sub, `ALIGNMENT_LIMITS['delay_ms']`. Anything else is refused.
- **Linter:** a negative delay fails, in any unit. The linter has no 20 ms limit, because a long delay can be right in a system of your own.

To move a sub 2 ms earlier, delay everything else by 2 ms.

### 7. The 4-hour play cap

**Protects against:** a system that everybody forgot.

`MAX_PLAY = 4 * 3600` in `garage_audio/audio_container.py`. The guardian thread checks it about 20 times a second:

- The time counts from the start of playback. **A pause does not extend it.**
- A pause of more than 10 minutes ends playback by itself (`MAX_PAUSE`).
- At the cap, the worker stops its audio processes, closes the DAC and reports `playback_cap_reached`.
- No tool, timer or scene extends it. A sleep timer can only be shorter.

**What it is not:** a cap per day. A new Play after a stop starts a new 4 hours. The worker cannot tell a person who presses Play from a
playing event that Spotify sends on its own ([startup sound risk](audio-recovery.md#startup-sound-risk-important-activation-prerequisite)).

**Check it:** `audio.status` from the worker has `deadline_remaining`, in seconds.

### 8. Stops that stay stopped

**Protects against:** a system that restarts itself into a state somebody should look at first. There are two levels, and it helps to keep
them apart.

**The worker stops the sound.** `halt()` kills the audio processes, closes the device and stores a reason. It never resumes by itself. The
device monitor runs about every 0.1 seconds:

| Reason | Meaning |
|---|---|
| `device_missing` | The DAC is unplugged or switched off |
| `device_changed` | The device, its connection or the device policy is not the one this playback started with |
| `device_permission` | The device nodes, the policy or the lock have the wrong owner or mode |
| `device_monitor_lost` | No device check was completed for more than 1 second |
| `device_identity_or_dsp_guard_lost` | The check failed in a way that no other code describes |
| `output_clipped` | CamillaDSP counted clipped samples |
| `dsp_volume_violation` | The main volume of CamillaDSP was above 0 dB |

All codes, with the next step for each: [playback fault codes](guides/troubleshooting.md#playback-fault-codes).

**The service stops everything.** `config/system/garage-audio-network.service` owns the containers and has `Restart=no`. It exits with
status 1 for failures that need a person: security, ownership, device identity, policy. Nothing restarts it. The recovery drop-in adds
`RestartForceExitStatus=75`, so only status 75 is retried: a temporary failure while starting, after 60 seconds, at most 4 starts in
30 minutes. The audio containers have `restart: "no"` too.

Some failures are retried *inside* the service, within fixed bounds, such as a lost DHCP lease or a DAC that is switched off when the service
starts. A retry never presses Play. More: [why systemd is not the safety net](audio-recovery.md#why-systemd-restart-is-not-the-safety-net).

**Check it:** `systemctl show garage-audio-network.service -p Restart` should print `Restart=no`.

## What happens if...

### ...an agent asks for +12 dB at 40 Hz?

**It is refused, and nothing changes.** The agent calls `dsp_eq_set` with a gain of 12, and gets the code `out_of_range` with:

```text
filters[0].gain: must be <= 0
```

A request that goes around the tool and reaches the worker fails there as well, with `invalid cut-only correction`. The value is not reduced to
0 dB, so the agent cannot believe that it got its boost. The playing music goes on untouched.

What the agent *can* do is cut other frequencies, or raise the volume. Both are inside the limits, so
[set the amplifier](#before-you-hand-over-control) with that in mind.

**In a CamillaDSP file of your own,** nothing refuses it until you run the linter:

```sh
garage-audio lint-dsp check - <<'JSON'
{"devices": {"samplerate": 48000, "capture": {"channels": 1}},
 "filters": {"bass": {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 40, "q": 1, "gain": 12}},
             "limiter": {"type": "Limiter", "parameters": {"clip_limit": -1}}},
 "pipeline": [{"type": "Filter", "channels": [0], "names": ["bass", "limiter"]}]}
JSON
```

The verdict is `FAIL` and the exit status 1, although there is a limiter:

```text
Violation: Output 0: the chain reaches +12.00 dB at 40 Hz; the limit is 0 dB.
```

### ...the USB DAC gets bumped loose mid-session?

1. The device monitor notices at its next check, about 0.1 seconds later. The reason is normally `device_missing`. If CamillaDSP fails first,
   it can be `owned_child_exited` or `dsp_unreachable`. The result is the same.
2. The worker kills its audio processes, releases the device and goes to `off`. It does not look for another sound card: there is no
   default or fallback device.
3. **Nothing resumes by itself when the plug goes back in.** Playback needs a new Play, and before the DAC opens, its identity, format and
   device nodes are checked again. A different DAC is refused.
4. **The service itself does not exit.** Its status can still say `ready`. Turn the amplifier down, reconnect the DAC, run
   `sudo systemctl restart garage-audio-network.service`, then press Play
   ([the DAC was switched off](guides/everyday-operations.md#the-dac-was-switched-off)).

Every start opens CamillaDSP muted at -90 dB, verifies that, and only then ramps up over 400 ms. **Pulling a plug can still make a thump** in
an amplifier that is on, and no software can prevent that. See
[amplifier sequencing and thump prevention](guides/amp-sequencing-and-thump-prevention-guide.md).

### ...someone forgets music playing in the garage?

**The worker stops it at most 4 hours after it started**, with `playback_cap_reached`. If they paused it instead, it ends after 10 minutes.

- The cap stops the audio in the garage. It does not press pause in Spotify, and a later playing event starts a new 4 hours.
- It does not know the time of day. Music that starts at 22:00 may play until 02:00.

For the neighbours, add a shorter limit: `playback_sleep_timer_set` stops playback after the minutes you choose, and a
[quiet-hours rule](playback-schedules.md) lowers the volume or stops playback at night. **A rule does nothing by itself:** something must call
`schedule_evaluate` with `apply: true` regularly, for example every minute.

### ...someone removes the tweeter high-pass?

**On the live bi-amp system,** there is no value that means "off". A missing corner is refused with
`bi-amp requires an explicit tweeter high-pass`, and one below 800 Hz with `invalid crossover`. If a bug lost the filter later on, the check of
the finished configuration would refuse to open the DAC.

**In your own file,** the linter fails it *if you named the tweeter*. Try the example that ships with the repository:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset missing-tweeter-hpf-fail
```

```text
Violation: Output 0 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
```

That configuration has a limiter everywhere and no boost. It would still send full bass to two tweeters.

### ...an alignment tool suggests -2 ms for the sub?

The worker refuses it with `invalid alignment`. The linter reports `the delay is negative (-2 ms)`, fails, and advises to delay the other
channels instead.

### ...the owner's policy file is damaged?

The worker does not fall back to defaults, because that could silently drop a stricter tweeter floor. It refuses DSP changes, measurements
**and playback** (`tuning_policy_invalid`) until the file is repaired. A file that is *deleted* is different: the defaults apply again, so keep the
directory writable by root only.

## Audit a configuration before you deploy it

This needs Python 3.13 and a checkout of the repository: no DAC, no network, no installation. It plays nothing and changes nothing. If
`garage-audio` is not installed, run `python3 -m garage_audio.cli` from the root of the checkout instead.

### Step 1: a YAML or JSON file, as it is

`garage-audio lint-dsp` reads **JSON only**. CamillaDSP files are usually YAML, and the example script reads both:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config examples/dsp-profiles/active-biamp-dual-sub.yml \
  --speaker-mode biamp --tweeter-channel tweeter_left --tweeter-channel tweeter_right \
  --ported-sub-channel sub_1 --ported-sub-channel sub_2 --port-tuning-hz 28
```

Replace the file, the names and the tuning with your own. A channel is its label in the last mixer, or its number **counted from 0**. Leave out
the options for drivers you do not have. All seven checks pass for this example:

```text
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 800 Hz or above.
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
```

### Step 2: the same check on JSON

```sh
garage-audio lint-dsp check CONFIG.json --speaker-mode biamp \
  --tweeter-channel tweeter_left --tweeter-channel tweeter_right \
  --ported-sub-channel sub_1 --port-tuning-hz 28 --json
```

`--json` prints the complete report, with `verdict`, `safe`, `checks`, `violations` and `warnings`.

### Step 3: compare before you replace

```sh
garage-audio lint-dsp diff BEFORE.json AFTER.json --tweeter-channel tweeter_left --tweeter-channel tweeter_right
```

It judges the new file, and tells you how much louder each output can get and at which frequency, and whether a limiter allows more than before.

### Options in a file, for scripts and agents

`garage-audio dsp-linter` takes one JSON object with the configuration and the options in it:

```sh
garage-audio dsp-linter check request.json --json
```

```json
{
  "config": {"devices": {}, "filters": {}, "mixers": {}, "pipeline": []},
  "speaker_mode": "biamp",
  "tweeter_channels": ["tweeter_left", "tweeter_right"],
  "ported_sub_channels": ["sub_1"],
  "port_tuning_hz": 28
}
```

Put your configuration in `config`; the empty one shown here fails. Agents can use the read-only ops MCP tools `dsp_lint_check`,
`dsp_lint_chain_response` and `dsp_lint_diff`. They check the configuration in the arguments, **not the active one**.

### Exit status

| Status | `garage-audio lint-dsp` and `dsp-linter` | `lint_dsp_config.py` |
|---|---|---|
| 0 | `PASS` or `WARN` | `PASS` or `WARN` |
| 1 | `FAIL`, or a file that cannot be read or is not JSON | `FAIL` |
| 2 | Wrong usage or a refused value | An invalid option, or a file that cannot be read or parsed |

**A warning is also status 0.** To stop a deployment on warnings and skipped checks too, use the
[strict gate](guides/camilladsp-safety-linting-guide.md#a-strict-gate).

### Read the result with care

- **`skipped` means not checked.** Name every tweeter and every ported sub.
- **A pass is not permission to play loud.** The linter does not know your drivers, your amplifier or the volume.
- **The volume fader is not in the file.** A CamillaDSP volume above 0 dB boosts what passed here.
- **What cannot be evaluated fails**, for example FIR coefficients in a file. That is a limit of the linter, not proof of a fault.

## Before you hand over control

The code bounds the signal. These steps bound the rest, and they are what makes "let the agent do it" a reasonable decision:

1. **Set the amplifier so that full volume is safe.** An agent may set the volume anywhere from 0 to 100. The gain knob is the loudness limit
   that no software can move.
2. **Decide what may change.** An agent applies changes **without asking**. With no policy file, DSP changes and measurements are both
   allowed. To forbid them for every client, set `hardware_apply: false` and `measurement: false` in the root-owned policy
   ([example](../config/audio-tuning.example.json), [all options](../SECURITY.md#what-an-agent-can-do)). It does not restrict playback or volume.
3. **Enter what the worker cannot know:** the tweeter floor from the data sheet, and the sub high-pass for your port.
4. **Fit hardware protection:** a series capacitor for each active tweeter, and a switch that cuts the amplifiers.
5. **Commission quietly.** Follow the [commissioning runbook](guides/commissioning-runbook.md), and use the
   [hearing safety advisor](hearing-safety-advisor.md) with a sound level meter for how long is too long.

`dsp_revert` undoes the last DSP change. Volume and playback have no undo.

### Check the limits yourself

You do not have to trust this page. These tests use fakes, open no audio device and need only Python 3.13:

```sh
python3 scripts/run-synthetic-tests audio_config_protection.py audio_measure.py audio_tuning.py
python3 scripts/run-synthetic-tests worker_guard_faults.py dsp_linter.py
```

## Put it to work today

**1. Lint your own CamillaDSP configuration.** It takes a minute, even if you never install anything else:

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/dsp-linter/lint_dsp_config.py --config /path/to/your/camilladsp.yml
```

Then run it again with your tweeters and ported subs named. If it finds something, you found it before your speakers did.

**2. Tell us about your setup.** Garage Audio has run on one installation, so your report counts, also if it stopped halfway. Open an
[install or hardware report](https://github.com/blankenshipz/garage-audio/issues/new?template=install_report.yml), or browse the
[issues](https://github.com/blankenshipz/garage-audio/issues). Was the linter wrong about a good configuration, or silent about a bad one? That is
a valuable bug report. Remove addresses, host names and serial numbers first.

**3. Make it safer.** Check a formula, add a failing example, or confirm a limit on real hardware. Start with
[CONTRIBUTING](../CONTRIBUTING.md), then open a [pull request](https://github.com/blankenshipz/garage-audio/pulls).

**Found a way past a limit?** Stop the sound and [report it privately](../SECURITY.md#reporting-a-vulnerability), not in an issue.

## Related

| Page | What it adds |
|---|---|
| [Safety invariants](guides/safety-invariants.md) | Every limit with its number, scope and code |
| [Architecture and speaker safety](guides/architecture-and-safety.md) | How a request becomes sound |
| [CamillaDSP safety linting](guides/camilladsp-safety-linting-guide.md) | Presets, CI gates and repairs, step by step |
| [DSP linter](dsp-linter.md) | Reference for checks, options and supported filters |
| [Limiter advisor](limiter-advisor.md) | A limiter ceiling and high-pass for your driver |
| [Lifecycle and recovery](audio-recovery.md) | What is retried, and what waits for a person |
| [Security policy](../SECURITY.md) | Threat model, access and private reporting |
