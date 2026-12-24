# Active bi-amp crossover and tweeter protection

How to plan a 2-way speaker with one amplifier channel for each driver: crossover, trims, the capacitor in front of each tweeter, limiters,
channel order and the first power-on. A small script does the calculation and checks the result.

> **Status:** the numbers on this page are calculated from example values. **Nothing here was played on speakers or loaded into
> CamillaDSP**, and bi-amp is [not tested on real hardware](../recipes/bi-amp.md) by the maintainers. **A mistake can destroy a tweeter in a
> moment.**

| You want to | Go to |
|---|---|
| Know why a tweeter needs two protections | [Why bi-amp, and what can go wrong](#why-bi-amp-and-what-can-go-wrong) |
| Calculate your system | [Run the design script](#1-run-the-design-script) |
| Buy the capacitor | [Fit the capacitor](#2-fit-the-capacitor) |
| Know which output drives what | [Map the channels](#3-map-the-channels) |
| Check a configuration file | [Lint before any sound](#4-lint-before-any-sound) |
| Switch on | [First power-on](#5-first-power-on) |
| Let an agent check it | [Ask an agent](#ask-an-agent) |

Files: [`design_biamp_system.py`](../../examples/biamp/design_biamp_system.py), Python 3.13 without other packages, and
[its tests](../../examples/biamp/test_biamp_example.py). The script only prints text: it plays, writes and applies nothing.

## Why bi-amp, and what can go wrong

In a garage, active bi-amping has real advantages:

- **The level of each driver is set in the DSP.** An efficient horn tweeter comes down to the woofer with a trim, without resistors that
  get hot.
- **A steep crossover that you can change.** 24 dB per octave, and a new frequency needs no new parts.
- **Each driver has its own amplifier channel**, and with a CamillaDSP of your own also its own limiter ceiling. If bass clips the woofer channel, the tweeter channel stays clean.

The price: the passive crossover that kept bass away from the tweeter is gone. **A bare tweeter on an amplifier needs both of these:**

| Protection | Stops | Does not stop |
|---|---|---|
| **High-pass in the DSP**, 24 dB per octave | Bass in the music, on the outputs that you named as tweeters | A swapped cable, another program on the DAC, thumps at power-on, DC from a faulty amplifier |
| **Capacitor in series** with the tweeter | DC. It also weakens thumps and misrouted bass, by 6 dB per octave | Sustained misrouted music at a high level. It is too gentle to be the crossover |

Think of the capacitor as a hardware fuse for DC, boot pops and wrong wiring. Unlike a real fuse, it does not cut the signal off, so it
**never replaces the high-pass**.

**How low may the high-pass go?** The highest of these three counts:

1. **800 Hz**, the floor of this project for any tweeter
2. **Twice the resonance** of the tweeter: `max(800, 2 * fs_hz)`
3. **The lowest crossover that the maker allows**, at your slope. No program here knows it: look it up

For a dome tweeter with a resonance of 900 Hz, the second gives 1800 Hz. 800 Hz would be far too low.

## 1. Run the design script

Run every command from the root of the checkout. With no options, the script uses example values, and says so:

```sh
python3 examples/biamp/design_biamp_system.py
```

A part of the output:

```text
== Crossover (DSP) ==
Requested         2000 Hz
Tweeter floor     1800 Hz: the higher of 800 Hz and 2 x 900 Hz
Crossover         2000 Hz, LR4, 24 dB per octave
Trims             woofer 0.0 dB, tweeter -4.0 dB
Tweeter polarity  normal

== Protection capacitor (one in series with each tweeter) ==
Capacitor         20 uF, polypropylene_film
Voltage rating    63 V, at least 56.6 V
Corner            995 Hz, -0.96 dB at the crossover
Verdict           suitable
It blocks DC and weakens thumps and misrouted bass. It never replaces the high-pass in the DSP.

== Limiters (last filter of each output) ==
Tweeter           -9.98 dBFS, set by the thermal limit, for 40 W into 8 ohm
Woofer            -8.00 dBFS, set by the amplifier limit, for 80 W into 8 ohm
... (shortened)
Verdict: PASS
```

### Use your own values

Here for a 1-inch compression driver and a 10-inch PA woofer:

```sh
python3 examples/biamp/design_biamp_system.py \
  --crossover-hz 1600 --tweeter-fs-hz 500 --tweeter-f-low-hz 1200 --woofer-f-high-hz 2500 \
  --tweeter-impedance-ohm 8 --tweeter-sensitivity-db 107 --tweeter-rms-watts 40 \
  --woofer-impedance-ohm 8 --woofer-sensitivity-db 95 --woofer-rms-watts 200 \
  --amp-watts 100 --amp-gain-db 29 --dac-vrms 1.23
```

```text
Trims             woofer 0.0 dB, tweeter -12.0 dB
... (shortened)
Capacitor         24 uF, polypropylene_film
Voltage rating    100 V, at least 80.0 V
Corner            829 Hz, -1.03 dB at the crossover
Verdict           improve
... (shortened)
Tweeter           -8.76 dBFS, set by the thermal limit, for 40 W into 8 ohm
Woofer            -3.77 dBFS, set by the amplifier limit, for 200 W into 8 ohm
```

`improve` is a warning, not a failure: the capacitor takes 1.03 dB at the crossover, just over the 1 dB that the advisor calls fine.

| Option | Default | What to enter |
|---|---|---|
| `--crossover-hz` | 2000 | The crossover you want, at most 8000 |
| `--tweeter-fs-hz` | 900 | Resonance of the tweeter. **It sets the floor, so never leave it at the default** |
| `--tweeter-f-low-hz`, `--woofer-f-high-hz` | 1800, 3000 | Where the tweeter starts and the woofer ends, from the data sheets |
| `--tweeter-impedance-ohm`, `--woofer-impedance-ohm` | 8, 8 | 2 to 32. For the tweeter, best measured at the crossover |
| `--tweeter-sensitivity-db`, `--woofer-sensitivity-db` | 90, 86 | At 1 W and 1 m |
| `--tweeter-rms-watts`, `--woofer-rms-watts` | 40, 80 | Continuous ratings of the bare drivers, not "peak" or "music" |
| `--amp-watts` | 50 | Power of one amplifier channel into its driver |
| `--amp-gain-db` | 26 | **Voltage gain of the amplifier.** If the real gain is higher, the limiter does not protect the driver |
| `--dac-vrms` | 2 | Output of the DAC at 0 dBFS. **Many studio interfaces deliver more:** +16 dBu is 4.887 Vrms. With an analog pad, enter what is left |
| `--slope` | `LR4` | `LR2`, `LR4`, `LR8`, `BW2` or `BW4`. `LR2` and `BW2` have only 12 dB per octave, the least allowed for a tweeter |
| `--cap-type` | `polypropylene_film` | Or `polyester_film`, `non_polarized_electrolytic`. `polarized_electrolytic` always fails |

The script assumes the same amplifier and DAC level on all four channels, and a woofer in a **sealed box**. A ported woofer also needs a
subsonic high-pass: use the [limiter advisor](../limiter-advisor.md) with `--enclosure ported`.

### What it checks

| Plan | From | Must hold |
|---|---|---|
| Crossover, trims, polarity | [Crossover advisor](../crossover-advisor.md) | Its audit is `safe`, the corner is at or above the floor, and no trim is above 0 dB |
| Capacitor | [Passive crossover advisor](../passive-crossover-advisor.md) | Its audit is `ok` **and** the verdict is `suitable` or `improve`. The audit alone only says that the result is genuine |
| Two limiters | [Limiter advisor](../limiter-advisor.md) | Each audit is `ok` and `safe`, and the ceiling is from -12 to -0.1 dBFS, the range that the audio worker accepts |

The capacitor and the tweeter limiter must also belong to the crossover that was chosen.

| Exit status | Meaning |
|---|---|
| 0 | Every check passed. Read the notes anyway |
| 1 | The design is unsafe or impossible. The reason is on standard error |
| 2 | An option cannot be used, such as a negative number, `nan` or an unknown slope |

### Too low a crossover

**Below 800 Hz, the script refuses.** This command **ends with exit status 1**, on purpose:

```sh
python3 examples/biamp/design_biamp_system.py --crossover-hz 500
```

```text
FAILED: crossover: 500 Hz is below the 800 Hz floor for any tweeter. Rejected, not raised: check the data sheet of your tweeter
Verdict: FAIL
```

The crossover advisor by itself would raise 500 Hz to the floor. The script does not, because such a request usually means a wrong number or
a wrong driver.

**From 800 Hz up to twice the resonance, the corner is raised**, and the output shows it. This one passes, with exit status 0:

```sh
python3 examples/biamp/design_biamp_system.py --crossover-hz 1500 --tweeter-fs-hz 900
```

```text
Requested         1500 Hz
Tweeter floor     1800 Hz: the higher of 800 Hz and 2 x 900 Hz
Crossover         1800 Hz, LR4, 24 dB per octave
RAISED            Tweeter high-pass raised from the requested 1500 Hz to the protection floor of 1800 Hz.
```

**Use 1800 Hz then, not the 1500 Hz that you asked for.** The capacitor and the limiter are calculated for it as well.

### As JSON

```sh
python3 examples/biamp/design_biamp_system.py --json > /tmp/biamp-report.json
python3 -c 'import json; report = json.load(open("/tmp/biamp-report.json")); print(report["safe"], report["plans"]["crossover"]["crossovers"])'
```

```text
True {'tweeter_hz': 2000.0}
```

`plans` and `audits` each have `crossover`, `capacitor` and `limiters` (with `tweeter` and `woofer`). `safe` is the overall result, and
`example_values_used` lists every number that you did not enter. If no design was made, `plans` is `null`. With exit status 2, no JSON is
printed.

## 2. Fit the capacitor

- **One for each tweeter**, in the plus wire between the amplifier and the tweeter.
- **Polypropylene film** is the best choice. **Never a polarized electrolytic capacitor:** on audio it can fail as a short circuit, and then
  nothing protects the tweeter.
- **At least the voltage rating in the report.** It is twice the peak voltage of the amplifier. The ratings are for DC, as they are printed
  on film capacitors.
- **Amplifiers off and unplugged** while you work, and discharge the capacitors: [safety rules](../passive-crossover-advisor.md#safety-rules).

**Two pages, two sizes.** The script puts the corner of the capacitor at half the crossover, one octave below: 20 uF in the first example. The
[wiring guide](hardware-wiring-and-safety.md#size-the-capacitor) puts it two octaves below, which needs about twice the capacitance. The
smaller capacitor protects more, but takes about 1 dB at the crossover and shifts the phase by about 27 degrees. So measure with the
capacitor in place, and correct a level difference with a **cut** on the other driver.

The impedance of a real tweeter is not constant, so the true corner differs. If in doubt, ask the maker.

## 3. Map the channels

### Four outputs: the Docker stack

One USB interface with four separate outputs is enough for bi-amp without a sub. The root-owned device policy, `docker-device.json`, then
has these two fields:

```json
{"outputs": [1, 2, 3, 4], "layout": "bi-amp"}
```

| Place in `outputs` | Driver | Role | DAC output, counted from 1 | CamillaDSP and linter, from 0 |
|---|---|---|---|---|
| First | **Tweeter left** (L-high) | `high_left` | 1 | 0 |
| Second | **Tweeter right** (R-high) | `high_right` | 2 | 1 |
| Third | Woofer left (L-low) | `low_left` | 3 | 2 |
| Fourth | Woofer right (R-low) | `low_right` | 4 | 3 |

- **Do not write the file by hand.** The bootstrap does it, with `--outputs 1,2,3,4 --layout bi-amp`:
  [generate the device policy](dac-and-mic-compatibility.md#generate-the-device-policy).
- **Raise the floor in the tuning policy** to the minimum of your tweeter. The stack itself only knows 800 Hz:
  [set the tweeter floor](../hardware-profiles.md#set-the-tweeter-floor).
- **One limiter level holds for all outputs** of the stack: `protection.limiter_db` in the same policy. Use the **lower** of the two ceilings,
  here -9.98.

> **Not every tool uses this order.** `gain-staging matrix` and its MCP tool `dac_channel_matrix` list the woofers first. Compare by
> role, never by position, or give the map yourself:

```sh
python3 -m garage_audio.cli gain-staging matrix --topology biamp_2way --dac-channels 4 --index-base 1 \
  --map-json '{"tweeter_left": 1, "tweeter_right": 2, "woofer_left": 3, "woofer_right": 4}'
```

### Six outputs or more: your own CamillaDSP

**Bi-amp with two subs needs six outputs, and the Docker stack has no layout with more than four.** You then run a CamillaDSP of your own.
**Nothing in this project enforces the tweeter high-pass or the limiter there.**

Start from a copy of [`active-biamp-dual-sub.yml`](../../examples/dsp-profiles/active-biamp-dual-sub.yml), outside the repository:

| CamillaDSP output, from 0 | Label | Driver |
|---|---|---|
| 0, 1 | `tweeter_left`, `tweeter_right` | Tweeters |
| 2, 3 | `woofer_left`, `woofer_right` | Woofers |
| 4, 5 | `sub_1`, `sub_2` | Two ported subs |

Put the results of the script into your copy:

1. The crossover: `freq` of `tweeter_highpass` **and** `woofer_lowpass`.
2. The trims: a `Gain` filter, at 0 dB or below, before the limiter of the louder drivers. The profile has none.
3. The ceilings: the profile has one `output_limiter` at -0.5 dBFS for all outputs. Make one for the tweeters and one for the woofers, and
   keep each as the **last** filter. The subs need their own.

More: [the profile](starter-dsp-profiles.md#active-biamp-dual-sub), [blueprint 3](hardware-setups.md#blueprint-3-active-bi-amp-2-way-with-two-subs)
and [two subs](multi-sub-walkthrough.md). Blueprint 3 puts the woofers on the first outputs: again, compare by role.

## 4. Lint before any sound

The [DSP linter](../dsp-linter.md) reads a CamillaDSP configuration as **JSON only**. Always name the tweeter outputs, and give the floor of
your tweeter: without it, only 800 Hz is checked.

**Four outputs.** This builds the configuration that the project's compiler makes for the example, with the trims and the lower limiter of
the report, and checks it. It needs the `/tmp/biamp-report.json` from [above](#as-json):

```sh
python3 - <<'EOF'
import json
from garage_audio.audio_config import DEFAULT_PROTECTION, compile_graph

plans = json.load(open('/tmp/biamp-report.json'))['plans']
corner, trims = plans['crossover']['crossovers']['tweeter_hz'], plans['crossover']['trims_db']
ceiling = min(plan['limiter']['clip_limit'] for plan in plans['limiters'].values())
outputs = {'high_left': 1, 'high_right': 2, 'low_left': 3, 'low_right': 4}
graph = compile_graph({
    'schema': 2, 'layout': 'bi-amp', 'outputs': outputs, 'headroom_db': -9,
    'crossover': {'tweeter_highpass_hz': corner, 'woofer_lowpass_hz': corner, 'type': 'LR4'},
    'alignment': {role: {'trim_db': trims['tweeter' if role.startswith('high') else 'main'], 'delay_ms': 0} for role in outputs},
}, '/unused', protection={**DEFAULT_PROTECTION, 'limiter_db': ceiling}, channels=4)
json.dump(graph, open('/tmp/biamp-graph.json', 'w'), indent=2)
EOF
python3 -m garage_audio.cli lint-dsp check /tmp/biamp-graph.json --speaker-mode biamp \
  --tweeter-channel 0 --tweeter-channel 1 --tweeter-hpf-floor 1800
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0: peak -13.00 dB at 2.4e+04 Hz, limiter -9.98 dBFS, high-pass 2000 Hz
  Output 1: peak -13.00 dB at 2.4e+04 Hz, limiter -9.98 dBFS, high-pass 2000 Hz
  Output 2: peak -9.00 dB at 1 Hz, limiter -9.98 dBFS
  Output 3: peak -9.00 dB at 1 Hz, limiter -9.98 dBFS
Verdict: PASS
... (shortened)
```

This is a file to look at. On the Docker stack, the worker builds its own configuration; you apply the values as in the
[bi-amp recipe](../recipes/bi-amp.md#example-configuration).

**Six outputs.** Convert the YAML first. That needs [PyYAML](https://pypi.org/project/PyYAML/), which Garage Audio itself does not use. The
first two lines install it into a temporary environment and need the internet:

```sh
python3 -m venv /tmp/biamp-yaml
/tmp/biamp-yaml/bin/python -m pip install --quiet PyYAML
/tmp/biamp-yaml/bin/python -c 'import json, sys, yaml; json.dump(yaml.safe_load(open(sys.argv[1])), open(sys.argv[2], "w"), indent=2)' \
  examples/dsp-profiles/active-biamp-dual-sub.yml /tmp/biamp-dual-sub.json
python3 -m garage_audio.cli lint-dsp check /tmp/biamp-dual-sub.json --speaker-mode biamp \
  --tweeter-channel 0 --tweeter-channel 1 --tweeter-hpf-floor 1800 \
  --ported-sub-channel 4 --ported-sub-channel 5 --port-tuning-hz 28
```

For your own system, give the path of your copy. The output must contain `Verdict: PASS`, and `pass` for `tweeter_highpass`.

**A pass is about the file, not about the cables.** The linter believes what you say about the outputs.

## 5. First power-on

Do the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) first. Then, in this order. **If a step fails, stop
there, and switch the amplifiers off.**

**1. Protect the tweeters.**

- [ ] Amplifiers off and unplugged. The metal links between the terminals of tweeter and woofer are removed.
- [ ] **The tweeters are disconnected.** This is the safe way. If that is impossible, check that a capacitor of the right type, value and
      voltage is in series with **each** one before you go on.
- [ ] The configuration has passed the linter, as in [step 4](#4-lint-before-any-sound).

**2. Identify each output, never above -20 dBFS.**

- [ ] Switch on the DAC and the host, then the amplifiers **last**, at minimum level.
- [ ] Docker stack: use `speaker_identify`, one role at a time. It plays three short tones at -30 dBFS by default; -20 dBFS is the ceiling, not
      a target. On bi-amp, every tone is at 800 Hz or higher and at or above the tweeter floor of your policy.
- [ ] Your own CamillaDSP: this project has no tool that plays there. Send a short sine to one output at a time, **at the crossover
      frequency or above and at -20 dBFS or below**, with the checked configuration active. No music, no noise, no sweep.
- [ ] Too quiet? Raise the amplifier a little, not the tone.

**3. Verify all four.** Woofers first. For the tweeters, connect a cheap full-range speaker in their place.

| Order | You should hear | Role | DAC output, from 1 | CamillaDSP output, from 0 |
|---|---|---|---|---|
| 1 | L-low, the left woofer | `low_left` | 3 | 2 |
| 2 | R-low, the right woofer | `low_right` | 4 | 3 |
| 3 | L-high, the test speaker on the left tweeter cable | `high_left` | 1 | 0 |
| 4 | R-high, the test speaker on the right tweeter cable | `high_right` | 2 | 1 |

This is the order of the `bi-amp` layout and of the starter profile. Use your own numbers if yours differ. **The software cannot hear which
driver played: you have to.** A wrong driver means amplifiers off, correct the cable, start step 2 again.

**4. Lint the active configuration again.** Did you change anything since the last check? Then the old result does not count.

- [ ] The linter prints `Verdict: PASS` for the file that is really loaded, with the tweeters named by the outputs you just verified.
- [ ] Docker stack: `dsp_status` shows layout `bi-amp`, your four outputs and the right tweeter high-pass.

**5. Bring the tweeters up slowly.**

- [ ] Amplifiers off. Connect the real tweeters, **with their capacitors**.
- [ ] Amplifiers on, all level controls at minimum. Listen for hum and thumps. Run all four identify tones again.
- [ ] Play music at a very low volume. Raise the level of the tweeter amplifier in small steps. Tweeters play only treble; stop at any
      buzz, rattle or smell.
- [ ] **Never turn it past the gain that you gave to `--amp-gain-db`.** The limiter ceiling is only right up to there.
- [ ] Compare the levels with a measurement, with sweeps at -12 dBFS or below: [measurement walkthrough](measurement-walkthrough.md).

When you finish: **amplifiers off first**, then the rest. They go on last and off first, always.

## Ask an agent

These prompts use read-only tools of the [ops MCP server](mcp.md#ops-mcp). [Connect your client](mcp-client-setup.md) first. **There is no
MCP tool for the protection capacitor.** Only an agent with a shell in the checkout can run the script or the Python module
`garage_audio.passive_crossover_advisor`.

**Design:**

```text
Use only read-only tools. Apply nothing and play nothing.

Tweeter: resonance 900 Hz, usable from 1800 Hz, 90 dB, 8 ohm, 40 W RMS. Woofer: usable up to 3000 Hz, 86 dB, 8 ohm, 80 W RMS, sealed.
Each amplifier channel: 50 W, 26 dB of voltage gain. DAC: 2 Vrms at 0 dBFS.

1. Call crossover_plan_generate with topology biamp-2way, slope LR4, requested_tweeter_hz 2000, tweeter_driver {"fs_hz": 900,
   "f_low_hz": 1800, "sensitivity_db": 90} and main_driver {"f_high_hz": 3000, "sensitivity_db": 86}.
2. Check the plan with crossover_plan_audit. If safe is false, stop and show the violations.
3. Show safety_enforced. If the corner was raised, use the raised one from here on.
4. Call limiter_design twice, with amp_power_w 50, amp_gain_db 26 and dac_max_vrms 2: for driver_type tweeter with rms_power_w 40,
   impedance_ohms 8 and tweeter_hpf_hz set to the chosen corner, and for driver_type woofer with rms_power_w 80 and impedance_ohms 8.
5. Check both with limiter_audit. A clip_limit outside -12 to -0.1 dBFS means STOP: explain what to change.
Show crossover, trims, polarity and both ceilings in a table. Never suggest a boost or a tweeter high-pass below the floor.
Remind me to look up the lowest crossover that the maker of the tweeter allows.
```

**Check the channel order:**

```text
Use only read-only tools. Apply nothing.

Call dac_channel_matrix with topology biamp_2way, dac_channels 4, index_base 1, tweeter_hpf_hz 2000 and channel_map {"tweeter_left": 1,
"tweeter_right": 2, "woofer_left": 3, "woofer_right": 4}. Compare it by role with the layout bi-amp of the device policy, which is
tweeter left, tweeter right, woofer left, woofer right. Show the outputs counted from 1 and from 0. Say clearly that the matrix
contains no high-pass and does not prove the wiring.
```

**Check the finished configuration:**

```text
Use only read-only tools. Apply nothing and play nothing.

I paste my CamillaDSP configuration as JSON. Call dsp_lint_check with it as config, speaker_mode biamp, tweeter_channels [0, 1] and
tweeter_hpf_floor_hz 1800. Show the verdict, every violation and every skipped check. A skipped check is not a pass.
If the verdict is not pass, tell me to keep the tweeters disconnected.
```

**Identify the drivers. This one is audible**, needs your approval, and belongs in its own conversation. On the
[Garage Audio MCP server](mcp.md#garage-audio-mcp) the tool is `speaker_identify`, on the ops server `dsp_identify_speaker`:

```text
My real tweeters are disconnected and the amplifiers are at minimum. Use speaker_identify for low_left, then low_right, then high_left,
then high_right, at the default level and never above -20 dBFS. Before each one, tell me what I should hear and wait for my yes.
After each one, ask me which driver played. If it was the wrong one, stop. Do not start playback and change no configuration.
```

## Run the tests

```sh
python3 -m unittest examples/biamp/test_biamp_example.py -v
```

## What this does not cover

- **The advisors assume ideal drivers at the same distance.** Real polarity, delay and level need a measurement.
- **The limiter ceiling is calculated from ratings.** It replaces neither the data sheet nor listening for distress.
- **The passive crossover has to be out of the circuit.** In many speakers it stays in after the metal links are removed.
- **No check sees your cables, your amplifier or a fault in either.**

## Where next

- [Bi-amp recipe](../recipes/bi-amp.md): configuration and power-on for the Docker stack
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters)
- [Commissioning runbook](commissioning-runbook.md): the whole first day
- [Safety invariants](safety-invariants.md#tweeters-and-ported-subs): what the project enforces, and where
