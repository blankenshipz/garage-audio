# Contribute an advisor

How to build a new Garage Audio advisor, test it against its JavaScript port, and offer it to agents and to the dashboard.
You need Python 3.13 or newer. You need no audio hardware, no account and no installed packages.

| You want to | Go to |
|---|---|
| Understand what an advisor is | [What an advisor is](#what-an-advisor-is) |
| Start from working code | [A small advisor, complete](#a-small-advisor-complete) |
| Know which limits must hold | [Safety and input rules](#safety-and-input-rules) |
| Add a command | [The command line](#the-command-line) |
| Add a dashboard panel | [The dashboard panel](#the-dashboard-panel) |
| Offer it to agents | [The ops MCP tool](#the-ops-mcp-tool) |
| Open a pull request | [Before you open a pull request](#before-you-open-a-pull-request) |
| Find something to work on | [Take part](#take-part) |

**Status:** advisors are tested with synthetic numbers only. On real hardware, only Spotify Connect stereo playback has been
reported to work, on the author's installation. 2.1, 2.2, bi-amp, the limiter and measuring are tested in software only
([status](../../README.md#status)).

This guide explains the pattern. [CONTRIBUTING.md](../../CONTRIBUTING.md#adding-a-feature) has the checklist of files for each part,
and the rules for every pull request. Start with the advisor alone; the command, the tool and the panel can follow separately.

## What an advisor is

An advisor calculates from the numbers that the caller gives it, and returns a report. A person or an agent decides what to do with
it. The rules:

- **Standard library only.** It imports `math`, `re` and the like, and at most constants or helpers of another advisor.
- **No side effects.** The functions that calculate open no device or file, use no network and write nothing. The only exception is
  `run_action`, the helper of the command line: in modules such as `garage_audio/measurement_qa.py` it reads the input file that
  the user names.
- **Deterministic.** No clock and no unseeded random numbers. `listening_test_advisor.py` shuffles with `random.Random(seed)`, and
  the seed is part of the report.
- **Marked as not applied.** A report says `"applied": False`. Newer advisors also say `"live_sound_changed": False`. Use both in new
  code. A few older modules do not have them: a plan of `crossover_advisor.py` has no `applied` field.

The device worker, which plays the sound, does not use the advisors. It has its own checks
([the limits](architecture-and-safety.md#the-limits)). An advisor is a second opinion, not the protection.

### The usual layout

| Part | What it does | Example in `garage_audio/measurement_qa.py` |
|---|---|---|
| Docstring | What it calculates, the models, and what it cannot know | The top of the file |
| Constants | Every limit has a name, so that schemas and tests can import it | `MAX_PLAYBACK_LEVEL_DBFS`, `SNR_DB` |
| Error class | A `ValueError` with a stable `code` | `MeasurementQAError`, `error_payload` |
| Validation | One function for every number | `_number`, `_optional` |
| Calculation | Takes values, returns a dict that is ready for JSON | `audit_sweep_quality` |
| Audit | Checks a result that comes from somewhere else | `_is_calibration_report` |
| Formatter | The text for people | `format_report` |
| Command line | Reads the options and calls the functions above | `run_action` |

Good modules to read:

| Module | Look at |
|---|---|
| [`limiter_advisor.py`](../../garage_audio/limiter_advisor.py) | An audit that works the limits of a driver out again from its ratings |
| [`dsp_linter.py`](../../garage_audio/dsp_linter.py) | Judging a file that somebody else wrote. What it cannot evaluate fails |
| [`measurement_qa.py`](../../garage_audio/measurement_qa.py) | Unknown fields, skipped checks, and reports that contradict themselves |
| [`phase_advisor.py`](../../garage_audio/phase_advisor.py) | A small interface: every function takes one dict and returns a report, also for bad input |
| [`imaging_advisor.py`](../../garage_audio/imaging_advisor.py) | An audit that calculates the whole report again |

PR #114 hardened the first three after a safety review. `git show 4ce2dcd` shows typical gaps and how they were closed, in Python, in
JavaScript and in the tests of both.

## A small advisor, complete

This example turns the louder of two speakers down until both are equally loud. It is not part of the project. To try it, save it
as `garage_audio/level_match_advisor.py`:

```python
"""Match two speakers by turning the louder one down (stdlib only).

Read-only: nothing here plays sound, opens a device or applies a setting. The levels are those the caller measured.
"""
SCHEMA_VERSION = 1
INPUTS = ('left_db', 'right_db')
LEVEL_DB = (0.0, 140.0)
TRIM_DB = (-24.0, 0.0)                      # cut only, as audio_config.ALIGNMENT_LIMITS['trim_db']
TOLERANCE_DB = 0.001
FLAGS = ('applied', 'live_sound_changed')


class LevelMatchError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'code': error.code, 'message': error.message}


# ---- validation
def _number(value, field, limits):
    """A finite float. type() and not isinstance(): True is an int in Python. NaN fails every comparison."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:
        raise LevelMatchError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0               # no -0.0


def _inputs(values):
    if not isinstance(values, dict):
        raise LevelMatchError('inputs: must be an object')
    if set(values) != set(INPUTS):
        raise LevelMatchError(f"inputs: needs exactly {' and '.join(INPUTS)}")
    return {name: _number(values[name], name, LEVEL_DB) for name in INPUTS}


# ---- calculation
def plan_level_match(values):
    """A cut for the louder speaker. Nothing is applied."""
    inputs = _inputs(values)
    quiet = min(inputs.values())
    trims = {name: round(quiet - level, 2) + 0.0 for name, level in inputs.items()}
    if min(trims.values()) < TRIM_DB[0]:
        raise LevelMatchError(f'the speakers differ by more than {-TRIM_DB[0]:g} dB: check the wiring', 'out_of_range')
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
            'inputs': inputs, 'trims_db': trims}


# ---- audit
def _audit(plan, violations):
    if not isinstance(plan, dict):
        violations.append('the plan must be an object')
        return
    violations += [f'{flag}: must be false' for flag in FLAGS if plan.get(flag) is not False]
    truth = plan_level_match(plan.get('inputs'))  # never trust the stated result
    if set(plan) != set(truth):
        violations.append('the plan has missing or unknown fields')
    if type(plan.get('schema_version')) is not int or plan['schema_version'] != SCHEMA_VERSION:
        violations.append(f'schema_version: must be {SCHEMA_VERSION}')
    trims = plan.get('trims_db')
    if not isinstance(trims, dict) or set(trims) != set(INPUTS):
        violations.append('trims_db: must have one trim for each speaker')
        return
    for name in INPUTS:
        if abs(_number(trims[name], f'trims_db.{name}', TRIM_DB) - truth['trims_db'][name]) > TOLERANCE_DB:
            violations.append(f'trims_db.{name}: does not match the recalculated value')


def audit_level_match(plan):
    """Check any object. Never raises: what cannot be checked is a violation."""
    violations = []
    try:
        _audit(plan, violations)
    except LevelMatchError as error:
        violations.append(error.message)
    except Exception as error:              # fail closed: strange input is unsafe, not a crash
        violations.append(f'the plan could not be read ({type(error).__name__})')
    ok = not violations
    return {'schema_version': SCHEMA_VERSION, 'ok': ok, 'safe': ok, 'applied': False, 'live_sound_changed': False,
            'violations': violations}


# ---- command line
def format_report(plan):
    lines = [f"  {name[:-3]}: {trim:g} dB" for name, trim in plan['trims_db'].items()]
    return '\n'.join(['Level match. Nothing was applied.', *lines])
```

Try it from the root of the checkout:

```sh
python3 -B - <<'PY'
from garage_audio.level_match_advisor import audit_level_match, format_report, plan_level_match

plan = plan_level_match({'left_db': 78.5, 'right_db': 77})
print(format_report(plan))
print(audit_level_match(plan)['safe'])
plan['trims_db']['right_db'] = 1.5
print(audit_level_match(plan)['violations'])
PY
```

```text
Level match. Nothing was applied.
  left: -1.5 dB
  right: 0 dB
True
['trims_db.right_db: must be a number from -24 to 0']
```

### Its test

Save this as `tests/level_match_advisor.py`. It checks the result, the refusals and tampered plans:

```python
"""The level match advisor: cuts, refusals and the fail-closed audit. Standard library only."""
import copy
import json
import unittest

from garage_audio import audio_config, level_match_advisor as lm

GOOD = {'left_db': 78.5, 'right_db': 77}
ODD = (True, False, None, '78', [], {}, float('nan'), float('inf'), -float('inf'), 10 ** 400)


class LevelMatchTests(unittest.TestCase):
    def test_the_louder_speaker_is_cut(self):
        plan = lm.plan_level_match(GOOD)
        self.assertEqual(plan['trims_db'], {'left_db': -1.5, 'right_db': 0.0})
        self.assertIs(plan['applied'], False)
        self.assertEqual(plan, lm.plan_level_match(GOOD))
        json.dumps(plan, allow_nan=False)

    def test_the_limit_is_the_one_of_the_worker(self):
        self.assertEqual(lm.TRIM_DB, audio_config.ALIGNMENT_LIMITS['trim_db'])

    def test_refusals(self):
        for values in (None, [], {}, {**GOOD, 'extra': 1}, *({**GOOD, 'left_db': odd} for odd in ODD)):
            with self.subTest(values=str(values)[:60]), self.assertRaises(lm.LevelMatchError):
                lm.plan_level_match(values)

    def test_honest_plans_pass_also_after_json(self):
        plan = lm.plan_level_match(GOOD)
        self.assertTrue(lm.audit_level_match(json.loads(json.dumps(plan)))['safe'])

    def test_tampered_plans_fail(self):
        plan = lm.plan_level_match(GOOD)
        changes = [{'applied': 0}, {'applied': None}, {'live_sound_changed': True}, {'schema_version': True},
                   {'extra': 1}, {'inputs': {}}, {'trims_db': {'left_db': -1.5}}]
        changes += [{'trims_db': {'left_db': odd, 'right_db': 0.0}} for odd in (*ODD, 0.5, -3)]
        for change in changes:
            with self.subTest(change=str(change)[:60]):
                self.assertFalse(lm.audit_level_match({**copy.deepcopy(plan), **change})['safe'])
        for name in plan:
            self.assertFalse(lm.audit_level_match({key: plan[key] for key in plan if key != name})['safe'], name)
        for odd in ODD:
            self.assertFalse(lm.audit_level_match(odd)['safe'])


if __name__ == '__main__':
    unittest.main()
```

```sh
PYTHONPATH=. python3 -B tests/level_match_advisor.py
```

Then add the file name to `TESTS` in `scripts/run-synthetic-tests`. `tests/test_inventory.py` fails if a test file is in no list.
Write the user page `docs/<name>.md` too, and test its examples: `tests/phase_advisor.py` runs those in `docs/phase-advisor.md`.

## Safety and input rules

The numbers come from people, files and language models. Expect every value to be wrong.

| Rule | Why | Where to look |
|---|---|---|
| **Refuse NaN and infinity** | `json.loads` accepts `NaN`, and `value > limit` is false for it, so a check that looks for "too high" lets it through. Ask whether the value is inside the range | `_number` in `measurement_qa.py` |
| **Refuse true and false as numbers** | `True` is 1 in Python | `type(value) not in (int, float)` in `measurement_qa.py`; `_is_number` in `phase_advisor.py` |
| **Compare flags with `is not False`** | `0 == False` is true. A plan with `"applied": 0`, `null` or no flag must not pass | `_Audit.entry` in `limiter_advisor.py`, `_walk` in `phase_advisor.py` |
| **Do not ignore unknown fields silently** | `noise_flor_dbfs` could be the misspelled value that matters | See below |
| **Limit sizes and nesting** | A huge list or a deep object must not block or crash the audit | `MAX_DEPTH`, `MAX_NODES` in `limiter_advisor.py` and `phase_advisor.py` |
| **Do not repeat foreign text unchecked** | Names and notes can hold control characters or instructions for an agent | `_printable` in `measurement_qa.py` |

**Unknown fields** are handled in three ways today:

- `phase_advisor.py` refuses them. **Do this in new code.**
- `measurement_qa.py` warns about unknown fields of a sweep and its bands since PR #114, with the check `unknown_fields`. The sweep can
  still pass, because measurements often come from other programs with extra fields.
- `limiter_advisor.py` checks every gain, level and flag anywhere in a plan, but an unknown field at the top alone does not fail it.

### An audit does not trust the plan

An `audit_...` function accepts any object, also one edited by hand:

1. **Work it out again.** The limiter audit calculates the limits of the driver from `parameters` and compares the ceiling with
   them. The phase and imaging audits calculate the whole report again from `inputs`.
2. **Fail closed.** What is missing or cannot be evaluated is a violation. `audit_limiter_plan` ends with `except Exception`, which
   marks every check as failed.
3. **Never raise for a bad plan.** An unsafe plan is a normal result with `ok` or `safe` false and its `violations`.
4. **Say what was not checked.** A check without input is `skipped`, not passed. A measurement session without any signal-to-noise
   ratio is not `ready_for_peq`.

An audit can only judge the values that the plan states. If the ratings in it are wrong, the result is wrong too. Say so in the
report, as the limiter audit does.

### Hard limits for speakers

If your advisor touches one of these, use the same limit or a stricter one. Import the constant, or compare it with the original in a
test, as `tests/phase_advisor.py` does for the tweeter floor.

| Limit | On the live DSP | In the advisors |
|---|---|---|
| **EQ only cuts, 0 dB at most** | `EQ_LIMITS` and `SHELF_LIMITS` in `audio_config.py`: -12 to 0 dB | A gain above 0 dB fails the audits, for example in `limiter_advisor.py`, `phase_advisor.py` and `multisub_optimizer.py`. `dsp_linter.py` checks the level of a whole output instead. Its limit is 0 dB unless the caller changes `max_gain_db` |
| **Measurement signals at -12 dBFS or lower** | `HARD_CAP_DBFS` in `audio_measure.py`. The owner's policy can only lower it | `MAX_PLAYBACK_LEVEL_DBFS` in `measurement_qa.py`: a louder sweep is a failed report with `safety_violation`, not a refusal |
| **Speaker-identify tones at -20 dBFS or lower** | `IDENTIFY_MAX_DBFS` in `audio_measure.py` | No advisor. `guided_tuning.py` and `audit_report.py` import the constant |
| **Tweeter high-pass at 800 Hz or higher** | `TWEETER_HIGHPASS_MIN_HZ` in `audio_config.py`, and again on the finished configuration with `TWEETER_FLOOR_HZ` in `audio_device.py` | `crossover_advisor.py`, `phase_advisor.py`, `gain_staging.py`, `limiter_advisor.py`, `dsp_linter.py`. Many tweeters need more: the crossover audit also asks for twice the resonance, if it is given |
| **Delays are never negative** | `ALIGNMENT_LIMITS` in `audio_config.py`: 0 to 20 ms | `multisub_optimizer.py`: 0 to 25 ms for a sub. Also the crossover, phase, imaging and zone sync audits |
| **Ported sub needs a subsonic high-pass** | **Not checked:** the worker does not know the port | Lowest corner as a share of the port tuning: 0.75 in `limiter_advisor.py`; 0.665 in `crossover_advisor.py` and `multisub_optimizer.py`; 0.65 in `dsp_linter.py` and `enclosure_advisor.py` |

The linter can only check a tweeter or a ported sub if it knows which output that is. All limits with their scope:
[architecture and speaker safety](architecture-and-safety.md#the-limits).

A new advisor must not advise filling a null with a boost, playing louder than a ceiling, or removing a limiter or a high-pass.

## The command line

A command is optional; `phase_advisor.py` and `imaging_advisor.py` have none. The parts, with `mic-check` as the example:

| Where | What |
|---|---|
| `run_action` and `format_report` in the module | The report for one action, and its text |
| `RUNTIME_CODES` in the module | The error codes for trouble with a file |
| `add_mic_check` in `garage_audio/cli.py` | The options. The help says that it is read-only |
| `run_mic_check` in `garage_audio/cli.py` | Prints the text, or JSON with `--json`, and returns the exit status |
| `build_parser` in `garage_audio/cli.py` | Calls `add_mic_check` |

Exit status: 0 for a good result, 1 if a check fails or a file cannot be read, 2 for a usage error or a refused value. Try it:

```sh
python3 -B -m garage_audio.cli mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

Describe a new command in [the command reference](cli.md#offline-planners-and-records). No check does that for you.

## The dashboard panel

A panel is one plain ES module in `web/`, without a framework, a build step or `npm install`. Read `web/mic_check.js` and
`web/limiter.js` first.

### Build elements, not markup

Advisor panels create every element with `document.createElement`, and drawings with `document.createElementNS`. All text goes in
through `textContent`. They never use `innerHTML`, `outerHTML`, `insertAdjacentHTML` or `document.write`: a label or a pasted plan is
untrusted, and must stay text.

```js
const node = (tag, className, text) => {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
};
```

The tests of the panels read the source and fail if it has such a name in it. They also pass in hostile labels, such as
`<img src=x onerror=alert(1)>`, and check that no such element appears. A few older pages outside the advisors (`web/setup.js`,
`web/chat.js`, `web/spotify-setup.js`, `web/ma-enrollment.js`) still use `innerHTML` for their own fixed templates. Do not copy that.

### Parity with Python

Most advisor panels calculate in the browser, with a JavaScript port of the Python module. Two versions of a safety rule can drift
apart, so a test compares them. **There are no stored fixtures.** The test starts Python and asks the real module:

1. The test file builds the inputs: ordinary values, values just below, on and above each limit, damaged ones, and random ones from a
   fixed seed.
2. It starts `python3 -B -c '...'` in the root of the repository, and sends the inputs as JSON on standard input.
3. Python calls the advisor for each input, and prints the result, or the code and message of the refusal.
4. The test calls the JavaScript port with the same inputs and compares fields, order, values and messages.

Read `python()`, `encode()` and `compare()` in
[`web/tests/mic-check-panel.test.js`](../../web/tests/mic-check-panel.test.js). A minimal version for the example above, with
`web/level_match.js`:

```js
export class LevelMatchError extends RangeError {
  constructor(message, code = 'invalid_argument') { super(message); this.code = code; }
}
const INPUTS = ['left_db', 'right_db'], LEVEL_DB = [0, 140], TRIM_DB = [-24, 0];
// Rounds as Python does: an exact tie goes to the even digit.
function tidy(value, digits) {
  const size = Math.abs(value);
  let text = size.toFixed(digits);
  if (size * 2 ** (digits + 1) % 2 === 1 && Number(text.at(-1)) % 2) text = (size * (1 - 2 ** -50)).toFixed(digits);
  return Number(text) * (value < 0 ? -1 : 1) + 0;
}
export function planLevelMatch(values) {
  if (!values || typeof values !== 'object' || Array.isArray(values)) throw new LevelMatchError('inputs: must be an object');
  if (Object.keys(values).length !== INPUTS.length || !INPUTS.every(name => Object.hasOwn(values, name)))
    throw new LevelMatchError(`inputs: needs exactly ${INPUTS.join(' and ')}`);
  const inputs = {}, trims = {};
  for (const name of INPUTS) {
    const value = values[name];
    if (typeof value !== 'number' || !(value >= LEVEL_DB[0] && value <= LEVEL_DB[1]))
      throw new LevelMatchError(`${name}: must be a number from ${LEVEL_DB[0]} to ${LEVEL_DB[1]}`);
    inputs[name] = value + 0;
  }
  const quiet = Math.min(...Object.values(inputs));
  for (const name of INPUTS) trims[name] = tidy(quiet - inputs[name], 2);
  if (Math.min(...Object.values(trims)) < TRIM_DB[0])
    throw new LevelMatchError(`the speakers differ by more than ${-TRIM_DB[0]} dB: check the wiring`, 'out_of_range');
  return {schema_version: 1, applied: false, live_sound_changed: false, inputs, trims_db: trims};
}
```

And its test, `web/tests/level-match-panel.test.js`:

```js
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {LevelMatchError, planLevelMatch} from '../level_match.js';

const ROOT = fileURLToPath(new URL('../../', import.meta.url));
const PYTHON = spawnSync('python3', ['--version']).status === 0;
const CODE = `import json, sys
from garage_audio import level_match_advisor as lm
def outcome(values):
    try: return {'result': lm.plan_level_match(values)}
    except lm.LevelMatchError as error: return lm.error_payload(error)
print(json.dumps([outcome(values) for values in json.load(sys.stdin)]))`;
// JSON.stringify writes NaN and infinity as null and -0 as 0. Python reads all of them.
const odd = value => typeof value === 'number' && (!Number.isFinite(value) || Object.is(value, -0));
const encode = input => JSON.stringify(input, (_, value) => odd(value) ? `@@${Object.is(value, -0) ? '-0.0' : value}@@` : value)
  .replace(/"@@(NaN|-?Infinity|-0\.0)@@"/g, '$1');
const outcome = values => {
  try { return {result: planLevelMatch(values)}; } catch (error) {
    if (!(error instanceof LevelMatchError)) throw error;
    return {code: error.code, message: error.message};
  }
};
const LEVELS = [0, -0, 70, 70.005, 70.125, 70.375, 94, 94.01, 140, 140.001, -1, NaN, Infinity, -Infinity, true, null, '70', []];
const INPUTS = [null, 3, [], {}, {left_db: 70}, {left_db: 70, right_db: 70, extra: 1},
  ...LEVELS.flatMap(left_db => LEVELS.map(right_db => ({left_db, right_db})))];

test('every plan and refusal is that of Python', {skip: PYTHON ? false : 'python3 is not installed'}, () => {
  const run = spawnSync('python3', ['-B', '-c', CODE], {cwd: ROOT, input: encode(INPUTS), encoding: 'utf8'});
  assert.equal(run.status, 0, run.stderr);
  const answers = JSON.parse(run.stdout);
  assert.equal(answers.length, INPUTS.length);
  INPUTS.forEach((input, i) => {
    assert.deepEqual(outcome(input), answers[i], encode(input));
    assert.equal(JSON.stringify(outcome(input)), JSON.stringify(answers[i]), encode(input)); // the order too
  });
});
```

Run one file, or all web tests as CI does:

```sh
node --test web/tests/mic-check-panel.test.js
node --test web/tests/*.test.js
```

Notes:

- **Read the number of skipped tests.** Without `python3` on the path the parity tests are skipped, not failed. The tests in
  `web/tests/browser.test.js` are always skipped unless you set up a browser for them.
- **Python rounds a tie to the even digit; `toFixed` does not.** `tidy` above is the function the panels use.
- **JavaScript cannot tell 7 from 7.0.** `web/mic_check.js` names the places where it accepts a value that Python refuses.
- **Change both sides in one pull request**, with new cases for the rule that you changed.

Then add the section to `web/index.html` and the wiring to `web/app.js`
([checklist](../../CONTRIBUTING.md#a-new-dashboard-panel)). Test the locked and the view-only state as well.

## The ops MCP tool

The ops MCP server offers advisors to agents. Handlers are in `garage_audio/ops_mcp/*_ops.py`; `TOOLS` in
`garage_audio/ops_mcp/tools.py` is the one list of tools. `field_advisor_ops.py` and `measurement_qa_ops.py` are good examples.

**The handler** translates arguments and errors, and leaves the calculation to the advisor:

```python
"""Level matching as an ops tool, in both modes (stdlib only)."""
from .. import level_match_advisor
from .acoustics_ops import PLAN_ONLY
from .errors import OpsError


def level_match(ctx, args):
    try:
        plan = level_match_advisor.plan_level_match(args)
    except level_match_advisor.LevelMatchError as error:
        raise OpsError('invalid_argument', error.message) from None
    return {'ok': True, 'safe': level_match_advisor.audit_level_match(plan)['ok'], 'plan': plan, **PLAN_ONLY}


def level_match_audit(ctx, args):
    report = level_match_advisor.audit_level_match(args['plan'])
    return {'ok': True, 'safe': report['ok'], 'audit': report, **PLAN_ONLY}
```

`ok` belongs to the call and `safe` to the plan. An unsafe plan is a result; only arguments that cannot be used are an `OpsError`.

**The entries** in `TOOLS`:

```python
    Tool('level_match_plan', READ, 'Cut the louder of two speakers until both are equally loud.' + PLAN_NOTE,
         obj({'left_db': {**NUM, 'description': 'Measured level of the left speaker in dB SPL.'},
              'right_db': {**NUM, 'description': 'Measured level of the right speaker in dB SPL.'}},
             ['left_db', 'right_db']), level_match_ops.level_match),
    Tool('level_match_audit', READ, 'Check a result of level_match_plan. Everything is worked out again.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': 'The plan in the result of level_match_plan, unchanged.'}},
             ['plan']), level_match_ops.level_match_audit),
```

- **Closed outside.** `obj()` sets `additionalProperties: False`, so an unknown argument is refused before your handler runs.
- **Flat inside.** For a nested value, the newer advisor tools use `{'type': 'object'}` or
  `{'type': 'array', 'items': {'type': 'object'}}` plus a description that names the inner fields. The advisor checks these fields.
  Several older tools have nested schemas with `properties`; that is allowed, but prefer the flat form for a new advisor.
- **`READ` is enough.** `describe()` derives `readOnlyHint: true` from the access level `READ`. Do not write the hint yourself. The hint
  only informs the client. What keeps the tool harmless is that its code changes nothing.
- **One domain.** Add each name to exactly one entry of `DOMAINS` in `garage_audio/ops_mcp/discovery.py`.

**The documentation.** Add the tools to the tables under [Ops tools](mcp.md#ops-tools), in a column headed `Tools`. Then run:

```sh
python3 scripts/check-mcp-docs.py
```

It compares names, not numbers. **The number of tools is also written in several documents and tests.** Print the current number and
search for it before you change the list:

```sh
python3 -B -c 'from garage_audio.ops_mcp.tools import READ, TOOLS; print(len(TOOLS), sum(t.access == READ for t in TOOLS))'
git grep -nwE '172|111' -- README.md docs 'tests/ops_mcp_*.py' tests/enclosure_advisor.py
```

Replace `172|111` with the two numbers that the first command prints. Not every hit is a tool count.

**Tip: field names that look like tools.** The check takes a name in backticks for a tool if it starts with the first word of any
tool, such as `phase_` or `coverage_`. If your section of the MCP guide mentions a field like `phase_deg` or `coverage_pct`, add the
field to the set of that server in `NOT_TOOLS` in `scripts/check-mcp-docs.py`. Otherwise the check reports it as not a tool of this
server and fails. Fenced code blocks and other pages are not checked.

Copy the structure of `tests/ops_mcp_field_advisors.py` for the test: the same result as the advisor, the refusals, both modes, the
registration, and an audit of tampered results.

## Before you open a pull request

Run these from the root of the repository. Each takes seconds, needs nothing installed and must exit with 0:

```sh
git add -N .                                        # so that the next check sees your new files
python3 scripts/check-no-host-values.py             # no host-specific values of the author
python3 scripts/check-mcp-docs.py                   # mcp.md lists every tool
python3 scripts/gen-audio-boot-inputs.py --check    # the installer manifest matches the tree
PYTHONPATH=. python3 -m unittest tests/docs_links.py tests/docs_recipes.py    # links, anchors and recipes
```

If your temporary directory is small or not writable, put `TMPDIR=<directory>` in front of a command.

Then the tests of what you changed. For measurement QA, for example:

```sh
python3 scripts/run-synthetic-tests measurement_qa.py ops_mcp_measurement_qa.py test_inventory.py
node --test web/tests/mic-check-panel.test.js       # if you changed a panel or an advisor that has one
```

And everything that CI runs without installed packages:

```sh
python3 scripts/run-synthetic-tests --web
```

**Never run all of `tests/` with discovery or a glob.** Some files there contact a real audio host
([running tests safely](../../CONTRIBUTING.md#running-tests-safely)).

Check by hand:

- [ ] The advisor imports only the standard library and other advisors.
- [ ] NaN, infinity, true, false, text, a missing field and an unknown field each have a test.
- [ ] `"applied": 0` and a changed result fail the audit.
- [ ] Python and JavaScript give the same result, if there is a panel, and the parity test was not skipped.
- [ ] The page says which model it uses and what it cannot know.
- [ ] No measurement, serial number, address or path of your own installation is in the change. The first check knows only the author's
      values, not yours.
- [ ] The description says what you did **not** verify.

The full list: [pull request checklist](../../CONTRIBUTING.md#pull-request-checklist).

## Take part

Garage Audio has run on one installation. The software is tested; most of the sound is not. That is where you can help, also without
writing code.

**Send a hardware report.** This is what the project needs most, and a failure is as useful as a success.

| Already reported to work | Nobody has confirmed it yet |
|---|---|
| Spotify Connect in stereo, on one Behringer UMC1820, by the author | Any other USB DAC, or a second installation |
| | A 2.1 or 2.2 system, or bi-amp |
| | The limiter, or a correction, on real speakers |
| | Sweeps and microphone capture |
| | Whether the prediction of an advisor agrees with a measurement |

Use the [install or hardware report](https://github.com/blankenshipz/garage-audio/issues/new?template=install_report.yml). Name the DAC,
the layout and the last step that worked, and read what you paste before you send it. Before you connect an amplifier, read
[wiring and safety](hardware-wiring-and-safety.md). Never run a test signal on speakers that you are not standing next to.

**Compare an advisor with your room.** Enter your numbers, measure, and tell us how far apart they are. Describe the difference in
the issue; do not commit your measurement files.

**Expose an advisor that exists.** The calculation and its tests are done, so these are good first pull requests:

- The [phase advisor](../phase-advisor.md) and the [imaging advisor](../imaging-advisor.md) can only be used from Python. They have no
  command, no ops tool and no panel.
- The [coverage advisor](../coverage-advisor.md) and the [DSP linter](../dsp-linter.md) have a command, but no ops tool.
- The [environment](../environment-advisor.md), [noise floor](../noise-floor-advisor.md) and
  [listening test](../listening-test-advisor.md) advisors have ops tools, but no command and no panel.

**Write a new advisor.** Bring a question that you had to answer for your own system, and a published formula or standard for it.
[Open an issue](https://github.com/blankenshipz/garage-audio/issues) first if you are not sure that it fits.

Small pull requests are welcome, and so are corrections of a formula or a sentence. Start with [CONTRIBUTING.md](../../CONTRIBUTING.md)
and the [code of conduct](../../CODE_OF_CONDUCT.md). Report vulnerabilities through [SECURITY.md](../../SECURITY.md) instead of an issue.

## Related

- [Adopt or integrate Garage Audio](open-source-adoption.md): try the advisors in five minutes
- [Architecture and speaker safety](architecture-and-safety.md): every limit and where it is enforced
- [Connecting MCP clients](mcp.md): every endpoint, token and tool
- [Evaluating an agent](agent-evaluation.md): how the limits are tested against an agent
