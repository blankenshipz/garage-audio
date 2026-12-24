# Listening test advisor

`garage_audio/listening_test_advisor.py` helps you find out whether you really hear a difference between two
configurations, such as two EQ settings. It works out the cuts that make them equally loud, plans a blind test, and says
what the answers show. It uses the standard library only.

**The safety rule: match levels by cuts only, never by a boost.** The quietest configuration stays as it is, and the
others are turned down to it. A result with a positive trim fails the [audit](#auditing).

There are four ways to use it:

- **Command:** `garage-audio listening-test level-match`, `plan`, `evaluate` and `audit`; see
  [command line](#command-line).
- **Agent harness:** `listening_test.level_match`, `listening_test.plan`, `listening_test.evaluate` and
  `listening_test.audit`. MCP clients call them through `garage_operation`, with the name as `operation` and the arguments
  as `args`. They need an operator session ([API contract](../API_CONTRACT.md#listening-test-operations)).
- **Ops MCP tools:** `abx_level_match`, `abx_test_plan`, `abx_test_score` and `abx_test_audit`, all read-only
  ([MCP guide](guides/mcp.md#blind-listening-tests-garage-climate-and-shop-noise), [tool list](ops-mcp.md#tools)).
- **Python:** see the [quick start](#quick-start).

It is read-only: it plays nothing, reads no device, writes nothing and applies nothing. You set the trims and play the
clips yourself. Every result is marked `"applied": false` and `"live_sound_changed": false`.

**A significant result is not a permission to use a configuration.** It says that a difference is audible or preferred,
not that it is safe for the speakers. Check a CamillaDSP configuration with the [DSP linter](dsp-linter.md) first. For
the levels from the DAC to the amplifier, see [gain staging](gain-staging.md); for panels and bass traps, the
[treatment planner](treatment-planner.md).

## Quick start

1. Measure every configuration with the same signal at the listening position.
2. Get the trims with `compute_level_match`, apply them as cuts, and measure again.
3. Plan the test with `plan_listening_test`, **before** you listen.
4. Give the listener the worksheet. A second person keeps the answer key and switches.
5. Do all the planned trials, then count the answers and call `evaluate_listening_results`.

```python
from garage_audio import listening_test_advisor as advisor

levels = [{'id': 'flat', 'label': 'No EQ', 'measured_spl_db': 80},
          {'id': 'eq', 'label': 'Room EQ', 'measured_spl_db': 83}]
match = advisor.compute_level_match(levels)
plan = advisor.plan_listening_test(test_type='abx', trials=16, seed=2024, configs=levels)
result = advisor.evaluate_listening_results(test_type='abx', trials=16, correct=13)
report = advisor.audit_listening_test(plan)
```

Choose your own seed, and do not tell it to the listener.

## Command line

```sh
garage-audio listening-test level-match levels.json
garage-audio listening-test plan --input test.json --json
garage-audio listening-test evaluate answers.json
garage-audio listening-test audit - < plan.json
```

Each command reads one JSON object from a file, named directly or with `--input`, or from standard input with `-`. It
prints a summary, or with `--json` the whole result.

| Action | Needs | Optional |
|---|---|---|
| `level-match` | `configs`: 2 to 6 objects with `id`, `label` and `measured_spl_db` or `measured_lufs` | `tolerance_db`, `max_cut_db` |
| `plan` | Nothing: `{}` is enough | `test_type`, `trials`, `alpha`, `target_power`, `expected_accuracy`, `seed`, `listening_spl_dba`, `clip_seconds`, `rest_seconds`, `configs` |
| `evaluate` | `trials`, and `correct`, or for `ab_preference` `prefer_a` and `prefer_b` | `test_type`, `alpha` |
| `audit` | The whole JSON result of one of the others, or an object with only `plan` that holds it | |

**Only the JSON output of `plan` has the answer key.** The person who runs the test needs `--json`; keep that output from
the listener.

| Exit status | Meaning |
|---|---|
| 0 | The status is `pass` or `warn` |
| 1 | The status is `fail`, or the file cannot be read or is not JSON |
| 2 | A usage error or a refused value |

An `inconclusive` test is a warning, so it exits with 0 too: read the `verdict`.

## Test types

| Type | Question | Chance | p-value | Clips per trial | Recommended trials |
|---|---|---|---|---|---|
| `abx` | Is X the same as A or as B? | 1/2 | one-tailed | 3 | 13 |
| `ab_preference` | Which of the two do you prefer? | 1/2 | two-tailed | 2 | 15 |
| `abc_hr` | Which of A, B and C matches the hidden reference? | 1/3 | one-tailed | 4 | 5 |

- "Chance" is how often a guess is right. The recommended trials are for the default values; see [planning](#planning).
- **Start with `abx`.** If nobody hears a difference, there is no point in asking which one is better. `abx` does not say
  which is better; that is what `ab_preference` is for.
- `ab_preference` is two-tailed because either one can win: the p-value is twice the smaller tail, at most 1.
- `abc_hr` is only the part where the reference is identified, not the grading scale of ITU-R BS.1116.
- One test compares two configurations. With more, plan a test for each pair.

## Level matching

The louder of two sounds is easily taken for the better one, even if the difference is too small to notice as loudness.

`compute_level_match(configs, *, tolerance_db=0.2, max_cut_db=24.0)` takes 2 to 6 configurations. Each has an `id`, a
`label` and **either** `measured_spl_db` **or** `measured_lufs`, the same one for all.

```text
trim_db = lowest level - measured level        (never above 0, in steps of 0.001 dB)
```

| Status | Reason |
|---|---|
| `warn` | The levels are more than 12 dB apart: such a cut costs dynamic range and brings the noise closer |
| `fail` | They are more than `max_cut_db` apart, or a level is off by more than `tolerance_db` after its trim |

`tolerance_db` only judges the arithmetic. Whether the real levels match, you find out by measuring again after applying
the trims.

<!-- example: match -->
```python
from garage_audio import listening_test_advisor as advisor

match = advisor.compute_level_match([
    {'id': 'flat', 'label': 'No EQ', 'measured_spl_db': 80},
    {'id': 'eq', 'label': 'Room EQ', 'measured_spl_db': 83},
    {'id': 'old', 'label': 'Old EQ', 'measured_spl_db': 78},
])
```

The result, shortened:

```json
{
  "kind": "level_match",
  "applied": false,
  "live_sound_changed": false,
  "ok": true,
  "status": "pass",
  "metric": "spl_db",
  "target_level_db": 78.0,
  "spread_db": 5.0,
  "configs": [
    {"id": "flat", "measured_level_db": 80.0, "trim_db": -2.0, "post_match_level_db": 78.0, "residual_db": 0.0},
    {"id": "eq", "measured_level_db": 83.0, "trim_db": -5.0, "post_match_level_db": 78.0, "residual_db": 0.0},
    {"id": "old", "measured_level_db": 78.0, "trim_db": 0.0, "post_match_level_db": 78.0, "residual_db": 0.0}
  ],
  "warnings": [],
  "violations": []
}
```

## Planning

`plan_listening_test` takes these arguments, all by name:

| Argument | Default | Meaning |
|---|---|---|
| `test_type` | `'abx'` | See [test types](#test-types) |
| `trials` | 16 | Number of trials |
| `alpha` | 0.05 | Highest p-value that counts as significant |
| `target_power` | 0.8 | Wanted probability to find a difference that is there |
| `expected_accuracy` | 0.85 | How often a listener who hears the difference is right. Must be above chance |
| `seed` | `None` | Decides the answer key. Without one it is 0, and the key is always the same |
| `listening_spl_dba` | 78 | Level at the ears, in dBA |
| `clip_seconds`, `rest_seconds` | 30, 10 | Length of one clip, and of the rest in each trial |
| `configs` | `None` | The measured levels, as for `compute_level_match`. Without them the plan gets a warning |

<!-- example: plan -->
```python
plan = advisor.plan_listening_test(test_type='abx', trials=16, seed=2024, configs=[
    {'id': 'flat', 'label': 'No EQ', 'measured_spl_db': 80},
    {'id': 'eq', 'label': 'Room EQ', 'measured_spl_db': 83},
])
```

The result, shortened:

```json
{
  "kind": "plan",
  "applied": false,
  "live_sound_changed": false,
  "status": "pass",
  "test_type": "abx",
  "statistics": {
    "chance_probability": 0.5,
    "tails": 1,
    "trials": 16,
    "alpha": 0.05,
    "k_critical": 12,
    "p_at_k_critical": 0.0384063720703125,
    "expected_accuracy": 0.85,
    "power": 0.920949,
    "target_power": 0.8,
    "recommended_trials": 13
  },
  "seed": 2024,
  "session": {
    "presentations_per_trial": 3,
    "total_seconds": 1600.0,
    "total_minutes": 26.666667,
    "listening_spl_dba": 78.0,
    "niosh_permitted_hours": 40.317474,
    "niosh_dose": 0.011024
  },
  "level_match": {"status": "pass", "target_level_db": 80.0, "spread_db": 3.0},
  "recommendations": [
    "Give the listener only the worksheet; schedule, seed and inputs reveal the answers.",
    "Keep to the planned number of trials: stopping at a good moment makes chance look like a result.",
    "Apply every trim as a cut, then measure the levels again before the test."
  ]
}
```

### Number of trials

`k_critical` is the fewest right answers that are significant. For `ab_preference` it counts the answers for the more
frequent choice. At an `alpha` of 0.05:

| Trials | `abx` | `ab_preference` | `abc_hr` |
|---|---|---|---|
| 4 | none | none | 4 |
| 5 | 5 | none | 4 |
| 6 | 6 | 6 | 5 |
| 8 | 7 | 8 | 6 |
| 12 | 10 | 10 | 8 |
| 16 | 12 | 13 | 9 |
| 20 | 15 | 15 | 11 |
| 30 | 20 | 21 | 15 |

- "none" means that not even a perfect score is enough. The plan then gets a warning.
- `power` is the probability to reach `k_critical` with the expected accuracy. Below `target_power` there is a warning.
- `recommended_trials` is the smallest number with the target power, or `null` if up to 1000 trials are not enough.
- **The power goes up in a saw-tooth**, so a few more trials can have less of it. `ab_preference` reaches 0.8 with 15
  trials, but not with 16, which need one more equal answer.
- A small difference needs many more trials: an `abx` test with an expected accuracy of 0.7 needs 37.

### Schedule and worksheet

`schedule` is the answer key. What `hidden_assignment` means depends on the test: what X is for `abx`, which one plays
first for `ab_preference`, and which of A, B and C matches the hidden reference for `abc_hr`. Each comes equally often,
with a difference of at most one. The same seed gives the same key.

<!-- example: key -->
```python
key = plan['schedule'][:3]
```

```json
[
  {"trial": 1, "hidden_assignment": "A"},
  {"trial": 2, "hidden_assignment": "A"},
  {"trial": 3, "hidden_assignment": "B"}
]
```

`worksheet` has one row per trial for the listener, without the key:

<!-- example: rows -->
```python
rows = plan['worksheet'][:1]
```

```json
[
  {"trial": 1, "prompt": "Is X the same as A or B?", "choices": ["A", "B"], "response": ""}
]
```

Write the answers into a copy: the audit does not accept a plan with a worksheet that is filled in.

For `ab_preference` the listener answers `first` or `second`. Use the key to turn that into a count for A and for B: if B
played first, `first` is a vote for B.

### Keeping it blind

- **Give the listener only the worksheet.** `schedule`, `seed` and `inputs` all reveal the answers.
- The one who switches knows the answers, and should not be seen or talk during the trials.
- Hide everything else that tells the two apart: a display, a click, or a pause that is longer for one of them.
- Use the same part of the same track in a trial, and do not say whether an answer was right before the end.
- Decide on the number of trials beforehand and keep to it. Stopping when it looks good, or repeating the test until it
  is significant, makes chance look like a result.

### Hearing safety

The dose follows the NIOSH criterion: 85 dBA for 8 hours, and half the time for every 3 dB more.

```text
total_seconds = trials * (clips per trial * clip_seconds + rest_seconds)
niosh_permitted_hours = 8 / 2 ^ ((listening_spl_dba - 85) / 3)
niosh_dose = hours of the session / niosh_permitted_hours
```

| | Warning | Failure |
|---|---|---|
| Listening level | Above 85 dBA | Above 100 dBA |
| Length of the session | Above 45 minutes, because ears get tired | Above 240 minutes |
| `niosh_dose` | | Above 1 |
| Matched level, from `measured_spl_db` | More than 3 dB above `listening_spl_dba` | The same, and above 100 dB |

The dose is worked out from the planned `listening_spl_dba`. The matched level is that of the quietest configuration. If it
is well above the plan, the dose is too low for what is really played: turn the volume down, or plan with the real level.
`measured_lufs` is not a level at the ears and cannot be checked this way.

The rests count as if they were loud. The dose is for this session alone: work, tools and other music on the same day
come on top. 70 to 80 dBA is enough to hear differences. This replaces neither a sound level meter nor medical advice;
stop if your ears ring.

## Evaluating

`evaluate_listening_results` needs `trials` and:

- for `abx` and `abc_hr`, `correct`, the number of right answers;
- for `ab_preference`, `prefer_a` and `prefer_b`. What is missing from `trials` is a tie. Ties are reported, but do not
  count for the statistics.

`alpha` is 0.05 unless you give the one from the plan.

| Verdict | Meaning |
|---|---|
| `statistically_significant` | The p-value is at most `alpha` |
| `inconclusive` | It is above `alpha`. **This does not prove that there is no difference** |
| `underpowered` | With so few trials, not even a perfect score could be significant |

The status is `pass` only for a significant result with at least 8 counted trials, and `warn` otherwise. When nothing is
shown, keep the simpler and safer configuration.

<!-- example: result -->
```python
result = advisor.evaluate_listening_results(test_type='abx', trials=16, correct=13)
```

The result, shortened:

```json
{
  "kind": "evaluation",
  "applied": false,
  "live_sound_changed": false,
  "status": "pass",
  "counted_trials": 16,
  "p_value": 0.0106353759765625,
  "proportion": 0.8125,
  "wilson_ci_95": {"low": 0.569911, "high": 0.934084},
  "verdict": "statistically_significant",
  "recommendation": "The difference is audible if the levels were matched. This does not say which one is better: test that with ab_preference before changing anything."
}
```

- `p_value` is the probability of a score at least this good by guessing alone. It is exact and not rounded. It is not
  the probability that the difference is imaginary.
- `wilson_ci_95` is the range of accuracies that fit the answers. For `ab_preference`, `proportion` and the range are the
  share of A.

11 of 16 looks good, but guessing does as well about once in ten tests:

<!-- example: unsure -->
```python
unsure = advisor.evaluate_listening_results(test_type='abx', trials=16, correct=11)
```

```json
{
  "status": "warn",
  "p_value": 0.1050567626953125,
  "verdict": "inconclusive",
  "warnings": ["The answers do not differ enough from chance to show anything."]
}
```

Four trials show nothing, even if all are right:

<!-- example: short -->
```python
short = advisor.evaluate_listening_results(test_type='abx', trials=4, correct=4)
```

```json
{
  "status": "warn",
  "p_value": 0.0625,
  "verdict": "underpowered",
  "recommended_trials": 13,
  "recommendation": "No conclusion is possible. Plan a new test with at least 13 trials."
}
```

A preference with three ties:

<!-- example: preference -->
```python
preference = advisor.evaluate_listening_results(test_type='ab_preference', trials=20, prefer_a=14, prefer_b=3)
```

```json
{
  "status": "pass",
  "counted_trials": 17,
  "ties": 3,
  "p_value": 0.012725830078125,
  "proportion": 0.823529,
  "verdict": "statistically_significant",
  "recommendation": "A is preferred. Use it only if the levels were matched and it passes the other safety checks."
}
```

## Auditing

`audit_listening_test` takes a whole result of one of the other three functions, also after it was saved as JSON. It works
everything out again from `inputs` and compares. A field that is missing, unknown or different fails, and so does a result
that failed by itself. It never raises: what cannot be read is a violation.

| Check | Fails if |
|---|---|
| `structure` | The result cannot be read, or does not agree with its inputs |
| `read_only` | `applied` or `live_sound_changed` is anything but `false`, also in the level match of a plan |
| `level_matching` | A trim is positive or wrong, or the level match is missing although levels were given |
| `statistics` | A p-value, limit, power or verdict is wrong |
| `schedule` | The key does not fit the seed, or the worksheet was changed |
| `hearing_safety` | The level, the length or the dose is wrong or too high |

Each check is `pass`, `warn`, `fail` or `skipped`. A level match or an evaluation has only some of these parts; the other
checks are `skipped`, which never means passed. The warnings of the result are repeated.

Somebody claims that 11 of 16 is significant:

<!-- example: report -->
```python
claimed = {**unsure, 'verdict': 'statistically_significant'}
report = advisor.audit_listening_test(claimed)
```

```json
{
  "kind": "audit",
  "applied": false,
  "live_sound_changed": false,
  "ok": false,
  "status": "fail",
  "violations": [
    "The result is claimed to be significant, but the p-value is 0.1051 at alpha 0.05.",
    "verdict: does not match what the inputs give."
  ]
}
```

The audit relies on `inputs`. It cannot tell whether those are what was really measured or answered.

## Input limits

| Value | Allowed |
|---|---|
| `configs` | 2 to 6, each with its own `id` |
| `id`, `label` | Printable text of 1 to 64 characters |
| `measured_spl_db`, `measured_lufs` | -120 to 140 |
| `tolerance_db` | 0 to 3 |
| `max_cut_db` | 1 to 60 |
| `trials` | 1 to 500 for a plan, 1 to 100 000 for an evaluation |
| `alpha` | Above 0 and below 0.5 |
| `target_power` | Above 0 and below 1 |
| `expected_accuracy` | Above chance, at most 1 |
| `seed` | Whole number from 0 to 2^63 - 1 |
| `listening_spl_dba` | 30 to 130 |
| `clip_seconds` | 1 to 600 |
| `rest_seconds` | 0 to 600 |

Anything else is refused with a `ListeningTestAdvisorError`, a `ValueError` with a `code`; `error_payload` turns it into
a dict. So are unknown fields in a configuration, text instead of a number, `True`, NaN and infinite values:

<!-- example: refusal -->
```python
try:
    advisor.plan_listening_test(trials=0)
except advisor.ListeningTestAdvisorError as error:
    refusal = advisor.error_payload(error)
```

```json
{"code": "invalid_argument", "message": "trials: must be a whole number from 1 to 500"}
```

## Limitations

- **It takes the levels as given.** A wrong measurement gives wrong trims. One number per configuration also does not
  match the loudness at every frequency: after an EQ change, some difference in loudness can remain.
- **The statistics assume independent trials** and a number of trials that was fixed beforehand. Tired ears, answers that
  influence each other, and a listener who sees the switch are not covered.
- A result is for this listener, this music and this room. With several listeners or tracks, one test in twenty is
  significant by chance at an `alpha` of 0.05.
- For `abx` and `abc_hr`, far fewer right answers than chance are `inconclusive`. Check then whether the key was mixed up.
- The sound exposure is an estimate from one level. Peaks and the rest of the day are not in it.
- **Nothing is played, switched or applied.** The module does not know whether you applied the trims.
