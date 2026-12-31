# Blind ABX verification kit

Did your room EQ, subwoofer delay or loudness contour really change the sound, or did it only get louder? Hold a short blind test, write
the answers into a JSON file, and let one script say what they show. Python 3, standard library only.

**The bundled sessions are synthetic examples.** Nobody measured or heard them. The script plays nothing and changes no setting.

## Run it

From the root of the checkout:

```sh
python3 examples/abx-listening-tests/score_abx_session.py                   # the three examples
python3 examples/abx-listening-tests/score_abx_session.py my-session.json   # your own, one or more files
```

| File | Shows | Verdict |
|---|---|---|
| [`01-before-after-room-eq.json`](01-before-after-room-eq.json) | Untreated 2-car garage against cut-only PEQ, 0.08 dB apart, 14 of 16 right | `STATISTICALLY_SIGNIFICANT` |
| [`02-sub-delay-alignment-abx.json`](02-sub-delay-alignment-abx.json) | Subwoofer without and with 7.5 ms delay, 0.10 dB apart, 13 of 16 right | `STATISTICALLY_SIGNIFICANT` |
| [`03-level-mismatch-bias-warning.json`](03-level-mismatch-bias-warning.json) | B is 1.2 dB louder. 15 of 16 right, and it proves nothing | `LEVEL_MISMATCH_INVALID` |

| Verdict | Meaning |
|---|---|
| `STATISTICALLY_SIGNIFICANT` | Levels within 0.20 dB, and p is below `alpha`. The listener can **tell A from B**. It does not say which is better |
| `INCONCLUSIVE` | The answers fit guessing too. This does not prove that A and B sound the same |
| `LEVEL_MISMATCH_INVALID` | More than 0.20 dB apart. This overrules any score |

| Exit status | When |
|---|---|
| 0 | All your sessions are valid, significant or not. Without arguments: every example gives its expected verdict, so example 03 is fine there |
| 1 | A session of yours has a level mismatch (also example 03, if you name it yourself) |
| 2 | A file is unreadable, malformed or outside the safety bounds. The reasons are on standard error |

## A 10-minute test in the garage

You need a helper who switches. Setting up and matching the levels come before the 10 minutes.

1. Save A and B, and match them at the seat to 0.20 dB or better, **by turning the louder one down**.
2. Fix 16 trials and `alpha` 0.05. The helper makes a random key and keeps it hidden.
3. Let the listener hear A and B, named, until both are familiar.
4. For each trial play X for about 15 seconds. The listener writes A or B. With about 20 seconds for switching, 16 trials take a little over 9 minutes.
5. Do all 16 trials, then score.

How to match, switch and stay blind: [the full guide](../../docs/BLIND_ABX_CALIBRATION_VERIFICATION.md).

## Your own session file

Copy example 01, set `data_kind` to `listening`, remove `expected_verdict` and replace the other values. All other fields are required.

| Field | Value |
|---|---|
| `schema`, `schema_version` | `garage-audio/abx-session`, 1 |
| `data_kind` | `synthetic` or `listening` |
| `id`, `title`, `condition_a`, `condition_b`, `notes` | One line of text each, without addresses, local paths, e-mail or private host names |
| `level_a_lufs`, `level_b_lufs` | Loudness of A and B captured at the seat, **after** the trim, -70 to 0 |
| `alpha` | 0.05 or 0.01, chosen before the test |
| `planned_trials` | 1 to 200, fixed before the test |
| `x_key` | What X was, one letter per trial, such as `ABBA...` |
| `answers` | What the listener said, one letter per trial |
| `safety.eq_max_gain_db` | The highest EQ gain in A or B: at most 0.0 dB (cut-only) |
| `safety.limiter_dbfs` | -12.0 to -0.1 |
| `safety.sweep_peak_dbfs` | Peak of any measurement sweep: at most -12.0 |
| `safety.play_cap_minutes` | 1 to 240 |

The safety values are what you state. The script checks the numbers, not your system: check the real configuration with the
[DSP linter](../../docs/dsp-linter.md).

## Related

- [`plan_abx_session.py`](../abx-listening/plan_abx_session.py) plans a test and works out trims, power and hearing dose. This kit scores finished ones.
- Something unclear, or a result to share? [Open an issue](https://github.com/blankenshipz/garage-audio/issues). An example or a fix? [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls).
