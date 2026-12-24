# CamillaDSP safety linting

One missing minus sign turns a bass cut into a bass boost. One missing zero sends the midrange into a tweeter. CamillaDSP plays both without
complaint, because both are valid configurations. This guide shows how to catch such mistakes while they are still text in a file.

> **Status:** every output on this page comes from running the command above it, on example configurations. **Nothing here was played on
> speakers or loaded into CamillaDSP.** The script reads a file and prints a verdict: it plays, writes and applies nothing.

> **The one rule: name your tweeters and your ported subs.** The linter cannot see what is connected. If you do not name them, it skips the
> checks that protect them, and [can still say PASS](#the-trap-a-pass-that-checked-nothing).

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Know why each rule exists | [The rules, and what breaks without them](#the-rules-and-what-breaks-without-them) |
| Check your own file | [Lint your own configuration](#lint-your-own-configuration) |
| See each kind of failure | [The nine presets](#the-nine-presets) |
| Stop a bad file before it is deployed | [In CI and before a deploy](#in-ci-and-before-a-deploy) |
| Repair a configuration | [Fixing failures](#fixing-failures) |
| Know what a PASS does not tell you | [Limits](#limits) |

Files: [`lint_dsp_config.py`](../../examples/dsp-linter/lint_dsp_config.py), Python 3.13 without other packages, and
[its tests](../../examples/dsp-linter/test_dsp_lint.py). The script is a thin wrapper: it reads YAML or JSON and prints the result, and every
judgement comes from [`garage_audio/dsp_linter.py`](../../garage_audio/dsp_linter.py). The reference for all checks is
[DSP linter](../dsp-linter.md).

## Why lint before the speakers

A configuration passes through the DAC and the amplifier to the drivers, and neither of those knows what the music should look like. An
amplifier makes a wrong signal larger. **The DSP is the last place where software can still stop it.** After that, only hardware helps, such as
the [capacitor in series with a tweeter](active-biamp-guide.md#2-fit-the-capacitor).

Listening is a poor test. A tweeter without its high-pass can be damaged before you have recognised the sound, and a ported sub below its
tuning moves more while you hear less. A linter needs no amplifier and is just as careful at midnight.

**Who needs this?** Mostly people who run a CamillaDSP of their own. On the supported Docker stack, the audio worker builds the configuration
itself, no client can send one, and the limiter and the bi-amp high-pass are [enforced live](safety-invariants.md#the-table). With your own
CamillaDSP, nothing in this project stands between your file and your speakers unless you put it there.

## Quick start

Run every command from the root of the checkout. `... (trimmed)` marks lines left out. Without options, the script checks a safe example:

```sh
python3 examples/dsp-linter/lint_dsp_config.py; echo "exit status: $?"
```

```text
DSP Config Audit: preset safe-2p1-garage
Two speakers from 80 Hz and a sealed subwoofer, only cuts, a limiter last

CamillaDSP configuration at 48000 Hz
  Output 0 (main_left): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 1 (main_right): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 2 (sub): peak +0.00 dB at 0 Hz, limiter -0.5 dBFS
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Read-only: nothing was changed and no sound was played.
exit status: 0
```

How to read it:

- **One line per output**, with its label from the last mixer. `peak` is the highest gain that a steady tone can get on the way to this
  output, and where. `+0.00 dB` means that nothing is boosted. The odd frequencies are normal: a low-pass is highest at 0 Hz, a high-pass at
  the top of the band, here 24 kHz.
- **`limiter`** is the ceiling that is left at the output, **`high-pass`** the corner that everything on this output has passed.
- **One line per check.** The worst one is the verdict. **`skipped` means not checked, never passed.** Here that is right: passive speakers
  and a sealed sub have nothing to check there.

Now a dangerous one:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset missing-tweeter-hpf-fail; echo "exit status: $?"
```

```text
DSP Config Audit: preset missing-tweeter-hpf-fail
UNSAFE example: active tweeters without a high-pass

CamillaDSP configuration at 48000 Hz
  Output 0 (tweeter_left): peak +0.00 dB at 1 Hz, limiter -0.5 dBFS
  Output 1 (tweeter_right): peak +0.00 dB at 1 Hz, limiter -0.5 dBFS
  Output 2 (woofer_left): peak +0.00 dB at 0 Hz, limiter -0.5 dBFS
  Output 3 (woofer_right): peak +0.00 dB at 0 Hz, limiter -0.5 dBFS
Verdict: FAIL
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  fail     tweeter_highpass
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Violation: Output 0 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
Violation: Output 1 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
Recommended:
  - Give every tweeter a high-pass at or above the floor, after the last mixer.
Read-only: nothing was changed and no sound was played.
exit status: 1
```

The configuration has a limiter everywhere, no boost and no unstable filter. It would still send full bass to two tweeters.

## The rules, and what breaks without them

| Check | The linter's limit | What it prevents |
|---|---|---|
| [`cut_only`](#only-cut) | No output above 0 dB at any frequency, with 0.01 dB of tolerance | Clipping, and more power than you planned |
| [`limiter`](#a-limiter-on-every-output-last) | On every routed output, ceiling at 0 dBFS or below | Peaks without any bound |
| [`tweeter_highpass`](#a-high-pass-for-every-active-tweeter) | 800 Hz or higher on every named tweeter | Bass in a tweeter |
| [`subsonic_highpass`](#a-subsonic-high-pass-for-every-ported-sub) | 0.65 times the port tuning or higher, on every named ported sub | A cone that nothing holds back |
| [`delays`](#no-negative-delay) | 0 or more | A timing plan that cannot exist |
| [`structure` and `filters`](#structure-and-stability) | Everything can be evaluated, and every filter is finite and stable | A verdict about something that was not understood |

### Only cut

**What goes wrong.** You measure a dip at 60 Hz and fill it with +6 dB. That asks for twice the voltage and four times the power at 60 Hz. A
small garage amplifier that had 3 dB to spare now clips on every kick drum. If it does have the power, the woofer gets it: more heat, more
travel, and often no gain, because a dip from a cancellation swallows what you put in.

**What is checked.** Not single filters but the **whole way** from the inputs to each output: gains, mixers, crossovers and EQ together. That
finds boosts that nobody typed as a boost:

- **A mono sub.** Left and right added at 0 dB each give +6.02 dB for the same bass in both. The examples use -6.02 dB per side.
- **A resonant crossover.** A high-pass or low-pass with a Q above 0.7071 peaks near its corner. At 80 Hz and a Q of 2, that is +6.30 dB.

**A covered boost is a WARN.** If 6 dB of headroom comes before a boost of 3 dB, the output stays below 0 dB. It passes with a warning,
because someone may remove the headroom later and forget why it was there.

### A limiter on every output, last

**What goes wrong.** A dropped microphone, a wrong source level or a new EQ sends a peak that nothing bounds. Subs are easily forgotten, because
they are often added later.

**Why last?** A limiter only bounds what enters it. If a boost of 3 dB follows a limiter at -0.5 dBFS, the ceiling is really +2.5 dBFS.

| What the linter finds | Result |
|---|---|
| No limiter on a routed output, or the step with it is bypassed | FAIL |
| `clip_limit` above 0 dBFS | FAIL |
| Something behind the limiter raises its ceiling above 0 dBFS, or cannot be evaluated | FAIL |
| EQ or a crossover behind the limiter, ceiling still at 0 dBFS or below | WARN |
| Only a cut by a `Gain` filter, or a delay, behind the limiter | Pass |

**The project rule is stricter than the check: always put it last.** And a limiter is no licence to boost. It clamps peaks, distorts while it
works, and [does not stop sustained power](safety-invariants.md#limiter-headroom-and-cuts), which is what heats a voice coil.

### A high-pass for every active tweeter

**What goes wrong.** In a bi-amped speaker, the passive crossover is gone and each driver hangs directly on an amplifier. Forget the high-pass on
a compression driver, and it gets the bass guitar. Its diaphragm is made for tiny movements and its voice coil for a few watts. The diaphragm hits
its stop or the coil burns, possibly within seconds and at a level that sounds harmless.

**What is checked.** Every way to a named tweeter must pass a high-pass at **800 Hz or higher**. The linter also looks at the level that is left
below the floor, so a low shelf that lifts the bass back up fails too, even with enough headroom.

**800 Hz is the lowest value the project accepts for any tweeter, not a recommendation.** Many dome tweeters need 2000 Hz or more. Take the
number from the data sheet and make it your floor with `--tweeter-hpf-floor`; it can be raised, but not set below 800. More in
[how low may the high-pass go](active-biamp-guide.md#why-bi-amp-and-what-can-go-wrong).

### A subsonic high-pass for every ported sub

**What goes wrong.** Near its tuning, the air in the port holds the cone almost still. Below it, the air just slides in and out, the port
**unloads** the cone, and only the suspension holds it. Record rumble, film effects or a switch-on thump then drive it past its limit. You hear
little, until the voice coil hits the back of the motor.

**What is checked.** A named ported sub needs a high-pass at **0.65 times the port tuning** or higher: 19.5 Hz for a port at 30 Hz, 18.2 Hz for
one at 28 Hz. As with tweeters, a boost that undoes it fails.

Read 0.65 as an alarm limit. The enclosure guide recommends [0.8 times the tuning](subwoofer-enclosure-and-subsonic-protection.md#why-a-ported-sub-unloads)
and shows what that does to the cone. A **sealed** sub has no port to unload, so do not name it here.

### No negative delay

**What goes wrong.** An alignment tool says that the sub should play 2 ms earlier, and `-2` goes into the file. No filter can play a sound before
it arrives, so the timing you planned is not the timing you get. **Delay everything else by 2 ms instead.** The relative timing is the same.

### Structure and stability

**What goes wrong.** A pipeline step names a filter that was renamed. A hand-typed `Free` biquad has a pole outside the unit circle, so its
output grows without end from the smallest input. A crossover on the wrong mixer leaves an output silent.

**What is checked.** Names, types, channel counts and number ranges, and whether each filter is finite and stable. An invalid filter fails **even
if no step uses it**, because the next edit may. The principle behind it: **what cannot be evaluated is never passed.** A volume filter, a
compressor or FIR coefficients in a file fail, not because they are bad, but because the linter cannot know what they do.

## Lint your own configuration

Point `--config` at the file. YAML and JSON both work, and no package has to be installed. This is the repository's
[starter profile](starter-dsp-profiles.md#active-biamp-dual-sub) for active speakers with two ported subs, with every critical output named:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config examples/dsp-profiles/active-biamp-dual-sub.yml \
  --speaker-mode biamp --tweeter-channel tweeter_left --tweeter-channel tweeter_right \
  --ported-sub-channel sub_1 --ported-sub-channel sub_2 --port-tuning-hz 28; echo "exit status: $?"
```

```text
DSP Config Audit: file examples/dsp-profiles/active-biamp-dual-sub.yml (YAML)

CamillaDSP configuration at 48000 Hz
  Output 0 (tweeter_left): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 2000 Hz
  Output 1 (tweeter_right): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 2000 Hz
  Output 2 (woofer_left): peak -0.05 dB at 440.6 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 3 (woofer_right): peak -0.05 dB at 440.6 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 4 (sub_1): peak -1.73 dB at 48.84 Hz, limiter -0.5 dBFS, high-pass 28 Hz
  Output 5 (sub_2): peak -0.94 dB at 38.46 Hz, limiter -0.5 dBFS, high-pass 28 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 800 Hz or above.
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
Read-only: nothing was changed and no sound was played.
exit status: 0
```

Seven checks, seven times `pass`, nothing skipped. This is what you want to see for such a system.

### Options

| Option | Meaning |
|---|---|
| `--preset NAME` | A built-in example. Default: `safe-2p1-garage`. Not together with `--config` |
| `--list-presets` | List the examples and stop |
| `--config PATH` | Your configuration, YAML or JSON, up to 1 MiB. `-` reads the standard input |
| `--speaker-mode NAME` | `stereo`, `2.1`, `2.2` or `biamp`. Only `biamp` changes a check: it demands a tweeter high-pass |
| `--tweeter-channel CHANNEL` | An output that feeds a tweeter alone. Repeat it for each one |
| `--tweeter-hpf-floor HZ` | The lowest high-pass that **your** tweeter allows, 800 to 20000. Default: 800 |
| `--ported-sub-channel CHANNEL` | An output that feeds a ported sub. Repeat it for each one. Needs `--port-tuning-hz` |
| `--port-tuning-hz HZ` | Tuning of the port, 5 to 200. One value for all named subs |
| `--max-gain-db DB` | Highest gain of an output, -60 to 12. Default: 0. **Above 0 the chain is no longer checked to be cut-only** |
| `--sample-rate HZ` | Only for a configuration without `devices.samplerate`. Default: 48000 |
| `--json` | Print JSON instead of text |

**A channel is a number from 0, or a label of the last mixer.** Output 0 is usually the socket marked 1. Labels are safer, because they move
with the mixer when you reorder outputs. A name that matches no routed output fails, so a typing error does not switch a check off.

| Exit status | Meaning |
|---|---|
| 0 | `PASS` **or `WARN`** |
| 1 | `FAIL` |
| 2 | An invalid option, or a file that cannot be read or parsed. One line on standard error, and no verdict |

### From standard input

`--config -` lets you check what a program prints, without a file in between. It is also a safe way to play with mistakes. The next examples
damage the starter profile on its way to the linter; the file itself stays as it is. They share their options, so define this first:

```sh
audit() {
  python3 examples/dsp-linter/lint_dsp_config.py --config - --speaker-mode biamp \
    --tweeter-channel tweeter_left --tweeter-channel tweeter_right \
    --ported-sub-channel sub_1 --ported-sub-channel sub_2 --port-tuning-hz 28
}
profile=examples/dsp-profiles/active-biamp-dual-sub.yml
```

**A lost minus sign.** The two EQ cuts of -3 dB become boosts:

```sh
sed 's/gain: -3.0/gain: 3.0/' "$profile" | audit; echo "exit status: $?"
```

```text
... (trimmed)
Verdict: FAIL
... (trimmed)
Violation: Output 2: the chain reaches +1.68 dB at 126.6 Hz; the limit is 0 dB.
Violation: Output 3: the chain reaches +1.68 dB at 126.6 Hz; the limit is 0 dB.
Violation: Output 5: the chain reaches +0.91 dB at 57.31 Hz; the limit is 0 dB.
Warning: Output 2: Filter woofer_peq_1 boosts by 3.00 dB on its own.
Warning: Output 3: Filter woofer_peq_1 boosts by 3.00 dB on its own.
Warning: Output 5: Filter sub_2_peq_1 boosts by 3.00 dB on its own.
... (trimmed)
exit status: 1
```

The violation says what reaches the output, the warning which filter is to blame. The crossovers take some of the 3 dB away again, but not enough.

**A lost zero.** The tweeter crossover drops from 2000 to 200 Hz:

```sh
sed '/^  tweeter_highpass:/,/order:/s/freq: 2000/freq: 200/' "$profile" | audit; echo "exit status: $?"
```

```text
... (trimmed)
Verdict: FAIL
... (trimmed)
Violation: Output 0 feeds a tweeter and has a high-pass at only 200 Hz; at least 800 Hz is needed.
Violation: Output 1 feeds a tweeter and has a high-pass at only 200 Hz; at least 800 Hz is needed.
... (trimmed)
exit status: 1
```

**A careless mono sum.** Both channels go into the subs at 0 dB instead of -6.02 dB. No filter boosts anything here:

```sh
sed 's/gain: -6.02/gain: 0/' "$profile" | audit; echo "exit status: $?"
```

```text
... (trimmed)
Verdict: FAIL
... (trimmed)
Violation: Output 4: the chain reaches +4.29 dB at 48.84 Hz; the limit is 0 dB.
Violation: Output 5: the chain reaches +5.08 dB at 38.46 Hz; the limit is 0 dB.
... (trimmed)
exit status: 1
```

**A limiter that is not last.** The woofer EQ is moved behind it. This EQ only cuts, so the ceiling still holds, and it is a warning:

```sh
sed 's/woofer_peq_1, output_limiter\]/output_limiter, woofer_peq_1]/' "$profile" | audit; echo "exit status: $?"
```

```text
... (trimmed)
Verdict: WARN
... (trimmed)
Warning: Output 2: filters follow the limiter: woofer_peq_1.
Warning: Output 3: filters follow the limiter: woofer_peq_1.
Recommended:
  - Make the limiter the last step.
... (trimmed)
exit status: 0
```

**Exit status 0, although something is wrong.** A script that looks only at the exit status misses it. See
[the strict gate](#a-strict-gate).

### The trap: a PASS that checked nothing

This removes the high-pass from both tweeters, and names nothing:

```sh
sed 's/\[tweeter_highpass, output_limiter\]/[output_limiter]/' "$profile" \
  | python3 examples/dsp-linter/lint_dsp_config.py --config -; echo "exit status: $?"
```

```text
DSP Config Audit: standard input (YAML)

CamillaDSP configuration at 48000 Hz
  Output 0 (tweeter_left): peak +0.00 dB at 1 Hz, limiter -0.5 dBFS
  Output 1 (tweeter_right): peak +0.00 dB at 1 Hz, limiter -0.5 dBFS
... (trimmed)
Verdict: PASS
... (trimmed)
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Read-only: nothing was changed and no sound was played.
exit status: 0
```

**A PASS, for a file that would destroy two tweeters.** The outputs are even labelled `tweeter_left` and `tweeter_right`, but the linter never
guesses from a label. The same file, with the outputs named:

```sh
sed 's/\[tweeter_highpass, output_limiter\]/[output_limiter]/' "$profile" | audit; echo "exit status: $?"
```

```text
... (trimmed)
Verdict: FAIL
... (trimmed)
Violation: Output 0 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
Violation: Output 1 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
... (trimmed)
exit status: 1
```

`--speaker-mode biamp` alone helps a little: the linter then guesses the tweeters from the filters, and the best verdict is `WARN`. Nothing
similar exists for ported subs. **Name both, and read every `skipped` line.**

### When the input is unusable

A file that cannot be read or parsed gets no verdict, only one line on standard error:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config does-not-exist.yml; echo "exit status: $?"
```

```text
error: --config does-not-exist.yml: No such file or directory
exit status: 2
```

The same happens with YAML that the reader does not support, here an anchor:

```sh
printf 'filters:\n  bass: &shared {type: Gain}\n' | python3 examples/dsp-linter/lint_dsp_config.py --config -; echo "exit status: $?"
```

```text
error: --config standard input: not valid JSON or YAML of the supported kind: line 2: anchors (&) are not supported
exit status: 2
```

And with a ported sub whose tuning you forgot:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config "$profile" --ported-sub-channel sub_1; echo "exit status: $?"
```

```text
error: --ported-sub-channel: needs --port-tuning-hz
exit status: 2
```

## The nine presets

```sh
python3 examples/dsp-linter/lint_dsp_config.py --list-presets; echo "exit status: $?"
```

```text
safe-2p1-garage           Two speakers from 80 Hz and a sealed subwoofer, only cuts, a limiter last (default)
biamp-tweeter-safe        Active two-way speakers, named tweeters behind a high-pass at 2000 Hz
ported-sub-safe           A ported subwoofer, tuned to 30 Hz, behind a subsonic high-pass at 25 Hz
covered-boost-warn        A boost of 3 dB that 6 dB of headroom covers
positive-eq-boost-fail    UNSAFE example: a bass boost of 6 dB without headroom
missing-tweeter-hpf-fail  UNSAFE example: active tweeters without a high-pass
missing-limiter-fail      UNSAFE example: a subwoofer output without a limiter
missing-subsonic-fail     UNSAFE example: a ported subwoofer without a subsonic high-pass
negative-delay-fail       UNSAFE example: a subwoofer with a delay of -2 ms
exit status: 0
```

| Preset | Verdict | Exit | Check that decides | Look at it to see |
|---|---|---|---|---|
| `safe-2p1-garage` | PASS | 0 | | [The normal case](#quick-start) |
| `biamp-tweeter-safe` | PASS | 0 | | [Named tweeters](#biamp-tweeter-safe-pass) |
| `ported-sub-safe` | PASS | 0 | | [A named ported sub](#ported-sub-safe-pass) |
| `covered-boost-warn` | WARN | 0 | `cut_only` | [A boost with headroom](#covered-boost-warn-warn) |
| `positive-eq-boost-fail` | FAIL | 1 | `cut_only` | [A boost without headroom](#positive-eq-boost-fail-fail) |
| `missing-tweeter-hpf-fail` | FAIL | 1 | `tweeter_highpass` | [Bass in the tweeters](#quick-start) |
| `missing-limiter-fail` | FAIL | 1 | `limiter` | [The forgotten sub](#missing-limiter-fail-fail) |
| `missing-subsonic-fail` | FAIL | 1 | `subsonic_highpass` | [An unprotected port](#missing-subsonic-fail-fail) |
| `negative-delay-fail` | FAIL | 1 | `delays`, `cut_only` | [One mistake, two violations](#negative-delay-fail-fail) |

They are examples, not your system. An option on the command line replaces that of the preset, which is handy for a quick "what if".

### biamp-tweeter-safe: PASS

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset biamp-tweeter-safe; echo "exit status: $?"
```

```text
... (trimmed)
  Output 0 (tweeter_left): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 2000 Hz
  Output 1 (tweeter_right): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 2000 Hz
  Output 2 (woofer_left): peak +0.00 dB at 0 Hz, limiter -0.5 dBFS
  Output 3 (woofer_right): peak +0.00 dB at 0 Hz, limiter -0.5 dBFS
Verdict: PASS
... (trimmed)
  pass     tweeter_highpass: Every tweeter has a high-pass at 800 Hz or above.
... (trimmed)
exit status: 0
```

What if the data sheet asks for at least 2500 Hz? The same configuration is then unsafe:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset biamp-tweeter-safe --tweeter-hpf-floor 2500; echo "exit status: $?"
```

```text
... (trimmed)
Verdict: FAIL
... (trimmed)
Violation: Output 0 feeds a tweeter and has a high-pass at only 2000 Hz; at least 2500 Hz is needed.
Violation: Output 1 feeds a tweeter and has a high-pass at only 2000 Hz; at least 2500 Hz is needed.
... (trimmed)
exit status: 1
```

**This is the most useful option on the page.** Without it, a crossover that is far too low for your tweeter passes.

### ported-sub-safe: PASS

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset ported-sub-safe; echo "exit status: $?"
```

```text
... (trimmed)
  Output 2 (sub): peak -1.26 dB at 32.12 Hz, limiter -0.5 dBFS, high-pass 25 Hz
Verdict: PASS
... (trimmed)
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
... (trimmed)
exit status: 0
```

25 Hz is 0.83 times the tuning of 30 Hz. Swap the sub for one tuned to 40 Hz and keep the filter, and it is no longer enough:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset ported-sub-safe --port-tuning-hz 40; echo "exit status: $?"
```

```text
... (trimmed)
Verdict: FAIL
... (trimmed)
Violation: Output 2 feeds a ported subwoofer and has a high-pass at only 25 Hz; at least 26 Hz is needed for a port tuned to 40 Hz.
... (trimmed)
exit status: 1
```

### covered-boost-warn: WARN

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset covered-boost-warn; echo "exit status: $?"
```

```text
... (trimmed)
  Output 0: peak -3.00 dB at 3000 Hz, limiter -0.5 dBFS
  Output 1: peak -3.00 dB at 3000 Hz, limiter -0.5 dBFS
Verdict: WARN
... (trimmed)
  warn     cut_only
... (trimmed)
Warning: Output 0: Filter presence boosts by 3.00 dB on its own.
Warning: Output 1: Filter presence boosts by 3.00 dB on its own.
Recommended:
  - Prefer cuts: headroom that covers a boost can be changed later.
... (trimmed)
exit status: 0
```

### positive-eq-boost-fail: FAIL

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset positive-eq-boost-fail; echo "exit status: $?"
```

```text
DSP Config Audit: preset positive-eq-boost-fail
UNSAFE example: a bass boost of 6 dB without headroom

CamillaDSP configuration at 48000 Hz
  Output 0: peak +6.00 dB at 60 Hz, limiter -0.5 dBFS
  Output 1: peak +6.00 dB at 60 Hz, limiter -0.5 dBFS
Verdict: FAIL
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  fail     cut_only
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Violation: Output 0: the chain reaches +6.00 dB at 60 Hz; the limit is 0 dB.
Violation: Output 1: the chain reaches +6.00 dB at 60 Hz; the limit is 0 dB.
Warning: Output 0: Filter bass_boost boosts by 6.00 dB on its own.
Warning: Output 1: Filter bass_boost boosts by 6.00 dB on its own.
Recommended:
  - Remove the boost, lower the Q of a resonant high-pass or low-pass to 0.7071, or lower the gain before it.
  - Prefer cuts: headroom that covers a boost can be changed later.
Read-only: nothing was changed and no sound was played.
exit status: 1
```

**The limiter passes, and the verdict is still FAIL.** With this file, bass near full scale would run into the limiter all the time. That
sounds bad, and the woofers still get far more bass power than before.

### missing-limiter-fail: FAIL

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset missing-limiter-fail; echo "exit status: $?"
```

```text
... (trimmed)
  Output 2 (sub): peak +0.00 dB at 0 Hz, limiter missing
Verdict: FAIL
... (trimmed)
  fail     limiter
... (trimmed)
Violation: Output 2 has no limiter.
Recommended:
  - End the pipeline with a Limiter on every routed output.
... (trimmed)
exit status: 1
```

Two protected outputs out of three are not enough: every routed output counts.

### missing-subsonic-fail: FAIL

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset missing-subsonic-fail; echo "exit status: $?"
```

```text
... (trimmed)
Verdict: FAIL
... (trimmed)
  fail     subsonic_highpass
Violation: Output 2 feeds a ported subwoofer and has no subsonic high-pass on every way to it; at least 19.5 Hz is needed for a port tuned to 30 Hz.
Recommended:
  - Give it a subsonic high-pass: below its tuning a ported driver is not held back.
... (trimmed)
exit status: 1
```

### negative-delay-fail: FAIL

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset negative-delay-fail; echo "exit status: $?"
```

```text
... (trimmed)
Verdict: FAIL
... (trimmed)
  fail     delays
  fail     cut_only
... (trimmed)
Violation: Filter sub_delay: the delay is negative (-2 ms).
Violation: Output 2: the level cannot be verified. Filter sub_delay is not valid.
Recommended:
  - Delay the other channels instead: a delay cannot be negative.
  - Replace what cannot be evaluated by biquad, gain and delay filters.
... (trimmed)
exit status: 1
```

One mistake, two violations: a chain with an invalid filter in it has no level that could be verified. **Fix the first violation, then lint
again.** The second one goes away with it.

## In CI and before a deploy

### JSON

`--json` prints the same result for programs. An excerpt for the +6 dB boost:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset positive-eq-boost-fail --json; echo "exit status: $?"
```

```text
{
  "schema_version": 1,
  "source": {
    "type": "preset",
    "name": "positive-eq-boost-fail",
... (trimmed)
  "applied": false,
  "verdict": "FAIL",
  "exit_code": 1,
  "overrides": {},
  "report": {
... (trimmed)
    "violations": [
      "Output 0: the chain reaches +6.00 dB at 60 Hz; the limit is 0 dB.",
      "Output 1: the chain reaches +6.00 dB at 60 Hz; the limit is 0 dB."
    ],
... (trimmed)
  }
}
exit status: 1
```

| Field | Use it for |
|---|---|
| `verdict` | `PASS`, `WARN` or `FAIL`. **The only way to tell the first two apart in a script** |
| `exit_code` | The same as the exit status: 0 or 1 |
| `overrides` | The linter options given on the command line |
| `report.checks` | `name`, `status` and `message` of each check. Look for `skipped` here |
| `report.violations`, `report.warnings`, `report.recommendations` | The sentences of the text output |
| `report.channels` | Peak, ceiling, corners and delay of each output, as numbers |
| `report.inputs` | What the linter was told, such as the named tweeters |

`report` is the unchanged report of the linter, whose own `verdict` is in lower case. **With exit status 2 there is no JSON**, only the line
on standard error.

### The simple gate

The exit status is enough to stop at a FAIL and at an unusable file. Use your own file, names and values:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config my-config.yml --speaker-mode biamp \
  --tweeter-channel tweeter_left --tweeter-channel tweeter_right --tweeter-hpf-floor 1800 || exit 1
```

Two things slip through: a `WARN`, and a check that was skipped because nobody named the output.

### A strict gate

This one accepts only a `PASS` in which every check ran. Save it as `/tmp/lint-gate.sh` to try it, and adapt the options to your system:

```bash
#!/usr/bin/env bash
# Run it from the root of the checkout: lint-gate.sh CONFIG
set -u
config=${1:?usage: lint-gate.sh CONFIG}

report=$(python3 examples/dsp-linter/lint_dsp_config.py --config "$config" --json --speaker-mode biamp \
  --tweeter-channel tweeter_left --tweeter-channel tweeter_right \
  --ported-sub-channel sub_1 --ported-sub-channel sub_2 --port-tuning-hz 28)
status=$?
[ "$status" -le 1 ] || exit "$status"       # nothing was checked; the reason is on standard error

printf '%s' "$report" | python3 -c '
import json, sys

MAY_SKIP = set()                            # {"subsonic_highpass"} for a system without a ported sub

result = json.load(sys.stdin)
report = result["report"]
skipped = [check["name"] for check in report["checks"]
           if check["status"] == "skipped" and check["name"] not in MAY_SKIP]
for text in report["violations"] + report["warnings"] + [f"{name} was not checked" for name in skipped]:
    print("-", text)
accepted = result["verdict"] == "PASS" and not skipped
print("Verdict:", result["verdict"], "-", "accepted" if accepted else "REFUSED")
sys.exit(0 if accepted else 1)
'
```

The starter profile gets through:

```sh
bash /tmp/lint-gate.sh examples/dsp-profiles/active-biamp-dual-sub.yml; echo "exit status: $?"
```

```text
Verdict: PASS - accepted
exit status: 0
```

The misplaced limiter from [above](#from-standard-input), which had exit status 0, does not:

```sh
sed 's/woofer_peq_1, output_limiter\]/output_limiter, woofer_peq_1]/' "$profile" | bash /tmp/lint-gate.sh -; echo "exit status: $?"
```

```text
- Output 2: filters follow the limiter: woofer_peq_1.
- Output 3: filters follow the limiter: woofer_peq_1.
Verdict: WARN - REFUSED
exit status: 1
```

**Put the names of the outputs into the gate, not into the memory of the person who deploys.** That closes the
[trap](#the-trap-a-pass-that-checked-nothing) for good.

### Before a deploy

A sketch, which was not run for this guide: `./deploy.sh` stands for whatever brings the file to your system.

```sh
bash /path/to/lint-gate.sh my-config.yml && camilladsp --check my-config.yml && ./deploy.sh my-config.yml
```

- **Both checks, because they answer different questions.** `camilladsp --check` asks whether CamillaDSP can use the file, the linter whether
  it is dangerous.
- **Lint the file that is deployed**, after templates have been filled in, not the one it was made from.
- **Lint again after every change**, however small. A lost minus sign is a small change.

### GitHub Actions

For a repository that keeps your configuration, also a sketch that was not run. `OWNER` is the account that you get Garage Audio from, and
`COMMIT` a commit that you have tested, so that the rules do not change unnoticed. The gate is in your own repository:

```yaml
name: dsp-safety
on: [push, pull_request]
permissions:
  contents: read
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          path: my-dsp
      - uses: actions/checkout@v4
        with:
          repository: OWNER/garage-audio
          ref: COMMIT
          path: garage-audio
      - uses: actions/setup-python@v5
        with:
          python-version: '3.13'
      - name: Refuse an unsafe DSP configuration
        working-directory: garage-audio
        run: bash ../my-dsp/lint-gate.sh ../my-dsp/my-config.yml
```

Any exit status except 0 fails the step. If you call the auditor directly and pipe its output into another command such as `tee`, set
`pipefail` first, or the status of the pipe hides the FAIL. A failed job stops a deploy only if the deploy depends on it, for example with
`needs: lint`.

## Fixing failures

Work from the top: the first violation often causes the others. Then lint again.

| Violation contains | Remedy |
|---|---|
| `the chain reaches +… dB` | **Remove the boost.** The warnings name the filter. For more bass, cut what is too loud around it. For a mono sum, use -6.02 dB per side. For a resonance, lower the Q to 0.7071 |
| `has no limiter` | Add a `Limiter` as the last filter of that output. Check the step for `bypassed: true` |
| `the limiter allows +… dBFS` | Set `clip_limit` to 0 or below; [work out the real value](gain-staging-and-limiter-guide.md#5-set-the-limiter) for your drivers |
| `what follows the limiter raises its ceiling` | Move the limiter to the end |
| `feeds a tweeter and has no high-pass on every way to it` | Add the high-pass **after the last mixer**, on the tweeter output itself |
| `feeds a tweeter and has a high-pass at only … Hz` | Raise the corner to what the data sheet asks for, and move the woofer low-pass with it. **Never lower the floor to match** |
| `feeds a ported subwoofer and has …` | Add or raise the subsonic high-pass. Aim for 0.8 times the tuning, not for the 0.65 that just passes |
| `its high-pass is undone by the rest of the chain` | Remove the low shelf, Linkwitz transform or other boost below the high-pass |
| `the delay is negative` | Set it to 0 and delay the **other** outputs by that amount |
| `is not routed, so its protection cannot be checked` | Correct the name: a number from 0, or a label of the last mixer |
| `is unstable` | Calculate the coefficients again, or use a named type such as `Peaking` instead of `Free` |
| `the level cannot be verified` | If a filter is not valid, repair that first. Otherwise replace what cannot be evaluated by biquad, gain and delay filters |
| `names a filter that does not exist` | Correct the name in the pipeline, or define the filter |

And the warnings:

| Warning contains | Remedy |
|---|---|
| `boosts by … dB on its own` | Prefer a cut elsewhere. If you keep it, write next to the headroom gain what it is for |
| `filters follow the limiter` | Make the limiter the last step |
| `were taken for the tweeters` | Name them with `--tweeter-channel` |
| `the playback device has …` | Give the last mixer as many outputs as the playback device has channels |
| `has unknown fields` | Look for a typing error: the linter did not use that field |

**Two fixes that are none:** raising `--max-gain-db`, and leaving out the name of an output. Both turn the FAIL into a PASS and leave the
speaker as unprotected as before.

## Limits

**A PASS is not permission to play loud.** It says that the file breaks none of the rules above. It does not say:

- **That the limiter fits your drivers.** The linter wants a limiter at 0 dBFS or below, no more. It does **not** enforce the -12 to -0.1 dBFS that
  the [audio worker](safety-invariants.md#the-table) accepts: a `clip_limit` of exactly 0, or of -40, passes here. The
  [gain staging guide](gain-staging-and-limiter-guide.md#how-it-judges) checks that range and calculates a ceiling from amplifier and driver.
- **That 800 Hz suits your tweeter.** It is the lowest floor, not a recommendation.
- **That the slope is steep enough.** A first-order high-pass at 800 Hz passes, with only 6 dB per octave. Use 24 dB per octave for a tweeter
  unless you have a reason not to.
- **How loud it gets.** The volume faders of CamillaDSP are not in the file. One above 0 dB boosts what passed here.
- **Anything about speakers, amplifier or cables.** The linter believes you when you say that output 0 is a tweeter. If the plugs are swapped, a
  perfect file destroys it. [Identify the outputs](active-biamp-guide.md#5-first-power-on) first.
- **How high the peaks of music get.** The gain is that of steady tones. A filter can raise the peak of a waveform without any boost, which is one
  more reason to have the limiter last.

And about the tool itself:

- **Unnamed tweeters and ported subs are not checked.** If you name one tweeter of two, only that one is.
- **Coefficients in files are not read**, so a `Conv` filter with a file fails, whatever is in it. Volume and loudness filters and processors
  such as compressors fail too.
- **The YAML reader knows a subset**: what CamillaDSP configurations usually need. It refuses anchors, aliases, tags, block text (`|` and `>`), text
  over several lines, several documents and duplicate keys, with exit status 2, instead of guessing. Write such parts out, or convert the file to JSON
  with a full YAML library.
- **It does not replace `camilladsp --check`.** Device names, sample formats and buffer sizes are not looked at.
- **Nothing is applied, and nothing is read from a running system.** The file that you checked and the one that is playing can differ.

The full list is in [what is not covered](../dsp-linter.md#what-is-not-covered).

## After the PASS

1. Work out the [limiter ceiling](gain-staging-and-limiter-guide.md#step-by-step) for your amplifier and drivers.
2. Do the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist), with the amplifiers off.
3. Check which output drives what, **with the real tweeters disconnected**: [first power-on](active-biamp-guide.md#5-first-power-on).
4. Start with the volume all the way down, and stop at any buzz, rattle or smell.

## Two configurations, or an agent

The auditor judges one file. For the rest, use the linter directly:

- **What does a change do?** `garage-audio lint-dsp diff` shows how much louder each output can get:
  [compare two configurations](../dsp-linter.md#compare-two-configurations). It reads JSON only.
- **What does the response look like?** `garage-audio lint-dsp response`, also JSON only: [look at the response](../dsp-linter.md#look-at-the-response).
- **An agent** uses the read-only tool `dsp_lint_check` with the same checks: [ops MCP tools](../dsp-linter.md#ops-mcp-tools).

## Run the tests

```sh
python3 -m unittest examples/dsp-linter/test_dsp_lint.py -v
```

Found an unsafe configuration that passes, or a safe one that fails? A small example file is a very welcome contribution: see
[CONTRIBUTING.md](../../CONTRIBUTING.md). If it gets past a limit of the live system, [report it privately](../../SECURITY.md#reporting-a-vulnerability).

## Where next

- [DSP linter](../dsp-linter.md): every check, supported filter and command
- [Safety invariants](safety-invariants.md): all limits of the project, and what enforces them
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): the numbers the linter cannot know
- [Active bi-amp crossover and tweeter protection](active-biamp-guide.md): capacitor, channel order and power-on
- [Subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): how far the cone really moves
- [Speaker cabling and passive crossover guide](passive-crossover-and-cabling-guide.md): protection without DSP
- [ABX blind listening tests](abx-listening-tests-and-loudness-matching.md): is the safe configuration also the better one?
- [Starter CamillaDSP profiles](starter-dsp-profiles.md): three files to begin with
