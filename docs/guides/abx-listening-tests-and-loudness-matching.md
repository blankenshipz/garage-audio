# ABX Blind Listening Tests & Loudness-Matched Tuning Guide

Is the new target curve, EQ profile or crossover really different, or do you only expect it to be? This guide makes two configurations equally
loud, plans a blind test with enough trials, keeps your ears safe and says what the answers show. A small script does the arithmetic, and every
output on this page comes from it.

> **Status:** the levels and answers on this page are **illustrative assumptions**, and everything else is **calculated** from them. No
> listening test was held. The script and the advisors are advice only: they play nothing, switch nothing and change no setting.

> **The one rule: match the levels first, by cuts only.** Turn the louder one down until both are within 0.2 dB at the seat, better 0.1 dB. Without
> that, even a perfect score may show only that one was louder.

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Know why 0.2 dB matters, and how to get there | [Match the loudness](#match-the-loudness) |
| Choose 10, 12, 16 or 20 trials | [Choose the number of trials](#choose-the-number-of-trials) |
| Understand p-values and verdicts | [Read the result](#read-the-result) |
| Keep the test blind | [Keep it blind](#keep-it-blind) |
| Protect your ears | [Fatigue and hearing safety](#fatigue-and-hearing-safety) |
| Compare curves, crossovers or EQ revisions | [Three garage workflows](#three-garage-workflows) |
| See worked examples | [The four presets](#the-four-presets) |
| See a FAIL and a refusal | [When it says no](#when-it-says-no) |

Files: [`plan_abx_session.py`](../../examples/abx-listening/plan_abx_session.py), standard library only, and
[its tests](../../examples/abx-listening/test_abx_session.py). The script uses no network and writes no file.

## The short version

1. **Change one thing.** A and B differ only in what you want to judge.
2. **Measure both at the listening position**, with the same signal and the same meter setting.
3. **Turn the louder one down**, never the quieter one up, and **measure again**. Repeat until they are within 0.2 dB, better 0.1 dB.
4. **Fix the number of trials before you listen.** 16 is a good start.
5. **Give the listener only the worksheet.** A second person keeps the key and switches.
6. **Listen at 70 to 80 dBA**, for at most about 45 minutes at a time.
7. **Do all the planned trials**, then count.
8. **Only if a difference was heard, ask which one is better**, in a second test.

## Quick start

Run every command from the root of the checkout. `... (trimmed)` marks lines left out.

```sh
python3 examples/abx-listening/plan_abx_session.py --list-presets; echo "exit status: $?"
```

```text
Illustrative assumptions, not measurements:
peq-target-abx-pass: Equalizer towards a target curve against no equalizer, almost equally loud, clearly heard.
sub-crossover-inconclusive: Subwoofer crossover at 80 Hz against 100 Hz, levels matched, answers close to guessing.
unmatched-level-fail: New DSP profile 1.5 dB louder than the old one and compared without trims. Shown because the good score proves nothing.
fatigue-high-spl-warn: Limiter settings compared loud and for a long time, levels matched. Shown because it warns.
exit status: 0
```

You measured 76.4 dB for A and 75 dB for B, and want 20 trials. Choose your own seed, and do not tell it to the listener:

```sh
python3 examples/abx-listening/plan_abx_session.py --level-a-db 76.4 --level-b-db 75 --trials 20 --seed 4711; echo "exit status: $?"
```

```text
... (trimmed)
Level match, by cuts only:
     Configuration                 Measured        Trim  After trim    Residual
  A  PEQ to target curve           76.40 dB   -1.400 dB    75.00 dB    0.000 dB
  B  No PEQ                        75.00 dB    0.000 dB    75.00 dB    0.000 dB
  Difference as measured 1.4 dB, tolerance 0.2 dB

Trials (ABX, one-tailed):
  Trials                   20 at alpha 0.05
  Needed right answers     15 (k_critical, p = 0.0207)
  Power                    0.933 for a listener who is right 85 % of the time (target 0.8)
  Recommended trials       at least 13

Session:
  Length                   23.3 min: 3 clips of 20 s and 10 s rest per trial
  Listening level          75 dBA, NIOSH permits 80.6 h a day
  NIOSH dose               0.005 of 1

Checks:
  PASS  level_matching: The levels are matched by cuts only.
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.
... (trimmed)
exit status: 0
```

Turn A down by 1.4 dB, measure again, and do the 20 trials. If 16 answers were right:

```sh
python3 examples/abx-listening/plan_abx_session.py --level-a-db 76.4 --level-b-db 75 --trials 20 --seed 4711 --correct 16; echo "exit status: $?"
```

```text
... (trimmed)
Result:
  Right answers            16/20 (80.0 %)
  p-value                  0.005909
  Verdict                  statistically significant
  Wilson 95 % interval     58.4 to 91.9 % right
... (trimmed)
exit status: 0
```

**`--trials` without `--correct` makes a plan only.** The answers of the preset belong to its own number of trials and are dropped. All other values that
you do not give, such as names, clip length and listening level, still come from the preset, `peq-target-abx-pass` unless you name another.

## Match the loudness

Two biases spoil a comparison in which you know what is playing:

- **Louder sounds better.** The louder of two sounds is easily taken for the better one, even if the difference is too small to notice as loudness. It
  is heard as more detail, more bass or more space.
- **Expectation.** After an evening of tuning you expect an improvement, and an expected improvement is easily heard.

The blind test removes only the second. **A difference in loudness survives it**: the listener can tell X by its level, gets a high score, and the score says
nothing about the EQ. So matching within 0.1 to 0.2 dB comes before every comparison of target curves, EQ profiles, speakers or subwoofer settings. The script
treats more than 0.2 dB as invalid. 0.1 dB is a stricter goal.

### Cuts only

`compute_level_match` takes the quietest configuration as the target and turns the others down to it:

```text
trim_db = lowest level - measured level        (never above 0, in steps of 0.001 dB)
```

It never boosts, because a boost costs headroom and can clip. If the result is too quiet, choose another listening level for both.

### How to do it

1. Play the same steady, broadband signal, such as pink noise, for both. Start low.
2. Put the meter or microphone at the listening position and leave it there. Use the same weighting and a slow or averaged reading for A and B.
3. Give both levels to the script and set the trim **as a cut, equally on all speakers including the subwoofer**. Otherwise the trim changes the tonal balance.
4. **Measure both again.** The columns "After trim" and "Residual" are arithmetic: they show what the cut should give, not what is really played.
5. Repeat the measurement of A at the end. If two readings of the same configuration differ by 0.2 dB, the setup is not good enough to match to 0.2 dB.

Let the script judge the **second** measurement. Give the levels after the trim, with `--no-level-match`, because they now count as they are. `--tolerance-db 0.1` asks for
the stricter goal:

```sh
python3 examples/abx-listening/plan_abx_session.py --level-a-db 75.1 --level-b-db 75 --no-level-match --tolerance-db 0.1 --trials 16; echo "exit status: $?"
```

```text
... (trimmed)
Level match, by cuts only (NOT APPLIED, compared as measured):
     Configuration                 Measured        Trim  After trim    Residual
  A  PEQ to target curve           75.10 dB   -0.100 dB    75.00 dB    0.000 dB
  B  No PEQ                        75.00 dB    0.000 dB    75.00 dB    0.000 dB
  Difference as measured 0.1 dB, tolerance 0.1 dB
... (trimmed)
Checks:
  PASS  level_matching: Compared without trims, but only 0.1 dB apart (limit 0.1 dB).
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.
... (trimmed)
exit status: 0
```

"NOT APPLIED" means here that no further trim is counted.

With `dsp_set_channel_gain`, remember that the gain is **absolute**, from -24 to 0 dB: a channel at -3 dB that needs a trim of -0.8 dB gets -3.8 dB. See the
[MCP guide](mcp.md).

**One number does not match every frequency.** After an EQ change the bass can still be louder and the midrange quieter at the same total level. That is part of
what you compare, but the total depends on the signal and the weighting: A-weighting hardly counts deep bass. Note which one you used, and use the same for both.

### What if it was not matched?

Half a decibel is enough to spoil the good score of the first preset. `--level-mismatch-db` makes A the louder one, and `--no-level-match` says that no trim was applied:

```sh
python3 examples/abx-listening/plan_abx_session.py --level-mismatch-db 0.5 --no-level-match; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: FAIL
  Invalid blind test: match the levels and repeat it. The answers do not count.

Level match, by cuts only (NOT APPLIED, compared as measured):
     Configuration                 Measured        Trim  After trim    Residual
  A  PEQ to target curve           75.10 dB   -0.500 dB    74.60 dB    0.000 dB
  B  No PEQ                        74.60 dB    0.000 dB    74.60 dB    0.000 dB
  Difference as measured 0.5 dB, tolerance 0.2 dB
... (trimmed)
Checks:
  FAIL  level_matching: The levels were not matched and differ by 0.5 dB, more than the 0.2 dB
        allowed: the blind test is invalid, the louder one can be told by its loudness.
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  PASS  result: Significant by the numbers alone, but it does not count without matched levels.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.
... (trimmed)
exit status: 1
```

A higher `--tolerance-db` is accepted with a warning, but never excuses unmatched levels: without trims the limit stays at 0.2 dB.

## Choose the number of trials

In an ABX trial you hear A, B and X, and say whether X is A or B. A guess is right half the time, so the question is how many right answers luck can explain. The
test is **one-tailed**: only more right answers than chance count.

These rows come from `plan_listening_test` with `alpha` 0.05 and an expected accuracy of 0.85:

| Trials | Needed | p there | Power at 85 % | Power at 70 % | Length |
|---|---|---|---|---|---|
| 10 | 9 | 0.0107 | 0.544 | 0.149 | 11.7 min |
| 12 | 10 | 0.0193 | 0.736 | 0.253 | 14.0 min |
| 16 | 12 | 0.0384 | 0.921 | 0.450 | 18.7 min |
| 20 | 15 | 0.0207 | 0.933 | 0.416 | 23.3 min |

- **Needed** is `k_critical`, the fewest right answers with a p-value of at most `alpha`. **p there** is `p_at_k_critical`.
- **Power** is the probability that a listener who really hears it, and is right 85 % of the time, reaches that number. The target is 0.8.
- **Power at 70 %** is the same probability for somebody who hears only a small difference and is right 70 % of the time.
- Length: three clips of 20 s and 10 s of rest per trial.

| Trials | Use it for |
|---|---|
| 10 | A quick check of an obvious difference. Nearly half the time a real one is missed, and the script warns |
| 12 | Better, but still below the target power, so it warns too |
| **16** | **The default.** Enough for a clear difference, and you may be wrong 4 times |
| 20 | A little more power and a smaller p-value, if the listener stays fresh |

The smallest number with enough power is 13. **For a subtle difference none of these is enough**: at 70 % accuracy it takes 37 trials. Do them in blocks with long
breaks, but fix the total beforehand.

### A stricter limit: p < 0.01

With `alpha` 0.05, about one test in twenty or fewer finds a difference where there is none. Use 0.01 for a decision that costs money or work, or if you test many
things. Choose it **before** the test:

| Trials | Needed | p there | Power at 85 % | Power at 70 % | Length |
|---|---|---|---|---|---|
| 10 | 10 | 0.0010 | 0.197 | 0.028 | 11.7 min |
| 12 | 11 | 0.0032 | 0.443 | 0.085 | 14.0 min |
| 16 | 14 | 0.0021 | 0.561 | 0.099 | 18.7 min |
| 20 | 16 | 0.0059 | 0.830 | 0.238 | 23.3 min |

For this limit it takes 19 trials to reach the target power, so 20 is the first of the four that is enough. On the command line:

```sh
python3 examples/abx-listening/plan_abx_session.py --trials 16 --alpha 0.01; echo "exit status: $?"
```

```text
... (trimmed)
Trials (ABX, one-tailed):
  Trials                   16 at alpha 0.01
  Needed right answers     14 (k_critical, p = 0.0021)
  Power                    0.561 for a listener who is right 85 % of the time (target 0.8)
  Recommended trials       at least 19
... (trimmed)
Checks:
  PASS  level_matching: The levels are matched by cuts only.
  WARN  trials: The power is 0.56, below the target of 0.8: a real difference can easily be missed.
  PASS  hearing_safety: The level and the length of the session are safe.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.
... (trimmed)
exit status: 0
```

### Fewer than 5 trials show nothing

Four right out of four happens by luck once in 16 times, p = 0.0625. Not even a perfect score is enough:

```sh
python3 examples/abx-listening/plan_abx_session.py --trials 4 --correct 4; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: WARN
  Too few trials for any conclusion.
... (trimmed)
Trials (ABX, one-tailed):
  Trials                   4 at alpha 0.05
  Needed right answers     none is enough
  Power                    0.000 for a listener who is right 85 % of the time (target 0.8)
  Recommended trials       at least 13
... (trimmed)
Result:
  Right answers            4/4 (100.0 %)
  p-value                  0.0625
  Verdict                  underpowered
  Wilson 95 % interval     51.0 to 100.0 % right
... (trimmed)
Warnings:
  - With 4 trials not even a perfect score is significant at alpha 0.05.
  - With 4 counted trials not even a perfect score is significant at alpha 0.05.
... (trimmed)
exit status: 0
```

With 5 trials a perfect score is just significant (p = 0.03125), but the power is only 0.44. The advisor gives an evaluation with fewer than 8 trials at best a `warn`.

### Do not stop at a good moment

The p-value holds for **one look, after a number of trials fixed beforehand**. Suppose a listener who only guesses checks after every trial from the 5th to the
20th, and stops as soon as the score is significant. The chance of a false success is then not at most 5 % but about 10 %. Repeating the whole test until it works
has the same effect. If a test was too short, plan a new one with more trials and a new seed, and do not add the old answers.

## Read the result

| Verdict | Meaning | What to do |
|---|---|---|
| `statistically_significant` | The p-value is at most `alpha`: guessing is a poor explanation | If the levels were matched, a difference was heard. Ask next [which one is better](#then-which-one-is-better) |
| `inconclusive` | The answers fit guessing too | Keep the simpler and safer configuration, or plan a longer test |
| `underpowered` | With so few trials nothing could be significant | Plan a new test |

- **The p-value** is the probability of getting **at least this many right by guessing alone**. It is not the probability that the difference is imaginary, and
  a small one does not mean a large difference.
- **"Inconclusive" does not mean "no difference".** 9 of 16 fits guessing, and also a listener who hears a little. No ABX test proves that two things sound the same.
- **The Wilson interval** is the range of accuracies that fit the answers, at 95 %. For 9 of 16 it goes from 33.2 to 76.9 %: chance is inside, and so is 70 %. A wide
  interval says that the test was short. Read the verdict from the p-value, not from the interval: the interval has two sides, the test has one.
- **Significant does not mean better, or safe.** Check a new configuration with the [DSP linter](../dsp-linter.md) before you play it.
- **Far fewer right than chance** is `inconclusive` too. Check whether the key was mixed up.
- The result is for this listener, this music and this room.

## Keep it blind

You need two people: the listener, and one who switches.

- **The answer key is only in the `--json` output**, as `schedule` and `seed`. The same seed always gives the same key, so the seed is as secret as the key. The
  text output says only `(given, not shown)`, but the command itself is in the shell history.
- **Without `--seed` it is 0**, and anybody can work out the key. Always give one.
- Only the one who switches runs `--json`. The listener gets `plan.worksheet`, which has no key.
- The one who switches knows the answers: out of sight, and silent during the trials.
- **Hide every other clue**: the dashboard, a click, or a longer pause for one of the two. If X is the same as the clip before it, go through the same motions and wait as long.
- Use the same part of the same track within a trial.
- Do not say whether an answer was right before the end.

The person who switches gets the plan like this. It shows some fields and not the key, so it is safe to try:

```sh
python3 examples/abx-listening/plan_abx_session.py --trials 16 --seed 4711 --json | python3 -c '
import json, sys
data = json.load(sys.stdin)
print(data["status"], data["blind_test_valid"], data["level_mismatch_db"])
print(data["plan"]["statistics"]["k_critical"], data["plan"]["session"]["niosh_dose"])
print(data["plan"]["worksheet"][0])
'; echo "exit status: $?"
```

```text
PASS True 0.1
12 0.003858
{'trial': 1, 'prompt': 'Is X the same as A or B?', 'choices': ['A', 'B'], 'response': ''}
exit status: 0
```

`plan.schedule` has one row per trial with `hidden_assignment`: what X is.

## Fatigue and hearing safety

Tired ears guess, and loud ones get damaged. The script checks both:

| | Fine | `WARN` | `FAIL` |
|---|---|---|---|
| Level at the ears | Up to 85 dBA; **70 to 80 dBA is enough** | Above 85 dBA | Above 100 dBA |
| Length | Up to 45 minutes | Above 45 minutes | Above 240 minutes |
| NIOSH dose | Up to 1 | | Above 1 |

The dose follows the NIOSH criterion: 85 dBA for 8 hours, and half the time for every 3 dB more.

| Level | 80 dBA | 85 dBA | 88 dBA | 91 dBA | 94 dBA | 97 dBA | 100 dBA |
|---|---|---|---|---|---|---|---|
| Permitted a day | 25.4 h | 8 h | 4 h | 2 h | 1 h | 30 min | 15 min |

- **It counts this session alone.** Power tools and other music on the same day come on top.
- **240 minutes is also the play cap of Garage Audio**: music stops after 4 hours ([playback cap](safety-invariants.md#playback-cap)). It is a limit for a forgotten
  system, not a goal for a listening test.
- Rests count as if they were loud, so the dose is on the safe side.
- If your ears ring, or everything sounds dull, stop for the day. Nothing here replaces a sound level meter or medical advice.

The computed length holds only clips and rests. Set-up, breaks and slow switching come on top, so check the real length with `--session-minutes`:

```sh
python3 examples/abx-listening/plan_abx_session.py --trials 20 --session-minutes 60; echo "exit status: $?"
```

```text
... (trimmed)
Session:
  Length                   23.3 min: 3 clips of 20 s and 10 s rest per trial
  Listening level          75 dBA, NIOSH permits 80.6 h a day
  NIOSH dose               0.005 of 1
  Given session            60 min, NIOSH dose 0.012 if loud all the time

Checks:
  PASS  level_matching: The levels are matched by cuts only.
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  WARN  session_minutes: The given session of 60 minutes is longer than 45: ears get tired.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.
... (trimmed)
exit status: 0
```

Five hours at 80 dBA are harmless by dose, but too long:

```sh
python3 examples/abx-listening/plan_abx_session.py --trials 20 --session-minutes 300 --target-spl-dba 80; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: FAIL
  Plan only: no answers were given yet.
... (trimmed)
Session:
  Length                   23.3 min: 3 clips of 20 s and 10 s rest per trial
  Listening level          80 dBA, NIOSH permits 25.4 h a day
  NIOSH dose               0.015 of 1
  Given session            300 min, NIOSH dose 0.197 if loud all the time
... (trimmed)
Violations:
  - The given session of 300 minutes is longer than 240.
... (trimmed)
exit status: 1
```

And 101 dBA fails in less than 20 minutes:

```sh
python3 examples/abx-listening/plan_abx_session.py --trials 16 --target-spl-dba 101; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: FAIL
  Plan only: no answers were given yet.
... (trimmed)
Session:
  Length                   18.7 min: 3 clips of 20 s and 10 s rest per trial
  Listening level          101 dBA, NIOSH permits 0.198 h a day
  NIOSH dose               1.568 of 1
... (trimmed)
Violations:
  - The listening level of 101 dBA is above the limit of 100 dBA. The session gives 1.57 times the
    daily noise dose that NIOSH permits.
... (trimmed)
exit status: 1
```

### Can the system play that level cleanly?

If the amplifier clips in one configuration, you compare clipping. Any of the four headroom options adds the check of the [loudness planner](../loudness-planner.md):

```sh
python3 examples/abx-listening/plan_abx_session.py --trials 16 --listening-preset focused_listening --sensitivity-db 88 --amp-watts 100 --distance-m 3; echo "exit status: $?"
```

```text
... (trimmed)
Headroom:
  Speakers and amplifier   88 dB (1 W, 1 m), 100 W, 3 m away
  Margin above the peaks   11.5 dB

Checks:
  PASS  level_matching: The levels are matched by cuts only.
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  PASS  headroom: 11.5 dB of headroom above the peaks.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.
... (trimmed)
exit status: 0
```

`--listening-preset` uses only the crest factor of that preset; the level stays that of the session. Not enough headroom is a `FAIL`.

## Three garage workflows

All three follow the same steps:

1. Save each configuration as a snapshot or profile, so that you can always go back ([snapshots](../agent-tools.md#speaker-alignment-and-snapshots)).
2. Measure both, set the cut on the louder one, and measure again. **Save the trimmed version**: the trim belongs to the configuration.
3. Plan with the script, listen, count, and run the script again with `--correct`.

> **The A/B compare in the dashboard is not a blind test.** It shows which one is active, and it does not match the levels. Every change there also stops
> playback, so a trial takes longer than calculated ([dashboard](../dashboard.md#sound-listening-presets-and-ab-compare)). It is handy for switching, if the listener
> cannot see it, every switch takes equally long, and the levels are matched beforehand.

### House curve against flat

A house curve has more bass than treble; in Garage Audio, `harman-garage` against `flat-reference` ([target curves](../target-curves.md)). Because the EQ only cuts, the
two plans cut different amounts, and **the levels nearly always differ**.

1. Make both EQ plans from the same measurement, with the same highest frequency to correct.
2. Match them with pink noise. Suppose the flat one is 1.8 dB quieter:

```sh
python3 examples/abx-listening/plan_abx_session.py --level-a-db 76.8 --level-b-db 75 --trials 16; echo "exit status: $?"
```

```text
... (trimmed)
Level match, by cuts only:
     Configuration                 Measured        Trim  After trim    Residual
  A  PEQ to target curve           76.80 dB   -1.800 dB    75.00 dB    0.000 dB
  B  No PEQ                        75.00 dB    0.000 dB    75.00 dB    0.000 dB
  Difference as measured 1.8 dB, tolerance 0.2 dB

Trials (ABX, one-tailed):
  Trials                   16 at alpha 0.05
  Needed right answers     12 (k_critical, p = 0.0384)
  Power                    0.921 for a listener who is right 85 % of the time (target 0.8)
  Recommended trials       at least 13
... (trimmed)
Checks:
  PASS  level_matching: The levels are matched by cuts only.
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.
... (trimmed)
exit status: 0
```

3. Choose music with bass and voice. Such a difference is usually easy to hear, so 16 trials will do. The more interesting question is the preference.

The names in the output are those of the preset. They cannot be changed on the command line, only [from Python](#use-it-from-python).

### Two subwoofer crossovers

80 against 100 Hz, or a slope of 12 against 24 dB per octave.

1. **Align each one for itself first.** Another frequency or slope changes the phase, and so the best delay and polarity ([phase advisor](../phase-advisor.md)).
   Otherwise you compare a good alignment with a bad one.
2. Match the levels with a signal that contains the crossover region, not with a 1 kHz tone, which does not see the change.
3. Use music with a steady bass line and longer clips. Start from the preset:

```sh
python3 examples/abx-listening/plan_abx_session.py --preset sub-crossover-inconclusive --trials 20 --clip-seconds 30; echo "exit status: $?"
```

```text
... (trimmed)
Level match, by cuts only:
     Configuration                 Measured        Trim  After trim    Residual
  A  Crossover 80 Hz               76.00 dB    0.000 dB    76.00 dB    0.000 dB
  B  Crossover 100 Hz              76.80 dB   -0.800 dB    76.00 dB    0.000 dB
  Difference as measured 0.8 dB, tolerance 0.2 dB

Trials (ABX, one-tailed):
  Trials                   20 at alpha 0.05
  Needed right answers     15 (k_critical, p = 0.0207)
  Power                    0.933 for a listener who is right 85 % of the time (target 0.8)
  Recommended trials       at least 13

Session:
  Length                   33.3 min: 3 clips of 30 s and 10 s rest per trial
  Listening level          76 dBA, NIOSH permits 64 h a day
  NIOSH dose               0.009 of 1

Checks:
  PASS  level_matching: The levels are matched by cuts only.
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.
... (trimmed)
exit status: 0
```

The subwoofer crossover of the Garage Audio layouts is LR4, 24 dB per octave, with adjustable frequencies. To compare slopes you need another crossover, such as the one in a
subwoofer amplifier. **Never test by removing or lowering a protective high-pass**, whether of a tweeter or of a ported subwoofer.

### Is the new EQ revision audible?

You added two small cuts. Before you keep them, find out if anybody can hear them.

1. Look at what really changed with the [profile diff advisor](../profile-diff-advisor.md). It also tells whether a protection was lost.
2. Expect a small difference. At 70 % accuracy, 16 trials find it less than half the time; plan 37:

```sh
python3 examples/abx-listening/plan_abx_session.py --trials 37 --clip-seconds 15; echo "exit status: $?"
```

```text
... (trimmed)
Trials (ABX, one-tailed):
  Trials                   37 at alpha 0.05
  Needed right answers     24 (k_critical, p = 0.0494)
  Power                    0.999 for a listener who is right 85 % of the time (target 0.8)
  Recommended trials       at least 13

Session:
  Length                   33.9 min: 3 clips of 15 s and 10 s rest per trial
  Listening level          75 dBA, NIOSH permits 80.6 h a day
  NIOSH dose               0.007 of 1

Checks:
  PASS  level_matching: The levels are matched by cuts only.
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.
... (trimmed)
exit status: 0
```

The script works out power and recommended trials for 85 % accuracy only. For another value call `plan_listening_test` with `expected_accuracy`, as
[below](#use-it-from-python).

3. If the result is inconclusive, keep the revision with fewer filters.

### Then: which one is better?

ABX says **whether** there is a difference, not which one is better. After a significant result, hold a second blind test of the type `ab_preference`: two clips per trial, and
the listener says which one they prefer, the first or the second. The levels stay matched. The test is **two-tailed**, because either one can win, so
it needs more agreement: 13 of 16 instead of 12.

The script does ABX only. Use the advisor [from Python](#use-it-from-python) or by the command `garage-audio listening-test`
([command line](../listening-test-advisor.md#command-line)). Use the key to turn `first` and `second` into votes for A and B.

## The four presets

| Preset | Compares | Status | What it teaches |
|---|---|---|---|
| `peq-target-abx-pass` | EQ to a target curve against no EQ | `PASS` | What a good test looks like |
| `sub-crossover-inconclusive` | Crossover at 80 against 100 Hz | `WARN` | Close to guessing shows nothing |
| `unmatched-level-fail` | A new DSP profile, 1.5 dB louder | `FAIL` | A top score that does not count |
| `fatigue-high-spl-warn` | Limiter settings, loud and long | `WARN` | A valid result, with a risk for the ears |

### EQ against no EQ: PASS

```sh
python3 examples/abx-listening/plan_abx_session.py --preset peq-target-abx-pass; echo "exit status: $?"
```

```text
ABX listening session

Preset: peq-target-abx-pass
  Equalizer towards a target curve against no equalizer, almost equally loud, clearly heard.
  ILLUSTRATIVE ASSUMPTIONS: The preset values are illustrative assumptions, not measurements.
  Replace them with your own.

OVERALL STATUS: PASS
  A difference was heard. This does not say which one is better.

Level match, by cuts only:
     Configuration                 Measured        Trim  After trim    Residual
  A  PEQ to target curve           75.10 dB   -0.100 dB    75.00 dB    0.000 dB
  B  No PEQ                        75.00 dB    0.000 dB    75.00 dB    0.000 dB
  Difference as measured 0.1 dB, tolerance 0.2 dB

Trials (ABX, one-tailed):
  Trials                   16 at alpha 0.05
  Needed right answers     12 (k_critical, p = 0.0384)
  Power                    0.921 for a listener who is right 85 % of the time (target 0.8)
  Recommended trials       at least 13

Session:
  Length                   18.7 min: 3 clips of 20 s and 10 s rest per trial
  Listening level          75 dBA, NIOSH permits 80.6 h a day
  NIOSH dose               0.004 of 1

Result:
  Right answers            14/16 (87.5 %)
  p-value                  0.00209
  Verdict                  statistically significant
  Wilson 95 % interval     64.0 to 96.5 % right

Checks:
  PASS  level_matching: The levels are matched by cuts only.
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  PASS  result: The result is statistically significant.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.

Violations:
  - none

Warnings:
  - none

Advice:
  - Give the listener only the worksheet; schedule, seed and inputs reveal the answers.
  - The fixed seed 0 was used, so the schedule is always the same: give a seed the listener does not
    know.
  - Keep to the planned number of trials: stopping at a good moment makes chance look like a result.
  - Apply every trim as a cut, then measure the levels again before the test.
  - The difference is audible if the levels were matched. This does not say which one is better:
    test that with ab_preference before changing anything.

Notes:
  - The preset values are illustrative assumptions, not measurements. Replace them with your own.
  - The answer key is only in the --json output (schedule and seed). Do not show that to the
    listener.
  - Read-only: nothing was changed and no sound was played.
exit status: 0
```

14 of 16 are right where 12 are needed. The levels were only 0.1 dB apart as measured, and the trim removes the rest.

### Two crossovers: WARN

```sh
python3 examples/abx-listening/plan_abx_session.py --preset sub-crossover-inconclusive; echo "exit status: $?"
```

```text
ABX listening session

Preset: sub-crossover-inconclusive
  Subwoofer crossover at 80 Hz against 100 Hz, levels matched, answers close to guessing.
  ILLUSTRATIVE ASSUMPTIONS: The preset values are illustrative assumptions, not measurements.
  Replace them with your own.

OVERALL STATUS: WARN
  No audible difference was shown, which does not prove that there is none.

Level match, by cuts only:
     Configuration                 Measured        Trim  After trim    Residual
  A  Crossover 80 Hz               76.00 dB    0.000 dB    76.00 dB    0.000 dB
  B  Crossover 100 Hz              76.80 dB   -0.800 dB    76.00 dB    0.000 dB
  Difference as measured 0.8 dB, tolerance 0.2 dB

Trials (ABX, one-tailed):
  Trials                   16 at alpha 0.05
  Needed right answers     12 (k_critical, p = 0.0384)
  Power                    0.921 for a listener who is right 85 % of the time (target 0.8)
  Recommended trials       at least 13

Session:
  Length                   22.7 min: 3 clips of 25 s and 10 s rest per trial
  Listening level          76 dBA, NIOSH permits 64 h a day
  NIOSH dose               0.006 of 1

Result:
  Right answers            9/16 (56.2 %)
  p-value                  0.4018
  Verdict                  inconclusive
  Wilson 95 % interval     33.2 to 76.9 % right

Checks:
  PASS  level_matching: The levels are matched by cuts only.
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  WARN  result: The answers do not differ enough from chance to show anything.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.

Violations:
  - none

Warnings:
  - The answers do not differ enough from chance to show anything.

Advice:
  - Give the listener only the worksheet; schedule, seed and inputs reveal the answers.
  - The fixed seed 0 was used, so the schedule is always the same: give a seed the listener does not
    know.
  - Keep to the planned number of trials: stopping at a good moment makes chance look like a result.
  - Apply every trim as a cut, then measure the levels again before the test.
  - No audible benefit is shown, which does not prove that there is none. Keep the simpler and safer
    DSP configuration, or plan a new test.

Notes:
  - The preset values are illustrative assumptions, not measurements. Replace them with your own.
  - The answer key is only in the --json output (schedule and seed). Do not show that to the
    listener.
  - Read-only: nothing was changed and no sound was played.
exit status: 0
```

9 of 16 or better happens by guessing in 40 % of all tests. That does not show that the crossovers sound the same. The exit status is 0, so read the status or the verdict.

### Unmatched levels: FAIL

```sh
python3 examples/abx-listening/plan_abx_session.py --preset unmatched-level-fail; echo "exit status: $?"
```

```text
ABX listening session

Preset: unmatched-level-fail
  New DSP profile 1.5 dB louder than the old one and compared without trims. Shown because the good
  score proves nothing.
  ILLUSTRATIVE ASSUMPTIONS: The preset values are illustrative assumptions, not measurements.
  Replace them with your own.

OVERALL STATUS: FAIL
  Invalid blind test: match the levels and repeat it. The answers do not count.

Level match, by cuts only (NOT APPLIED, compared as measured):
     Configuration                 Measured        Trim  After trim    Residual
  A  New DSP profile               79.50 dB   -1.500 dB    78.00 dB    0.000 dB
  B  Old DSP profile               78.00 dB    0.000 dB    78.00 dB    0.000 dB
  Difference as measured 1.5 dB, tolerance 0.2 dB

Trials (ABX, one-tailed):
  Trials                   16 at alpha 0.05
  Needed right answers     12 (k_critical, p = 0.0384)
  Power                    0.921 for a listener who is right 85 % of the time (target 0.8)
  Recommended trials       at least 13

Session:
  Length                   18.7 min: 3 clips of 20 s and 10 s rest per trial
  Listening level          78 dBA, NIOSH permits 40.3 h a day
  NIOSH dose               0.008 of 1

Result (INVALID, the levels were not matched):
  Right answers            15/16 (93.8 %)
  p-value                  0.0002594
  Verdict                  statistically significant
  Wilson 95 % interval     71.7 to 98.9 % right

Checks:
  FAIL  level_matching: The levels were not matched and differ by 1.5 dB, more than the 0.2 dB
        allowed: the blind test is invalid, the louder one can be told by its loudness.
  PASS  trials: The number of trials suits the expected accuracy.
  PASS  hearing_safety: The level and the length of the session are safe.
  PASS  result: Significant by the numbers alone, but it does not count without matched levels.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.

Violations:
  - The levels were not matched and differ by 1.5 dB, more than the 0.2 dB allowed: the blind test
    is invalid, the louder one can be told by its loudness.

Warnings:
  - none

Advice:
  - Apply the trims as cuts, measure again, and repeat the whole test with a new seed.
  - Give the listener only the worksheet; schedule, seed and inputs reveal the answers.
  - The fixed seed 0 was used, so the schedule is always the same: give a seed the listener does not
    know.
  - Keep to the planned number of trials: stopping at a good moment makes chance look like a result.
  - Apply every trim as a cut, then measure the levels again before the test.

Notes:
  - The preset values are illustrative assumptions, not measurements. Replace them with your own.
  - The answer key is only in the --json output (schedule and seed). Do not show that to the
    listener.
  - Read-only: nothing was changed and no sound was played.
exit status: 1
```

The best score of the four, and the only one that is worthless. The check `result` passes by the numbers alone; `level_matching` overrules it. The trim of -1.5 dB is
what should have been applied.

### Loud and long: WARN

```sh
python3 examples/abx-listening/plan_abx_session.py --preset fatigue-high-spl-warn; echo "exit status: $?"
```

```text
ABX listening session

Preset: fatigue-high-spl-warn
  Limiter settings compared loud and for a long time, levels matched. Shown because it warns.
  ILLUSTRATIVE ASSUMPTIONS: The preset values are illustrative assumptions, not measurements.
  Replace them with your own.

OVERALL STATUS: WARN
  A difference was heard. This does not say which one is better.

Level match, by cuts only:
     Configuration                 Measured        Trim  After trim    Residual
  A  Limiter -1 dBFS               88.40 dB   -0.400 dB    88.00 dB    0.000 dB
  B  Limiter -3 dBFS               88.00 dB    0.000 dB    88.00 dB    0.000 dB
  Difference as measured 0.4 dB, tolerance 0.2 dB

Trials (ABX, one-tailed):
  Trials                   24 at alpha 0.05
  Needed right answers     17 (k_critical, p = 0.0320)
  Power                    0.980 for a listener who is right 85 % of the time (target 0.8)
  Recommended trials       at least 13

Session:
  Length                   48.0 min: 3 clips of 35 s and 15 s rest per trial
  Listening level          88 dBA, NIOSH permits 4 h a day
  NIOSH dose               0.200 of 1

Result:
  Right answers            19/24 (79.2 %)
  p-value                  0.003305
  Verdict                  statistically significant
  Wilson 95 % interval     59.5 to 90.8 % right

Checks:
  PASS  level_matching: The levels are matched by cuts only.
  PASS  trials: The number of trials suits the expected accuracy.
  WARN  hearing_safety: The listening level of 88 dBA is above 85 dBA, which harms the hearing over
        time. The session takes 48 minutes: ears get tired after about 45.
  PASS  result: The result is statistically significant.
  PASS  advisor_audit: The advisor results agree with their inputs, and nothing was applied.

Violations:
  - none

Warnings:
  - The listening level of 88 dBA is above 85 dBA, which harms the hearing over time. The session
    takes 48 minutes: ears get tired after about 45.

Advice:
  - Listen at 85 dBA or less; 70 to 80 dBA is enough to hear differences.
  - Split the trials into blocks with a long break in between.
  - Give the listener only the worksheet; schedule, seed and inputs reveal the answers.
  - The fixed seed 0 was used, so the schedule is always the same: give a seed the listener does not
    know.
  - Keep to the planned number of trials: stopping at a good moment makes chance look like a result.
  - Apply every trim as a cut, then measure the levels again before the test.
  - The difference is audible if the levels were matched. This does not say which one is better:
    test that with ab_preference before changing anything.

Notes:
  - The preset values are illustrative assumptions, not measurements. Replace them with your own.
  - The answer key is only in the --json output (schedule and seed). Do not show that to the
    listener.
  - Read-only: nothing was changed and no sound was played.
exit status: 0
```

The result counts, but the session was above 85 dBA and longer than 45 minutes. At 88 dBA, these 48 minutes use 20 % of the daily dose. Quieter, and in two blocks, it would be a
`PASS`.

## When it says no

### Not valid or not safe: exit status 1

A `FAIL` has one of these reasons, listed under "Violations":

- The levels were not matched and differ by more than 0.2 dB.
- The level is above 100 dBA, the dose above 1, or the length above 240 minutes.
- The amplifier and speakers do not reach the level with headroom, if you asked for that check.
- An advisor reports a failure, such as levels that are more than 24 dB apart.

### Invalid input: exit status 2

One line on standard error, and no plan. More right answers than trials:

```sh
python3 examples/abx-listening/plan_abx_session.py --trials 16 --correct 17; echo "exit status: $?"
```

```text
error: --correct 17 is more than the 16 trials
exit status: 2
```

Not a number:

```sh
python3 examples/abx-listening/plan_abx_session.py --target-spl-dba loud; echo "exit status: $?"
```

```text
error: argument --target-spl-dba: 'loud' is not a finite number
exit status: 2
```

Three levels that can contradict each other:

```sh
python3 examples/abx-listening/plan_abx_session.py --level-a-db 76 --level-b-db 75 --level-mismatch-db 1; echo "exit status: $?"
```

```text
error: --level-mismatch-db cannot be combined with both --level-a-db and --level-b-db
exit status: 2
```

## Options

| Option | Meaning |
|---|---|
| `--preset`, `--list-presets` | Starting values, and the list of them |
| `--level-a-db`, `--level-b-db` | Measured levels at the seat |
| `--level-mismatch-db` | A is this much louder than B. Not together with both levels |
| `--tolerance-db` | Allowed difference, 0 to 3 dB, default 0.2. A looser one warns |
| `--level-match`, `--no-level-match` | Whether the trims were applied |
| `--trials` | 1 to 500. Without `--correct` only a plan is made |
| `--correct` | Right answers |
| `--alpha` | Significance level, above 0 and below 0.5, default 0.05 |
| `--seed` | Of the hidden key. Keep it from the listener |
| `--target-spl-dba` | Listening level, 30 to 130 dBA |
| `--clip-seconds`, `--rest-seconds` | One clip, 1 to 600 s, and the rest per trial, 0 to 600 s |
| `--session-minutes` | Real length with breaks and set-up, 1 to 1440 minutes |
| `--listening-preset`, `--sensitivity-db`, `--amp-watts`, `--distance-m` | Any of these adds the headroom check |
| `--json` | Everything, **with the answer key** |

| Exit | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. **Read the status**: an inconclusive test exits with 0 too |
| 1 | `FAIL`: levels not matched, or an unsafe session |
| 2 | Invalid arguments. One `error:` line on standard error |

## Use it from Python

The script combines two modules, `garage_audio/listening_test_advisor.py` and `garage_audio/loudness_planner.py`:

| Module | Function | What it contributes |
|---|---|---|
| [`listening_test_advisor`](../listening-test-advisor.md) | `compute_level_match(configs, *, tolerance_db=0.2, max_cut_db=24.0)` | The trims, by cuts only, for 2 to 6 configurations |
| | `plan_listening_test(*, test_type='abx', trials=16, ...)` | Needed answers, power, key, worksheet, length and dose |
| | `evaluate_listening_results(*, test_type='abx', trials, correct=None, ...)` | p-value, Wilson interval and verdict |
| | `audit_listening_test(plan)` | Works out a result of the other three again and compares. Never raises |
| [`loudness_planner`](../loudness-planner.md) | `plan_safe_listening(preset, ...)` | Headroom of amplifier and speakers. Behind the headroom options |

The first three raise `ListeningTestAdvisorError`, a `ValueError`, for invalid input. Every result says `applied: False`.

The house curve test from above, a plan for a small difference, and a preference test:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio import listening_test_advisor as advisor

levels = [{'id': 'house', 'label': 'House curve', 'measured_spl_db': 76.8},
          {'id': 'flat', 'label': 'Flat', 'measured_spl_db': 75.0}]
match = advisor.compute_level_match(levels)
print({row['id']: row['trim_db'] for row in match['configs']}, match['status'])

plan = advisor.plan_listening_test(trials=16, seed=4711, listening_spl_dba=75, clip_seconds=20, configs=levels)
print(plan['statistics']['k_critical'], plan['statistics']['power'], plan['status'])
print('audit:', advisor.audit_listening_test(plan)['ok'])

small = advisor.plan_listening_test(trials=16, expected_accuracy=0.7, configs=levels)
print(small['statistics']['power'], small['statistics']['recommended_trials'], small['status'])

heard = advisor.evaluate_listening_results(trials=16, correct=13)
print(heard['verdict'], round(heard['p_value'], 4), heard['wilson_ci_95'])

better = advisor.evaluate_listening_results(test_type='ab_preference', trials=20, prefer_a=14, prefer_b=4)
print(better['verdict'], round(better['p_value'], 4), better['ties'], better['recommendation'])
PY
```

```text
{'house': -1.8, 'flat': 0.0} pass
12 0.920949 pass
audit: True
0.449904 37 warn
statistically_significant 0.0106 {'low': 0.569911, 'high': 0.934084}
statistically_significant 0.0309 2 A is preferred. Use it only if the levels were matched and it passes the other safety checks.
```

- `audit_listening_test` works from the stored inputs. It cannot know whether you applied the trims.
- In the preference test, the 2 answers that are missing from 20 are ties. They are reported, but do not count.
- `plan['schedule']` is the key; give the listener only `plan['worksheet']`.

## Limitations

- **It takes the levels as given.** A wrong measurement gives wrong trims, and a mark at `level_matching` means only that the arithmetic is right.
- **One level per configuration** does not make them equally loud at every frequency.
- **The statistics assume independent trials** and a number fixed beforehand. Tired ears and a listener who sees the switch are not covered.
- **Several tests find something by luck.** With several listeners or tracks, about one test in twenty is significant by chance at an `alpha` of 0.05.
- **The limits for level and length are for planning.** Nothing measures the real level, and peaks are not in the dose.
- **The headroom check** takes the dBA of the session as average dB SPL. Deep bass needs more power than that.

More under the limitations of the [listening test advisor](../listening-test-advisor.md#limitations) and the [loudness planner](../loudness-planner.md#limitations).

## Run the tests

```sh
python3 -m unittest examples/abx-listening/test_abx_session.py -v
```

## Where next

- [Speaker placement and imaging](speaker-placement-and-imaging-guide.md): move the speakers before you compare EQs
- [Measurement microphone and sweep QA](measurement-mic-and-sweep-qa.md): levels you can trust
- [Measure, improve, verify](measure-improve-verify.md): the whole loop, with cuts only
- [Gain staging and the safety limiter](gain-staging-and-limiter-guide.md): headroom for both configurations
- [Add a second subwoofer](multi-sub-walkthrough.md): even bass at more than one seat
- [Audio and DSP glossary](audio-dsp-glossary.md#abx-test-and-p-value): the terms in short
