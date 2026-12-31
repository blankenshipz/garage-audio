# Community Garage Rig Showcase & Benchmark Template

**Built a sound system in your garage, workshop or home gym? Show it, with the numbers from before and after, and with what
went wrong.** This page has a template to copy, offline commands that help you fill it in, a redaction checklist and the
place to post it.

You do not need a finished system. A plan, a half-built rig or an install that got stuck is welcome too, as long as you say
which it is.

| You want to | Go to |
|---|---|
| Know why it helps | [Why share your rig](#why-share-your-rig) |
| Copy the template | [The template](#the-template) |
| Get the numbers | [How to fill it in](#how-to-fill-it-in) |
| Remove private details | [Redaction checklist](#redaction-checklist-mandatory) |
| Post it | [How to submit](#how-to-submit) |

## Why share your rig

Garage Audio is an early project, version 0.1.0, with **one reference installation**. Nobody has reported installing the full
stack on a second machine. One garage cannot show what works in others, so a report from yours is news, **especially if
something did not work**.

| Your report helps with | Where the project stands today |
|---|---|
| **DAC and hardware profiles** | There are [six built-in profiles](hardware-profiles.md#built-in-profiles). Only `behringer-umc1820` is `verified`. The others are `community` (not tested by the maintainers) or `generic` (a fallback) |
| **Room modes and starting points** | The [room examples](guides/garage-build-blueprints.md) use made-up numbers. Real dimensions, next to the peaks that were really there, show where the estimates are off |
| **Hardware compatibility** | [Hardware compatibility](hardware-compatibility.md) covers one interface used on real hardware. A DAC that failed is worth listing as much as one that worked |
| **Docs and tools** | If a step was unclear or an advisor gave a silly answer, the next person will hit it too |

A report changes no profile or preset by itself. It is evidence that a maintainer or contributor can act on.

### What is proven so far

Please read this before you compare your rig with the project's claims:

| Status | What |
|---|---|
| **Reported on real hardware, by the author** | Spotify Connect stereo playback on a Behringer UMC1820. Nothing else |
| **Tested in software only** | Subwoofers, bi-amp, the limiter, measurement sweeps and applying corrections |
| **A porting job** | The full stack, on Linux x86_64 with Docker. No images are published, so you build them yourself |
| **Not supported** | arm64 and hosts that do not run Linux |

The [README status table](../README.md#status) has the details. The offline planners used below need only a checkout and
Python 3.13 or newer: no audio hardware and no installed stack.

## The template

Copy everything inside the block into your issue. Delete the lines that do not apply, and write "not measured" or "not known"
instead of guessing. The text in angle brackets is for you to replace.

````markdown
# <Short title, for example "Two-car woodshop, 2.1, still fighting 55 Hz">

**Stage:** <plan only / partly built / in daily use / gave up at step ...>
**Garage Audio used for:** <offline planners / ops MCP server / dashboard / full stack / not installed>
**Version:** <0.1.0 or a commit id>

## Space and use case

| | |
|---|---|
| Dimensions (L x W x H) | <6.1 x 6.1 x 2.7 m> |
| Walls | <drywall / bare concrete / metal / mixed> |
| Floor | <bare concrete / rubber mats / epoxy> |
| Ceiling and doors | <drywall ceiling, one steel sectional door> |
| Primary activity | <woodworking / wrenching / gym / detailing / hangout> |
| Noise while in use | <dust collector, compressor, fan; dBA at the ear if measured> |
| Where I listen | <bench, 2.5 m from the speakers / all over the room> |

## Hardware

Classes of devices and models only. No serial numbers.

| Part | What | Notes |
|---|---|---|
| Linux host | <class of machine, for example "used mini PC, 8 GB"> | <architecture: x86_64> |
| USB DAC | <model, number of outputs> | <hardware profile id: ...; channels, format, rate> |
| Amplifier | <class, W per channel at the load> | <gain or input sensitivity> |
| Mains | <size, impedance, sensitivity, passive or active> | |
| Sub | <none / size, sealed or ported, port tuning in Hz> | |
| Measurement mic | <none / class of mic, calibration file used: yes or no> | |
| **Total budget** | <amount and currency, new or used> | <what is included> |

Layout: <2.0 / 2.1 / 2.2 / bi-amp>

## Safety envelope

| Setting | My value | Set in, and how I checked it |
|---|---|---|
| Limiter ceiling | <-1 dBFS> | <worker configuration / planned only / own CamillaDSP> |
| EQ cuts, all from -12 to 0 dB | <number of cuts, deepest cut in dB> | |
| Boosts | <none> | |
| Bi-amp tweeter high-pass | <not bi-amped / Hz, 800 or higher> | <minimum crossover in the tweeter's data sheet: Hz> |
| Subsonic high-pass, ported sub | <no ported sub / Hz> | <port tuning: Hz> |
| Play cap | <240 min, or shorter> | <enforced by the stack / not enforced here> |
| Amplifier gain set by | <measured / data sheet / by ear> | |

`lint-dsp check` verdict: <pass / warn / fail / not run>. Checks that were skipped: <names>

## Before and after

**What changed between the two columns:** <moved the sub, added panels, applied cuts. One change at a time, if you can>
**Where the numbers come from:** <measured with ... / estimated from the dimensions / predicted by a planner>
**Same mic position, same volume setting:** <yes / no>

| | Before | After | Measured, estimated or predicted? |
|---|---|---|---|
| Boomy frequency 1 | <55 Hz, +8 dB> | <55 Hz, +2 dB> | |
| Boomy frequency 2 | | | |
| RT60, mid bands | <1.0 s> | <0.7 s> | |
| Usual listening level | <dBA at the ear> | <dBA at the ear> | <meter or phone app> |
| Hiss with music paused | <heard at 1 m> | <not heard at 1 m> | <by ear / calculated> |

**Dips I left alone:** <frequencies; what I moved instead>

**EQ cuts in use:**

| Frequency | Gain (0 dB or less) | Q |
|---|---|---|
| <55 Hz> | <-6 dB> | <4.0> |

**What I heard:** <your own words. Was it a blind comparison? Were the levels matched?>

## The agent prompt that helped

- Problem: <what I wanted to solve>
- Client and model: <...>
- Server switches: <read-only / write, playback or measure on>
- Tools it called: <for example room_response_classify, target_peq_synthesize>
- What I had to correct: <...>

```text
<the prompt, with private details removed>
```

## What did not work, and what is still unverified

- Did not work: <step, message, what I tried>
- Changed to get past it: <...>
- Not verified: <for example "limiter configured, never tested with a signal">
- I would do differently: <...>

## Before posting

- [ ] No IP or MAC addresses, host names, tailnet names, user names, home paths or serial numbers.
- [ ] No passwords, tokens or account names.
- [ ] No calibration, policy or log files. Photos, if any, are checked for labels, screens, plates and location data.
- [ ] Measured, estimated and predicted values are labeled as such.
- [ ] This is not a security vulnerability.
````

## How to fill it in

Run the commands from the root of the checkout. **They only calculate**: they play nothing and apply nothing. The numbers in
the examples are made up, so replace them with yours. Add `--json` to any of them for the full result.

| Section of the template | Command | More |
|---|---|---|
| Boomy frequencies | `room-modes analyze`, `room-modes classify` | [Room acoustics](room-acoustics.md) |
| RT60 | `decay analyze`, `decay compare` | [Room decay](room-decay.md) |
| EQ cuts | `target synthesize` | [Target curves](target-curves.md) |
| Limiter and high-pass filters | `limiter design` | [Limiter advisor](limiter-advisor.md) |
| Clipping and hiss | `gain-staging analyze` | [Gain staging](gain-staging.md) |
| Safety check of a configuration | `lint-dsp check` | [DSP linter](dsp-linter.md) |

### Boomy frequencies

Start with the modes that the dimensions predict:

```sh
python3 -m garage_audio.cli room-modes analyze --length 6.1 --width 6.1 --height 2.7
```

For feet, add `--units ft`. In this square example, length and width share their modes: the axial modes at 28.11, 56.23 and
84.34 Hz each occur twice, and the command warns about it.

These are **predictions**. If you have a measurement as JSON with `freqs_hz` and `db`
([format](target-curves.md#measurement-files)), ask what its peaks and dips probably are. This uses the synthetic example file
of the repository:

```sh
python3 -m garage_audio.cli room-modes classify --length 6.1 --width 6.1 --height 2.7 \
  --measurement examples/measurements/example-2car-garage-raw.json
```

Report the peaks as "boomy frequencies". List the dips separately: a null is fixed by moving the speaker, the sub or the
listener, never by a boost.

### RT60

Without a measurement, estimate it from the dimensions and the surfaces:

```sh
python3 -m garage_audio.cli decay analyze --length 6.1 --width 6.1 --height 2.7 --surface drywall --room-type garage
```

`--surface` takes `concrete`, `drywall`, `furnished` or `treated`. The estimate leaves out furniture, vehicles and openings, so
it can be far from your room. **Label it "estimated".**

With RT60 values per octave band, for example from a measurement program, save them in one file for before and one for after:

```json
{"bands": {"63": 1.4, "125": 1.3, "250": 1.2, "500": 1.1, "1000": 1.0, "2000": 0.9, "4000": 0.8}}
```

```sh
python3 -m garage_audio.cli decay analyze --input before.json --room-type garage
python3 -m garage_audio.cli decay compare --before before.json --after after.json
```

Keep these files outside the checkout, or at least out of your commits.

### EQ cuts

```sh
python3 -m garage_audio.cli target synthesize --target harman-garage \
  --measurement examples/measurements/example-2car-garage-raw.json \
  --min-freq 30 --max-freq 300 --max-bands 4
```

For the example file this proposes three cuts: 55.0 Hz at -8.77 dB, 109.9 Hz at -6.29 dB and 169.5 Hz at -2.75 dB. It prints
a **predicted** result. The "after" column is only "measured" if you applied the cuts and measured again.
`target list` shows the other built-in curves.

### Limiter and high-pass filters

```sh
python3 -m garage_audio.cli limiter design --driver-preset garage_pa_10 --amp-power 100 --amp-gain-db 26
```

`limiter design --list-presets` lists the driver classes. Better are the values from your data sheets, for example with
`--rms-power`, `--impedance` and `--port-tuning-hz`. For a tweeter, give `--tweeter-hpf-hz`; below 800 is refused. For a
ported box, the plan adds a subsonic high-pass if you do not give one with `--subsonic-hpf-hz`.

The result is a proposal. In the template, write the value that is really set, and where.

### Clipping, listening level and hiss

```sh
python3 -m garage_audio.cli gain-staging analyze --dac-preset consumer_2vrms --amp-gain-db 26 \
  --amp-sensitivity 1.4 --speaker-sensitivity 88 --distance-m 2.5
```

This says whether the DAC overdrives the amplifier, and how loud the DAC's own noise is at the seat. In this example, the
amplifier clips from -3.10 dBFS up. The hiss it calculates comes from the DAC only, so also listen: pause the music, keep the
usual amplifier setting and say from which distance you hear hiss.

**The listening level needs a meter at your ear.** No command here can measure it. A phone app is fine if you say so. To see
what a level means over an evening, put yours into the
[hearing safety advisor](hearing-safety-advisor.md#command-line). It is an estimate, not medical advice:

```sh
python3 -m garage_audio.hearing_safety_advisor --music-spl 78 --ambient-preset fan_hvac --duration 180
```

Do not turn the system up to get a more impressive number. A low level is a good result.

### Safety check of a configuration

If you run CamillaDSP, check the configuration you really use, as JSON. With the example file:

```sh
python3 -m garage_audio.cli lint-dsp check examples/measurements/example-2car-garage-tuned-camilladsp.json \
  --speaker-mode 2.1
```

**Name your drivers, or their high-pass is not checked.** The example passes, but `tweeter_highpass` and `subsonic_highpass`
are `skipped`, and skipped does not mean passed.

| You have | Add |
|---|---|
| Bi-amped tweeters | `--speaker-mode biamp` and `--tweeter-channel` for each tweeter output, with `--tweeter-hpf-floor` for a floor above 800 Hz |
| A ported sub | `--ported-sub-channel` and `--port-tuning-hz` |

Post the verdict and the names of the checks. Do not post the configuration before you have read it: it can contain device
names.

### The agent prompt

The [agent prompt library](guides/agent-prompt-library.md) has prompts to start from, such as
[from a measurement to a cut-only bass plan](guides/agent-prompt-library.md#8-from-a-measurement-to-a-cut-only-bass-plan).
Connect [read-only first](guides/agent-prompt-library.md#connect-read-only-first): the write, playback and measure switches of
the ops server are on by default.

These read-only MCP tools match the commands above:

| Command | MCP tool |
|---|---|
| `room-modes analyze`, `room-modes classify` | `room_modes_analyze`, `room_response_classify` |
| `decay analyze`, `decay compare` | `room_decay_analyze`, `room_decay_compare` |
| `target synthesize` | `target_peq_synthesize` |
| `limiter design` | `limiter_design` |
| `gain-staging analyze` | `gain_staging_analyze` |
| `lint-dsp check` | `dsp_lint_check` |

Say what the agent got wrong, too. That is often the more useful half.

## The safety limits to compare with

These are the [hard speaker-safety limits](../README.md#hard-speaker-safety-guarantees) of the supported Docker stack. If you
use your own CamillaDSP or another player, **they are not enforced for you**, so write down what you set yourself.

| Limit | Value |
|---|---|
| Correction EQ | Only cuts: every filter has a gain from -12 to 0 dB |
| Limiter | Always on, last on every routed output, from -12 to -0.1 dBFS (default -1) |
| Bi-amp tweeter high-pass | Mandatory, at 800 Hz or higher. Many tweeters need more: use the data sheet |
| Playback | Stops after 4 hours (240 minutes) |
| Measurement signals | Peak at -12 dBFS or lower |

**A ported sub needs your attention.** The live system does not know that a box has a port. Only the advisors compare the
subsonic high-pass with the port tuning, and only if you give them the tuning. The strictest of them, `limiter design`, wants at
least 0.75 times the port tuning; see [safety invariants](guides/safety-invariants.md#tweeters-and-ported-subs).

**What these limits do not do.** They bound the digital signal, and they are tested in software, not yet on real hardware. They
are not a loudness guarantee. They do not protect a driver from sustained amplifier power or from wrong amplifier settings, and
they do not protect your hearing. A showcase that passes every check is not proof that a system is safe to play loud.

## Redaction checklist (mandatory)

Issues and pull requests are public, and copies can remain after you delete them. Go through this list **before** you post:

- [ ] **Network:** no local or public IP addresses, MAC addresses, network interface names, tailnet names or tailnet addresses.
- [ ] **Names:** no host names, user names, account names, e-mail addresses or device names such as "Sam's phone".
- [ ] **Paths:** no home directory paths. Write `<install-root>` or "the audio host" instead.
- [ ] **Serial numbers:** none, for any device. The output of `scripts/bootstrap-container-audio.py --inspect` and your device
      policy both contain the serial number of the DAC. A model name and the USB `vendor:product` id are fine.
- [ ] **Secrets:** no passwords, tokens, keys, cookies or `.env` files. If one slipped out, revoke it first and edit the post
      second.
- [ ] **Devices:** described by class where possible: "Class D stereo amplifier, 2 x 100 W", not your particular unit. For a
      DAC the model matters, so name it.
- [ ] **Calibration files:** not attached. They usually carry the serial number of the microphone, often in the file name.
- [ ] **Photos:** only if you have checked them for serial labels, screens, license plates, street numbers, faces and the
      location stored in the file. The blueprint form asks for no photos at all.
- [ ] **Logs and prompts:** read line by line. Agent transcripts repeat what the tools returned.
- [ ] **Location:** no street address, and nothing that shows when the garage is empty.

`python3 -m garage_audio.cli support-bundle` writes a diagnostic file with such values masked. It sends nothing, and you still
have to review the file before you attach it.

### If you open a pull request

Run this from the root of the checkout:

```sh
git add -N .
python3 scripts/check-no-host-values.py
```

The script reads the files that Git knows; `git add -N .` makes it see your new ones too. **It only searches for the host values
of the project's author, not for yours.** A pass says nothing about your own addresses and names, so read your diff by eye.

[Never commit host-specific values](../CONTRIBUTING.md#never-commit-host-specific-values) has the full rule and the
placeholders to use. It also says that measurements, calibration files, room photos and profiles from a real installation **do
not go into a commit**, not even your own. Put real before and after numbers in an issue. (A hardware profile for a DAC *model*, without your unit's serial number, is fine.)

## How to submit

Issues have to use a form. Choose the one that fits, and paste the template into the field named here:

| You have | Use | Paste the template into |
|---|---|---|
| Tried to install or port the stack, whether or not it worked | Issue: [Install or hardware report](../.github/ISSUE_TEMPLATE/install_report.yml) | "What happened?" |
| A plan or a build that others can copy and check | Issue: [Garage build blueprint](../.github/ISSUE_TEMPLATE/garage_build_blueprint.yml). It also needs the blueprint JSON, so copy the closest example | "Results and what is built" |
| The same, and you can use Git | Pull request, following [contribute your own garage build blueprint](guides/garage-build-blueprints.md#contribute-your-own-garage-build-blueprint) | Not in a file. Link an issue that has it |
| A DAC that needs its own defaults | Pull request, following [add a profile](hardware-profiles.md#add-a-profile). The status is `community` | Not in a file. Link an issue that has it |
| Something that behaves differently from the documentation | Issue: [Bug report](../.github/ISSUE_TEMPLATE/bug_report.yml) | Only the parts that matter |

The links show the source of each form. To fill one in, open a
[new issue](https://github.com/blankenshipz/garage-audio/issues/new/choose) and choose it by name.

1. Fill in the template. Short and honest is better than complete.
2. Go through the [redaction checklist](#redaction-checklist-mandatory).
3. Choose the form and paste. Read the preview once more, as a stranger would.
4. For a pull request, read [CONTRIBUTING.md](../CONTRIBUTING.md) first, including its
   [checklist](../CONTRIBUTING.md#pull-request-checklist).

There is no gallery of showcases yet, and this is a project without a guaranteed response time.

### Security problems do not go here

If you found a way past a safety limit or an access check, or a leaked secret, **do not put it in a showcase or in any public
issue**. Report it privately, as [SECURITY.md](../SECURITY.md#reporting-a-vulnerability) describes.

If sound started by itself or was much louder than expected, stop the system and switch the amplifier off first. Then report it;
the install report form has a question for it.

## What makes a report useful

- **Label every number** as measured, estimated or predicted. An honest estimate is fine.
- **Change one thing at a time**, and keep the microphone position and the volume setting the same.
- **Match the levels** before you say that "after" sounds better. Louder often seems better. The
  [listening test guide](guides/abx-listening-tests-and-loudness-matching.md) shows how to compare blind.
- **Include what got worse.** A cut that helped the bench may have thinned the bass at the door.
- **Do not rank rigs.** These are different rooms, microphones and methods. The numbers show what changed in one garage, not
  which garage is best.

## Related

- [Quickstart](guides/quickstart.md): what you can run today, with and without hardware
- [Garage build blueprints](guides/garage-build-blueprints.md): five example systems to copy and check
- [Hardware wiring and safety](guides/hardware-wiring-and-safety.md): read it before the first power-on
- [Measurement walkthrough](guides/measurement-walkthrough.md): the measurement workflow with example data
