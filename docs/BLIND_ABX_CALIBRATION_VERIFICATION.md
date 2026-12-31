# Blind ABX calibration verification

You cut a room mode, delayed the subwoofer or added a loudness contour, and now it sounds better. **Does it, or is it only louder, or only new?**
A helper, 16 short clips and one script give you an answer that you can show to somebody else.

This page is the short path from a finished tweak to a verdict. The reasons, power calculations and hearing limits are in the
[ABX and loudness matching guide](guides/abx-listening-tests-and-loudness-matching.md).

> **Status:** the example sessions are **synthetic**. Nobody measured or heard them. The scorer reads JSON files; it plays nothing and changes no setting.

## Try it now

No speakers needed, only a checkout and Python 3:

```sh
python3 examples/abx-listening-tests/score_abx_session.py
```

This is the full output:

```text
Garage Audio blind ABX scorer
Level match: at most 0.20 dB. p: exact one-tailed binomial. CI: Wilson, two-sided 95 %.

Session                              B-A dB    Right   p-value        95% CI  Verdict
-----------------------------------  ------  -------  --------  ------------  -------------------------
01-before-after-room-eq.json          -0.08    14/16    0.0021    64.0-96.5%  STATISTICALLY_SIGNIFICANT
02-sub-delay-alignment-abx.json       +0.10    13/16    0.0106    57.0-93.4%  STATISTICALLY_SIGNIFICANT
03-level-mismatch-bias-warning.json   +1.20    15/16    0.0003    71.7-98.9%  LEVEL_MISMATCH_INVALID

01-before-after-room-eq.json (SYNTHETIC example data)
  A: Untreated 2-car garage, no correction EQ
  B: Same garage, cut-only PEQ on the room peaks
  The listener can tell A from B. Which one is better needs a blind preference test.

02-sub-delay-alignment-abx.json (SYNTHETIC example data)
  A: Subwoofer 0 ms, arrives early at the crossover
  B: Subwoofer delayed 7.5 ms to arrive with the mains
  The listener can tell A from B. Which one is better needs a blind preference test.

03-level-mismatch-bias-warning.json (SYNTHETIC example data)
  A: Reference preset
  B: Loudness contour, not level-matched
  B is 1.20 dB louder, limit 0.20 dB. The score does not count: match and repeat.

All 3 bundled sessions are valid files and give the expected verdict.
```

