# Hardware wiring and pre-power-on safety

From a box of parts to a first quiet test tone, for a 2.0, 2.1 or active bi-amp system in a garage or workshop: which
topology, which cables, which output drives what, and what to check **before** an amplifier is switched on.

| You want to | Go to |
|---|---|
| Choose a system | [Topologies compared](#topologies-compared) |
| Check a parts list before you buy | [BOM advisor](../bom-advisor.md), or its read-only [dashboard panel](../dashboard.md#hardware-bom-budget--signal-chain-compatibility) (`#bom`) |
| Keep a tweeter alive | [Bi-amp: protect the tweeters](#bi-amp-protect-the-tweeters) |
| Choose and route line cables, or cure hum | [Line cables](#line-cables-in-a-noisy-workshop), [ground loops](#ground-loops-and-the-safety-ground) |
| Get the right signal to the right driver | [DAC levels and channels](#dac-levels-and-channels) |
| Choose speaker cable | [Speaker cable and load](#speaker-cable-and-load) |
| Switch on for the first time | [Pre-power-on checklist](#pre-power-on-checklist) |

> **Only stereo playback has been reported to work on real hardware.** 2.1, bi-amp, the limiter and measuring are tested in
> software only. See [what is verified](#what-is-verified-and-what-is-not).

This page is about wiring and the order of the steps. The [recipes](../recipes/README.md) have the exact configuration of each
layout, and the [hardware blueprints](hardware-setups.md) have parts lists. When the system plays, go on with the
[DSP workflow](dsp-workflow-end-to-end.md).

## Before you start

The commands need a checkout and Python 3.13 or newer, but no audio hardware and no network. **They calculate and check; they
play nothing and apply nothing.** Run this once in the checkout, in bash or zsh. It defines the command for this terminal and
moves to a practice directory outside the repository:

```sh
repo="$PWD"
garage-audio() { PYTHONPATH="$repo" python3 -B -m garage_audio.cli "$@"; }
mkdir -p ../garage-audio-wiring
cd ../garage-audio-wiring
```

For a single command, `PYTHONPATH=. python3 -B -m garage_audio.cli ...` in the checkout does the same. The numbers are
examples: replace them with those of your data sheets. Some output is an excerpt; `... (shortened)` marks lines left out in the middle.

## Topologies compared

| | 2.0 stereo | 2.1 with a sub that has its own amplifier | Active bi-amp, 4 channels |
|---|---|---|---|
| **Drivers** | Two passive or powered speakers | The same, and one sub | Two 2-way speakers, every driver on its own channel |
| **DAC outputs** | 2 | 3 | 4, on one device |
| **Amplifier channels** | 2 | 2, and the one in the sub | 4, preferably the same model |
| **Output order in the policy** | left, right | left, right, sub | **tweeter** left, **tweeter** right, woofer left, woofer right |
| **Crossover in the DSP** | None | High-pass for the mains, low-pass for the sub, 80 Hz by default | **Tweeter high-pass, mandatory, 800 Hz or higher**, and a woofer low-pass |
| **What a wiring mistake does** | Swapped sides, thin bass | The sub gets no bass or a main gets only bass | **Bass destroys a tweeter in a moment** |
| **Choose it if** | You start, or are not sure | You want real bass and less strain on small mains | You know the drivers, and the passive crossover can be bypassed |
| **Tested on real hardware** | Yes, playback on one system | No | No |
| **Recipe** | [Stereo](../recipes/stereo-2.0.md) | [2.1](../recipes/sub-2.1.md) | [Bi-amp](../recipes/bi-amp.md) |

- **A powered sub is the simple form of "its own amplifier".** Use its line or LFE input, never the speaker-level input, for a
  DAC output. A passive sub needs a separate amplifier channel with its own level control; the recipe does not cover that.
- **Set the sub's own controls first:** gain at minimum, low-pass fully open or bypassed, phase 0, auto-standby off. Otherwise
  two crossovers work in a row.
- **Bi-amp together with a sub is not supported** by the Docker stack. A layout has at most four outputs. See
  [what is not supported](../recipes/README.md#not-supported).

## Bi-amp: protect the tweeters

A passive crossover keeps bass away from the tweeter. Active bi-amping takes it out, and from then on the DSP and your wiring do
that job. Use every layer:

1. **The high-pass in the DSP is mandatory, at 800 Hz or higher.** There is no default: without one, the Docker stack refuses to
   play a bi-amp system, and no option turns it off. **800 Hz is too low for many tweeters.** Look up the lowest crossover
   frequency that the maker allows, and [set it as the floor](../hardware-profiles.md#set-the-tweeter-floor) in the root-owned
   policy. Lower values are then refused, whoever asks.
2. **A capacitor in series with each tweeter.** The software does not need or check it, but it is strongly recommended, above all
   for the first bring-up: it is the only layer here that also works when an amplifier fails, thumps or gets the wrong cable. It
   blocks direct current and weakens bass by only 6 dB per octave, so it **does not replace the high-pass**.
3. **Remove the metal links** (bi-wire links) between the tweeter and woofer terminals. With the links in place, two amplifier
   outputs are connected together, which can destroy both, and the tweeter gets the woofer signal.
4. **Know what is behind the terminals.** In many speakers the passive crossover stays in the circuit without the links. It then
   adds to the one in the DSP.
5. **Tweeters stay disconnected** until every output has been identified with a cheap test speaker.

If you use a CamillaDSP configuration of your own instead of the Docker stack, nothing enforces the first point for you.

### Size the capacitor

Aim about two octaves below the crossover. With *f* in Hz, *R* in ohms and *C* in farads:

```text
C = 1 / (2 x pi x f x R)
```

| Crossover | Two octaves below | Tweeter | Capacitor |
|---|---|---|---|
| 2400 Hz | 600 Hz | 8 ohm | About 33 microfarads |
| 2400 Hz | 600 Hz | 4 ohm | About 66 microfarads |

Use a **non-polarised** type that is rated for the voltage of the amplifier, and put it in the plus wire. The impedance of a real
tweeter is not constant, so this is a starting point; if in doubt, ask the maker. More:
[protect the tweeters first](../recipes/bi-amp.md#protect-the-tweeters-first).

## Line cables in a noisy workshop

Motors, compressors, welders, dimmers, and fluorescent or cheap LED lights all put noise on the mains and into the air. The cables between
the DAC and the amplifiers pick it up most easily, because their signal is small and gets amplified.

| Connection | Carries | Good for |
|---|---|---|
| **Balanced:** XLR, or TRS (three contacts) | The signal twice, on two wires; the input keeps only the difference, so noise that reaches both wires cancels | Long runs, and any run near motors or mains cables. **First choice if both ends have it** |
| **Unbalanced:** RCA, or TS (two contacts) | One signal wire; the shield is also the return path | Short runs, about 2 m, between devices on the same power strip |

- **It is balanced only if both ends are.** A TRS socket on one end and RCA on the other is an unbalanced connection.
- **To go from a balanced output to an RCA input**, use a cable or adapter that the manual of the DAC allows. Some outputs
  must not have the cold contact shorted to ground. The level can drop by half, which is 6 dB. In a bad case, use a line
  isolation transformer.
- **A headphone lead is not a balanced cable.** A stereo jack carries left and right on the same three contacts.
- **Never connect an amplifier's speaker output to a line input**, and keep phantom power (48 V) off everything but the
  microphone that needs it.

The [cabling advisor](../cabling-advisor.md#interconnect-run) compares RCA with balanced XLR for your run: the treble it loses, and its
hum risk near mains wiring.

### Route them

- Keep line cables away from mains cables, motors and lamp ballasts: 30 cm is a good rule of thumb. If they must cross, cross at a
  right angle.
- Do not run line, speaker and mains cables in one bundle or conduit. Do not coil up spare cable next to a power supply.
- Put the DAC near the amplifiers. **Long speaker cables pick up far less trouble than long line cables**, but need
  [enough copper](#speaker-cable-and-load).
- Give the audio devices one outlet, and the compressor and other large motors another circuit. Do not overload a power strip.
- Keep cables off the floor and away from hot, sharp and moving things. Relieve the strain at both ends. Keep electronics dry and
  free of metal dust.

### Ground loops and the safety ground

A ground loop exists when two devices are connected twice: by the shield of a line cable, and by the safety ground (protective
earth) of their mains plugs. A small current flows around the loop, and you hear it as hum at 50 or 60 Hz, or as a buzz above it.

> **Never lift, cut, tape over or bypass the safety ground pin of a mains plug to cure hum.** No "cheater" adapter either. If a
> live wire touches the metal case of an amplifier, that pin lets the breaker trip. Without it, the case, and every device
> connected by a shield, can be live and **kill** you. No sound problem is worth that.

Break the loop in the **signal** path, or avoid it:

1. Plug the DAC, the host and all amplifiers into the same outlet or power strip, within its rating.
2. Use balanced connections, or shorter cables.
3. Put a line isolation transformer into the line cable of the device that hums.
4. If it still hums, find the source: [step by step](sound-troubleshooting.md#hum).

A device that hums only with its ground lifted is not fixed, it is dangerous. If an outlet has no working ground, or a breaker or
residual-current device (RCD or GFCI) trips, stop and ask an electrician.

## DAC levels and channels

### Match the levels

A professional interface can deliver several times the voltage that an amplifier needs. Take the output level of the DAC and the
input sensitivity of the amplifier from the data sheets:

```sh
garage-audio gain-staging analyze --dac-preset studio_interface_16dbu --amp-sensitivity 1.4
```

```text
  Amplifier input  1.400 Vrms (+5.14 dBu) for full power: CLIPS from -10.86 dBFS up (10.86 dB too much)
... (shortened)
Recommended: digital trim -10.86 dB, limiter ceiling -10.86 dBFS
  - Set the analog pad to -10.86 dB. This also lowers the hiss.
```

With an inline pad of 12 dB:

```sh
garage-audio gain-staging analyze --dac-preset studio_interface_16dbu --amp-sensitivity 1.4 --analog-pad-db -12
```

```text
  Amplifier input  1.400 Vrms (+5.14 dBu) for full power: no clipping, 1.14 dB of margin
```

`analyze` exits with 0 even if it finds clipping, so read the line. More: [gain staging](../gain-staging.md).

### Give every driver its own channel

Write the plan down before you plug anything in. For bi-amp, this uses the output order of the Docker stack, tweeters first:

```sh
garage-audio gain-staging matrix --topology biamp_2way --dac-channels 4 --index-base 1 \
  --map-json '{"tweeter_left": 1, "tweeter_right": 2, "woofer_left": 3, "woofer_right": 4}'
```

```text
Channel matrix biamp_2way on a DAC with 4 channels. Nothing was applied.
  woofer_left    DAC channel 2 (output 3 counted from 1), from left 0.00 dB
  woofer_right   DAC channel 3 (output 4 counted from 1), from right 0.00 dB
  tweeter_left   DAC channel 0 (output 1 counted from 1), from left 0.00 dB, needs a high-pass of at least 800 Hz
  tweeter_right  DAC channel 1 (output 2 counted from 1), from right 0.00 dB, needs a high-pass of at least 800 Hz
Safety audit: passed
Warning: Tweeters on DAC channels 0, 1 (counted from 0): each needs a high-pass of at least 800 Hz before anything is played. The mixer preview does not contain one.
```

**"Passed" is about the channel plan only.** The matrix contains no high-pass and no limiter. A channel that is used twice is
refused with exit status 2:

```sh
garage-audio gain-staging matrix --topology biamp_2way --dac-channels 4 --index-base 1 \
  --map-json '{"tweeter_left": 1, "tweeter_right": 1, "woofer_left": 3, "woofer_right": 4}'
```

```text
garage-audio gain-staging matrix: channel_map: tweeter_left and tweeter_right are both on channel 1 [channel_collision]
```

Three traps:

- **Counting.** The labels on a DAC, the device policy and an audio configuration count from **1**. CamillaDSP and
  `garage-audio lint-dsp` count from **0**. The planner takes both, with `--index-base`.
- **Order.** Without a map, this planner puts the woofers first. The `bi-amp` layout of the Docker stack lists the tweeters first.
- **Sockets.** A USB channel is not always the socket with the same number. Some interfaces mirror outputs 1 and 2 to the
  headphones, or have a mixer of their own. Check the manual, and switch direct monitoring off.

On a DAC with spare outputs, you can keep tweeters off outputs 1 and 2 in your policy: other software usually plays full-range
sound there.

### The device policy

On the Docker stack, one root-owned file says which DAC may be opened and which output drives which speaker:
`/etc/garage-audio/docker-device.json`. No agent or tool can change it, and a configuration for other outputs is refused. For a
bi-amp system it looks like this, with your own values for the placeholders:

```json
{"version": 2,
 "identity": {"vendor": "<VENDOR_ID>", "product": "<PRODUCT_ID>", "alsa_card": "<CARD_ID>", "pcm": 0, "serial": "<SERIAL>"},
 "capabilities": {"channels": 4, "format": "S32_LE", "samplerate": 48000},
 "device_uid": 1002, "device_gid": 1003, "outputs": [1, 2, 3, 4], "layout": "bi-amp",
 "profile_id": "generic-usb-multichannel"}
```

- **Do not write it by hand.** The bootstrap script inspects the DAC and writes the file:
  [set up your DAC](../hardware-profiles.md#set-up-your-dac).
- **Four outputs need a `layout`**, because four numbers do not say which ones drive tweeters. `2.2` in place of `bi-amp` sends
  midrange and upper bass to the tweeters.
- **The policy is your statement, not a test.** The software cannot see your cables.
- **Stop the service and switch the amplifiers off before you rewire**, then
  [change the layout](../hardware-profiles.md#changing-the-speaker-layout) in that order.
- It contains your serial number: remove that before you share the file. Which values are read from the file, and how they are
  checked: [host configuration](../operations/host-config-migration.md#2-etcgarage-audiodocker-devicejson-root-owned-not-groupworld-writable).

### Label and verify

1. Label **both ends** of every line and speaker cable with output, amplifier channel and driver, such as `3 / amp 3 / woofer L`.
2. Trace every cable by hand from the DAC to the driver and compare it with the policy. Let a second person read it out.
3. Confirm each output with a quiet tone, one at a time: [identify the drivers](#4-identify-every-driver). Only that proves the
   mapping.
4. Take a photo of the finished wiring. Repeat step 3 after every change.

## Speaker cable and load

- [ ] **Thick enough for its length.** Aim for a cable resistance, there and back, of at most 5 % of the load. A smaller AWG
      number is a thicker cable.
- [ ] **Copper, not CCA.** Copper-clad aluminium has 60 % more resistance at the same gauge.
- [ ] **The load is allowed.** The lowest impedance of the speakers must not be below the minimum of the amplifier. That always
      fails, and cable resistance does not count as protection.
- [ ] **Plus to plus, minus to minus**, and no loose strands that can touch the other terminal.
- [ ] **Minus terminals of different amplifier channels are not joined**, and none is connected to ground, unless the manual of
      the amplifier allows it.
- [ ] **Speaker cable, never a mains or instrument cable**, and no connector that fits a mains outlet.
- [ ] **A CL2 or CL3 jacket for every concealed run**, in a wall or above a ceiling. That is the usual rule in the US; your local
      code prevails.

The [cabling advisor](../cabling-advisor.md#speaker-run) checks the gauge, the conductor and the jacket of a run, from Python only.
[Recipe 17](use-cases.md#17-long-garage-speaker-wire--interconnect-run-check) is an example.

**The cable limits the damping factor.** An amplifier with a damping factor of 100 (at 8 ohm) has an output impedance of only
0.08 ohm, and a long thin cable adds several times that. The effective damping factor is
`load / (amplifier output impedance + cable resistance)`. Below about 10, the amplifier controls the bass less well, and the
frequency response follows the impedance of the speaker.

There is no `garage-audio` command for this. Use the [dashboard panel](../dashboard.md#amplifier-matching-and-cable-loss), the
agent operations of [amplifier matching](../amp-matching.md), or Python. Here, 10 m to a 4 ohm speaker:

```sh
PYTHONPATH="$repo" python3 -B - <<'EOF'
from garage_audio.amp_matching import calculate_cable_loss, evaluate_amp_matching

for awg in (18, 14, 12):
    report = calculate_cable_loss(awg, 10, load_impedance_ohm=4)
    cable = report['cable']
    print(f"{awg} AWG  {cable['resistance_ohm']:.2f} ohm  {cable['resistance_pct_of_load']:4.1f} % of the load  "
          f"{cable['power_loss_db']:.2f} dB  damping {cable['effective_damping_factor']:4.1f}  {report['verdict']}")

amplifier = {'min_rated_impedance_ohm': 4, 'rated_power_8ohm_w': 100, 'rated_power_4ohm_w': 180}
speakers = [{'nominal_impedance_ohm': 8, 'rms_power_w': 80, 'sensitivity_db_1w1m': 88, 'count': 2}]
system = evaluate_amp_matching(amplifier, speakers, wiring='parallel', cable={'awg': 12, 'length': 10})
print(system['verdict'], system['violations'])
EOF
```

```text
18 AWG  0.42 ohm  10.5 % of the load  0.87 dB  damping  8.0  warn
14 AWG  0.17 ohm   4.1 % of the load  0.35 dB  damping 16.3  pass
12 AWG  0.10 ohm   2.6 % of the load  0.22 dB  damping 21.7  pass
fail ['The load drops to 3.20 ohm, below the 4 ohm minimum of the amplifier. The amplifier can overheat or shut down.']
```

The last line is two 8 ohm speakers in parallel on an amplifier for 4 ohm or more. The minimum of the speakers was not given, so
the planner assumes 0.8 times the nominal value. If the data sheet states a higher one, enter it.

## Pre-power-on checklist

Work from top to bottom. **If a step fails, stop there.** Print it if that helps.

### 1. Everything off

- [ ] Amplifiers and powered subs are **off and unplugged** while you touch any cable.
- [ ] Every level control is at **minimum**.
- [ ] Every mains plug has its safety ground. No adapter lifts it.
- [ ] Wiring, labels and policy agree. Bi-wire links are removed for bi-amp.
- [ ] **Bi-amp: the tweeters are disconnected.**
- [ ] Somebody can reach the power switch of the amplifiers at any time.

### 2. Lint the configuration

Check that the filters are there before a signal is. Save the [bi-amp example](../recipes/bi-amp.md#example-configuration),
shortened here, and turn it into a CamillaDSP configuration with the compiler of this project:

```sh
cat > biamp.json <<'EOF'
{
  "schema": 2,
  "layout": "bi-amp",
  "outputs": {"high_left": 1, "high_right": 2, "low_left": 3, "low_right": 4},
  "headroom_db": -9,
  "crossover": {"tweeter_highpass_hz": 2500, "woofer_lowpass_hz": 2500, "type": "LR4"}
}
EOF
PYTHONPATH="$repo" python3 -B - <<'EOF'
import json
from garage_audio.audio_config import compile_graph

with open('biamp.json') as file:
    graph = compile_graph(json.load(file), '/unused', channels=4)
with open('graph.json', 'w') as file:
    json.dump(graph, file, indent=2)

# What a careless edit does: the crossover of the tweeters is gone.
graph['pipeline'] = [step for step in graph['pipeline'] if 'tweeter_hp_0' not in step.get('names', [])]
with open('unsafe.json', 'w') as file:
    json.dump(graph, file, indent=2)
EOF
```

**Name the tweeter outputs**, counted from 0, and raise the floor to the minimum of your tweeter, here 2000 Hz:

```sh
garage-audio lint-dsp check graph.json --speaker-mode biamp \
  --tweeter-channel 0 --tweeter-channel 1 --tweeter-hpf-floor 2000
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0: peak -9.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 2500 Hz
  Output 1: peak -9.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 2500 Hz
  Output 2: peak -9.00 dB at 1 Hz, limiter -1 dBFS
  Output 3: peak -9.00 dB at 1 Hz, limiter -1 dBFS
Verdict: PASS
... (shortened)
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 2000 Hz or above.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Read-only: nothing was changed and no sound was played.
```

The one without the tweeter high-pass fails, with exit status 1:

```sh
garage-audio lint-dsp check unsafe.json --speaker-mode biamp --tweeter-channel 0 --tweeter-channel 1
```

```text
Verdict: FAIL
... (shortened)
  fail     tweeter_highpass
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Violation: Output 0 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
Violation: Output 1 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
Recommended:
  - Give every tweeter a high-pass at or above the floor, after the last mixer.
```

**Do not connect a tweeter to a configuration that fails.** The linter reads a file, not the running system, and it believes what
you say about the outputs. On the Docker stack, the device worker builds the configuration itself and does not open the DAC if the
high-pass or the limiter is missing. With a configuration of your own, this check is up to you. All checks:
[DSP linter](../dsp-linter.md).

### 3. Power up, amplifiers last

- [ ] **The limiter is armed.** It is the last step on every output, and the linter shows its ceiling. The default of -1 dBFS
      protects no particular driver: [work out your own](dsp-workflow-end-to-end.md#5-calibrate-the-limiter).
- [ ] Switch on the DAC, then the host, then start the service. **Starting it can make sound**: an earlier Spotify session can
      [resume by itself](../operations/install.md#9-first-start).
- [ ] The DAC was found, and `dsp_status` shows the right layout, outputs and, for bi-amp, tweeter high-pass. Bi-amp stays silent
      until you apply a configuration.
- [ ] Nothing is playing.
- [ ] **Amplifiers on last**, at minimum, one at a time. Listen for thumps, hum and hiss. If something smells, hums loudly or gets hot,
      switch it off.

**Amplifiers and powered subs go on last and off first, always.** DACs and hosts can thump when they start, stop or lose power,
and that noise does not pass through the DSP: neither the high-pass nor the limiter can stop it.

### 4. Identify every driver

`speaker_identify` plays three short tones on one driver, at -30 dBFS by default and **never above -20 dBFS**. The worker
chooses the frequency: 60 Hz for a sub, 440 Hz for a main speaker, and at least 800 Hz for **every** driver of a bi-amp system.

- [ ] Ask the agent for one driver at a time, and say which one you heard. The software cannot hear it.
- [ ] Too quiet? Raise the **amplifier** a little, not the tone.
- [ ] **Bi-amp:** woofers first. Then a cheap full-range speaker in place of each tweeter. Then amplifiers off, connect the
      real tweeters with their capacitors, and run all four again:
      [the exact order](../recipes/bi-amp.md#identify-each-output).
- [ ] Wrong driver? Amplifiers off, correct the cable, start again. **Do not press Play.**

The tuning policy can refuse these tones: the shipped example has `measurement` set to `false`. See
[the tuning policy](../operations/install.md#10b-tuning-policy).

### 5. First music, first sweep

- [ ] Press Play at a very low volume, and raise it slowly. Tweeters play only treble, the sub only bass.
- [ ] **A sweep peaks at -12 dBFS or lower.** That is a ceiling, not a target: without a tuning policy file the worker already
      stops at -18 dBFS. Start lower, and raise the preamp of the microphone instead of the sweep.
- [ ] Stay in the room during every sweep, with a hand near the power switch. Warn others, and protect your ears.
- [ ] Playback stops after 4 hours by itself. No timer, scene or agent extends that; a new Play starts a new 4 hours.

When you finish: **amplifiers off first**, then the rest.

## What the limits do and do not cover

| Limit | Value | What it cannot do |
|---|---|---|
| EQ and trims | Only cut, 0 dB at most | Stop you from turning the amplifier up |
| Sweeps | -12 dBFS at most | Know how loud that is in your room |
| Identification tones | -20 dBFS at most | Tell which speaker played |
| Bi-amp tweeter high-pass | 800 Hz at least, or your higher floor | Know what your tweeter needs, or stop a fault in an amplifier |
| Limiter | Always last, -12 to -0.1 dBFS on the worker | Stop sustained power: it clips peaks |
| Delays, also for the sub | 0 ms or more, never negative | |
| Play time | 4 hours | Protect your hearing |

Every limit and where it is enforced: [architecture and speaker safety](architecture-and-safety.md#the-limits).

## What is verified and what is not

- **On real hardware:** stereo playback, on one reference system with one model of DAC. Nothing else.
- **In software only**, with fakes and synthetic data: 2.1 and bi-amp, the tweeter high-pass, the limiter, the identification
  tones and measuring. None of it has been confirmed with speakers.
- **On this page:** every command with output was run on example values. They prove the calculation, not your wiring.
- **General electrical practice**, not tested by this project: the advice on cables, distances, routing, grounding and
  capacitors. The manuals of your devices and your local electrical rules come first.

More: [what this does not promise](architecture-and-safety.md#what-this-does-not-promise).

## Where next

- Before you buy: the [BOM advisor](../bom-advisor.md) and its [`#bom` panel](../dashboard.md#hardware-bom-budget--signal-chain-compatibility), with
  [recipe 18](use-cases.md#18-hardware-bom-signal-chain-compatibility--budget-pre-purchase-check)
- Before you pull cable: the [cabling advisor](../cabling-advisor.md)
- [DSP workflow from placement to backup](dsp-workflow-end-to-end.md), and the read-only dashboard panels for
  [stereo imaging](../dashboard.md#stereo-imaging-early-reflections--comb-filtering) (`#imaging`) and
  [phase and polarity](../dashboard.md#phase-polarity--crossover-group-delay) (`#phase`)
- When it plays: the [maintenance advisor](../maintenance-advisor.md), for drift from a baseline and the tasks that are due
- [Recipes](../recipes/README.md): configuration and first power-on for each layout
- [Hardware compatibility](../hardware-compatibility.md): what to check before you buy a DAC
- [Sound troubleshooting](sound-troubleshooting.md): start from what you hear