- **Sessions 01 and 02** are level-matched, and guessing is a poor explanation for the scores. The change is audible to this listener. "Improvement" is a
  [second question](#audible-is-not-better).
- **Session 03 has the best score and the worst evidence.** B is 1.2 dB louder, so the listener can pick it out without noticing the contour at all.
  The mismatch overrules the p-value.

## Why 0.2 dB comes first

**Louder is easily taken for better.** A small step in level is often not heard as "louder" but as more detail, more bass or more space. Most tweaks
change the level as a side effect: a cut makes the sound quieter, an aligned subwoofer adds up better around the crossover, a contour shifts the balance.

A blind test takes away expectation, but **not** loudness. If B is louder, X can be told by its level, and an honest listener gets a high score for the wrong
reason. So this kit accepts a session only if `|level_a_lufs - level_b_lufs|` is at most **0.20 dB**. Aim for 0.1 dB. (A difference of 1 LU is 1 dB.)

The limit is a practical rule, not a guarantee. One number cannot match every frequency, and LUFS gives little weight to the deepest bass: after a
subwoofer change, two equal LUFS values can still differ in bass level. That is part of what you compare, so say so in `notes`.

## The 10-minute blind test

The 10 minutes are the 16 trials. Preparing and matching come before them.

### Prepare: two sounds, one difference

1. **Save both conditions** as [DSP snapshots](agent-tools.md#speaker-alignment-and-snapshots), so that they come back exactly. For a first try, use
   [Reference / Flat and Vocal Clarity](dashboard.md#sound-listening-presets-and-ab-compare) from the Sound card: built-in presets only cut.
2. **Capture A and B at the seat.** Same microphone position, same input gain, same steady pink noise, same length. Keep the noise well above the noise of the garage.
3. **Read the integrated loudness** of each recording in any LUFS meter. With FFmpeg, take `I:` from the summary at the end:

   ```sh
   ffmpeg -nostats -i a.wav -af ebur128 -f null -
   ffmpeg -nostats -i b.wav -af ebur128 -f null -
   ```

   The numbers are relative to your recording gain, not SPL. Only the difference counts.
4. **Turn the louder one down**, by the same amount on every speaker and the subwoofer. Never turn the quieter one up. With the agent tools this is
   `trim_db` of `audio_speaker_align_set`. Save that condition again.
5. **Capture both again.** The second pair of values goes into the session file. If two captures of A already differ by 0.2 dB, fix the setup first.

**The dashboard's A/B compare does not match levels**, and it goes back only one step. That is why the trimmed versions need snapshots.

### Make a secret key

The helper runs this out of sight of the listener, and keeps the result:

```sh
python3 -c 'import secrets; print("".join(secrets.choice("AB") for _ in range(16)))'
```

Do not make up a "random" order yourself: people avoid long runs, and a listener can guess that.

### Listen

1. Play music at a comfortable level, 70 to 80 dBA. The listener hears A and B by name until both are familiar.
2. For each trial the helper sets X from the key, and plays the same passage for about 15 seconds. The listener writes A or B. No feedback until the end.
3. Allow about 20 seconds between clips. 16 trials of 35 seconds are 9 minutes and 20 seconds. If switching takes longer in your setup, take the time.
4. Do all 16 trials, then stop. Stopping early at a good score makes the p-value wrong.

**Hide the switch.** Changing a preset stops playback, so stop and restart on **every** trial, with the same pause, also when X stays the same.
Keep the dashboard, and the helper's face, out of view.

### Score

Copy [example 01](../examples/abx-listening-tests/01-before-after-room-eq.json) and fill in your levels, key and answers. The
[field list](../examples/abx-listening-tests/README.md#your-own-session-file) explains each one. Then:

```sh
python3 examples/abx-listening-tests/score_abx_session.py my-session.json
```

It exits with 0 for a valid session, 1 for a level mismatch, and 2 for a malformed or unsafe file. The safety fields are required: cut-only EQ,
limiter from -12.0 to -0.1 dBFS, sweeps at or below -12.0 dBFS, play cap of at most 240 minutes. They follow the project's
[safety invariants](guides/safety-invariants.md), but the script sees only what you wrote down. Check the configuration itself with the [DSP linter](dsp-linter.md).

## How many trials

"Needed" is the smallest number of right answers with a p-value below the limit. "Power" is the chance that a listener who is really right 85 % or 70 % of
the time gets there.

| Trials | Needed, p < 0.05 | Exact p | Power at 85 % | Power at 70 % | Needed, p < 0.01 | Exact p | Power at 85 % | Power at 70 % |
|---|---|---|---|---|---|---|---|---|
| 8 | 7 | 0.0352 | 0.657 | 0.255 | 8 | 0.0039 | 0.272 | 0.058 |
| 12 | 10 | 0.0193 | 0.736 | 0.253 | 11 | 0.0032 | 0.443 | 0.085 |
| **16** | **12** | 0.0384 | **0.921** | 0.450 | 14 | 0.0021 | 0.561 | 0.099 |
| 20 | 15 | 0.0207 | 0.933 | 0.416 | 16 | 0.0059 | 0.830 | 0.238 |

- **16 trials at p < 0.05 is the default**: good for a clear difference, and four mistakes are allowed.
- **For p < 0.01 take 20.** Use it when the decision costs money, or when you test many tweaks.
- **A subtle difference needs more** than any row here. [Plan a longer test](guides/abx-listening-tests-and-loudness-matching.md#choose-the-number-of-trials).
- Choose the row before you listen. The power is not smooth, because the needed number is a whole one.

## Read the verdict

| Verdict | Say | Do not say |
|---|---|---|
| `STATISTICALLY_SIGNIFICANT` | "I can tell them apart" | "It is better", or "the chance that I guessed is 2 %" |
| `INCONCLUSIVE` | "This test did not show a difference" | "They sound the same" |
| `LEVEL_MISMATCH_INVALID` | "Match the levels and repeat" | Anything about the score |

The p-value is the chance of a score at least this good **if** the listener only guesses. The 95 % interval (Wilson) is the range of true hit rates that fit the
answers. All of it holds for this listener, this music and this seat.

### Audible is not better

After a significant ABX result, hold a **blind preference test** with the same matched levels:

1. In each trial play both conditions as "first" and "second", in a random order that only the helper knows.
2. The listener says which one they prefer. Fix the number of trials first, at least 15.
3. The helper turns the answers into votes for A and B. Suppose 3 for A and 12 for B:

```sh
echo '{"test_type": "ab_preference", "trials": 15, "prefer_a": 3, "prefer_b": 12}' | garage-audio listening-test evaluate -
```

This test is two-tailed, because either one can win; here p is 0.035 and B is preferred. See the [listening test advisor](listening-test-advisor.md).
If there is no clear preference, keep the simpler setting.

## Three tweaks worth testing

| Tweak | A and B | Watch out for |
|---|---|---|
| Room EQ | No correction, and your [cut-only correction](guided-room-tuning.md) | Cuts lower the level, so usually A needs the trim |
| Subwoofer alignment | Old delay, and the one from the [phase guide](guides/phase-and-crossover-alignment-guide.md) | Use music with bass around the crossover. Do not change the subwoofer level as well. Garage Audio allows 0 to 20 ms |
| Loudness contour | Flat, and a contour from the [loudness contour advisor](loudness-contour-advisor.md) | Test at the low volume that it is made for. It changes the balance, so matching matters most here |

## Share what you found

A test that found **nothing** is as useful as a success: it saves the next person an evening.

- **[Open an issue](https://github.com/blankenshipz/garage-audio/issues)** with your session file, the garage size, and what you changed. Questions and problems with the kit are welcome too.
- **[Send a pull request](https://github.com/blankenshipz/garage-audio/pulls)** with a new example session, a clearer explanation or a fix. The [contributing guide](../CONTRIBUTING.md) says how.

Before you share, look through the file for names and addresses. The scorer refuses some obvious ones, such as IP addresses and home paths, but not all.

**Your next tweak is a good first test:** save the old sound before you change it, match the levels, and find out.
