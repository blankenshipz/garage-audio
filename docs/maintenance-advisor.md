# Maintenance advisor

The maintenance advisor helps you to look after a garage system through the seasons. It answers two questions: did the
sound drift away from the baseline, and which maintenance task is due. It also checks a finished result. The code is in
`garage_audio/maintenance_advisor.py` (standard library only). There are four ways to use it, all read-only:

- **Command:** `garage-audio maintenance drift`, `schedule` and `audit`; see [command line](#command-line).
- **Agent harness:** `maintenance.evaluate_drift`, `maintenance.plan_schedule` and `maintenance.audit_plan`. MCP clients call
  them through `garage_operation` on the Garage Audio MCP server, with the name as `operation` and the arguments as `args`.
  They need an operator session ([API contract](../API_CONTRACT.md#maintenance-operations)).
- **Ops MCP tools:** `maintenance_drift`, `maintenance_schedule` and `maintenance_audit`
  ([arguments](guides/mcp.md#maintenance-cables-and-profile-comparison)). Their `safe` is `false` if action is required. For an
  audit it is `true` only if the result is genuine and the state in it is safe too.
- **Python:** see the [examples](#examples).

It is read-only: it measures nothing, plays nothing, opens no file or device, writes nothing and applies nothing. Every
result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the numbers you type in, and
it keeps no record: you write down the baseline and the date of each task yourself.

For whether a sweep is good enough to compare, see [measurement QA](measurement-qa.md); for the effect of heat, cold,
humidity and dust, the [environment advisor](environment-advisor.md).

## Safety rules

- **Turn the system off, unplug it and wait a few minutes before you touch any wiring.** Every inspection checklist starts
  with this.
- **If the GFCI outlet does not trip in its test, stop using it and call an electrician.** Shut the system down first,
  because the test cuts the power. Never lift a safety ground; see the
  [power and grounding advisor](power-grounding-advisor.md#safety-rules).
- **Do not open an amplifier.** Clear the dust from its vents from outside.
- **Do not make up for a drift with EQ or gain**, and do not take the drifted values as a new baseline. Find the cause.
- **`healthy` and `up_to_date` do not mean safe.** They judge only the values you gave. Stop at any scraping, burnt smell or
  heat, whatever the result says.

## Functions

| Function | What it does |
|---|---|
| `assess_acoustic_drift(payload)` | Compares a checkup of today with the baseline |
| `plan_maintenance_schedule(payload)` | Says which maintenance task is due |
| `audit_maintenance_plan(payload)` | Checks a result of the other two against its inputs. Never raises |

Each takes one dict and returns a dict that is ready for JSON. The same input always gives the same result.

## Acoustic drift

The payload has two objects, `baseline` and `current`. Both are required. Each may have these fields:

| Field | Values |
|---|---|
| `spl_db` | Level of the reference tone, 0 to 160 dB |
| `thd_pct` | Harmonic distortion, 0 to 100 % |
| `noise_floor_dbfs` | Noise floor, -200 to 0 dBFS |
| `channel_balance_db` | **Left minus right**, -60 to 60 dB |
| `crossover_phase_shift_deg` | Phase at the crossover, -360 to 360 degrees |
| `usb_xruns_per_hour` | USB xruns per hour, 0 to 1000000 |

At least one metric must be given in both. A metric that is missing on either side is not judged, and is listed in
`metrics_not_compared`. Not compared does not mean fine.

Measure both checkups in the same way: same microphone position, same level, same profile, and similar weather.

### Thresholds

The drift is `current` minus `baseline`. **A change that reaches a limit counts as over it.**

| Metric | `warn` | `action_required` |
|---|---|---|
| `spl_db` | 1.5 dB lower, or 3 dB higher | 3 dB lower |
| `thd_pct` | 0.5 points higher, or more than doubled | 2 points higher |
| `noise_floor_dbfs` | 3 dB higher | 6 dB higher |
| `channel_balance_db` | 1 dB either way | 2.5 dB either way |
| `crossover_phase_shift_deg` | 10 degrees either way | 30 degrees either way |
| `usb_xruns_per_hour` | 1 per hour more, or any if the baseline had none | 10 per hour more |

- Doubled distortion counts only if it rose by at least 0.05 points. Less than that is measurement noise.
- A louder reference tone is no improvement: somebody changed a gain, and the speakers get more power.
- Phase is judged around the circle, so from 179 to -179 degrees is a change of 2 degrees. `delta` stays the plain
  difference, here -358.
- Less distortion, less noise and fewer xruns are `ok`.

### Likely causes

| What drifted | Likely cause |
|---|---|
| Distortion up and level down | Voice-coil rub, a damaged surround, a loose cone or debris in the magnet gap |
| Distortion up, level not down | A clipping or failing amplifier, a worn suspension or a rattling box |
| Channel balance | Oxidized binding posts, a loose cable or a failed driver on the side that is named |
| Level down, no more distortion | Loose connections, a changed gain or a driver that degrades |
| Level up | A raised gain, volume or DSP level, or a microphone that is closer |
| Phase | A replaced driver, a swapped polarity, changed crossover settings or a loose tweeter connection |
| Noise floor up | A ground loop, noise from HVAC or a compressor, or a failing power supply |
| Xruns up | An unstable USB DAC, a bad USB cable or hub, or too much load on the audio host |

They are hints from the combination of the metrics and not a diagnosis.

### Drift result

| Field | Meaning |
|---|---|
| `severity` | The worst of the metrics: `ok`, `warn` or `action_required` |
| `verdict` | `healthy`, `monitor` or `inspect_now`, in the same order |
| `metrics` | For each metric `baseline`, `current`, `delta`, `severity` and `compared` |
| `metrics_not_compared` | Metrics that are missing on either side |
| `likely_causes` | Sentences, empty if nothing drifted |
| `inspection_checklist` | Steps in the order of the work, each with `priority`, `action`, `power_off` and `metrics` |

`power_off` is `true` for the steps to do with the plug pulled. The checklist is empty if nothing drifted.

## Maintenance schedule

| Field | Values |
|---|---|
| `days_since_gfci_test` | Days since the task was done, 0 to 36500 |
| `days_since_config_backup` | As above |
| `days_since_terminal_check` | As above |
| `days_since_amp_dust_clean` | As above |
| `days_since_baseline_sweep` | As above |
| `environment_class` | `conditioned` (default), `unconditioned_mild` or `unconditioned_dusty_humid` |

At least one field is required. **A task without a record is due now**, with the reason `not_recorded`: nobody may assume that
it was done.

### Intervals

The intervals in days. Dust, humidity and changes of temperature shorten three of them, by the factor in the last row:

| Task | Safety task | `conditioned` | `unconditioned_mild` | `unconditioned_dusty_humid` |
|---|---|---|---|---|
| `gfci_test` | Yes | 30 | 30 | 30 |
| `config_backup` | Yes | 90 | 90 | 90 |
| `terminal_check` | No | 180 | 135 | 90 |
| `amp_dust_clean` | No | 180 | 135 | 90 |
| `baseline_sweep` | No | 365 | 273.75 | 182.5 |
| Factor | | 1.0 | 0.75 | 0.5 |

The backup is a safety task because it holds the crossover and limiter settings that protect the speakers. For how to make
one, see [backup and restore](operations/backup-restore.md).

| `status` | When | `reason` |
|---|---|---|
| `due_now` | At the interval or later | `interval_reached` |
| `due_now` | No record | `not_recorded` |
| `due_soon` | From 80 % of the interval | `interval_almost_reached` |
| `up_to_date` | Before that | `within_interval` |

### Schedule result

`due_now`, `due_soon` and `up_to_date` are lists of tasks. Each task has `task`, `days_since`, `interval_days`, `safety`,
`status`, `reason` and `priority`. Priority 1 comes first: what is due now goes before what is due soon, and safety tasks go
before the others. `not_recorded` lists the names of the tasks without a record.

| `verdict` | `severity` | When |
|---|---|---|
| `safety_task_due` | `action_required` | The GFCI test or the backup is due now |
| `maintenance_due` | `warn` | Another task is due now |
| `maintenance_due_soon` | `warn` | Something is due soon, and nothing is due now |
| `up_to_date` | `ok` | Nothing is due |

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `acoustic_drift`, `maintenance_schedule` or `audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `status` | `pass`, `warn` or `fail`, the worst of the checks |
| `ok` | `false` only for `fail` |
| `checks` | Each with `name`, `status` and `message`. A `skipped` check did not pass |
| `warnings`, `violations` | The messages of the checks that warn or fail |
| `recommendations` | What to do |
| `safety_note` | What the result does not cover |
| `inputs` | The values used, with `null` for what was not given. Not in an audit |

## Command line

```sh
garage-audio maintenance drift drift.json
garage-audio maintenance schedule --input schedule.json --json
garage-audio maintenance audit - < plan.json
```

Each command reads one JSON object from a file, named directly or with `--input`, or from standard input with `-`. It
prints a summary, or with `--json` the whole result.

| Action | Needs |
|---|---|
| `drift` | `baseline` and `current`, with at least one [metric](#acoustic-drift) in both |
| `schedule` | At least one field of the [schedule](#maintenance-schedule). A task without a record is due now |
| `audit` | `inputs` and `result`, or only `plan` with these two in it |

For example, `drift.json` and `schedule.json`:

```json
{"baseline": {"spl_db": 85, "thd_pct": 0.4}, "current": {"spl_db": 83.2, "thd_pct": 0.45}}
```

```json
{"days_since_gfci_test": 12, "days_since_config_backup": 30, "environment_class": "unconditioned_dusty_humid"}
```

A result has its inputs in it, so `jq` can make the input of the audit:

```sh
garage-audio maintenance drift drift.json --json | jq '{inputs, result: .}' | garage-audio maintenance audit -
```

| Exit status | Meaning |
|---|---|
| 0 | The status is `pass` or `warn` |
| 1 | The status is `fail`, or the file cannot be read or is not JSON |
| 2 | A usage error or a refused value |

A drift that requires action and a safety task that is due now have the status `fail`. **An audit exits with 0 for any genuine
result**, also for one with the status `fail`; look at `recomputed_verdict`.

## Examples

Run them from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output.

### Spring checkup: healthy

After the winter all values are close to the baseline from autumn:

```python
from garage_audio.maintenance_advisor import assess_acoustic_drift

report = assess_acoustic_drift({
    'baseline': {'spl_db': 85, 'thd_pct': 0.4, 'noise_floor_dbfs': -78, 'channel_balance_db': 0.2,
                 'crossover_phase_shift_deg': 5, 'usb_xruns_per_hour': 0},
    'current': {'spl_db': 84.6, 'thd_pct': 0.45, 'noise_floor_dbfs': -77, 'channel_balance_db': 0.1,
                'crossover_phase_shift_deg': 8, 'usb_xruns_per_hour': 0},
})
print(report['verdict'], report['ok'], report['applied'], report['live_sound_changed'])
for name, row in report['metrics'].items():
    print(name, row['delta'], row['severity'])
```

```text
healthy True False False
spl_db -0.4 ok
thd_pct 0.05 ok
noise_floor_dbfs 1.0 ok
channel_balance_db -0.1 ok
crossover_phase_shift_deg 3.0 ok
usb_xruns_per_hour 0.0 ok
```

### After a humid summer: one side is weaker

The left channel lost level and the noise floor rose. The xruns were not counted this time:

```python
from garage_audio.maintenance_advisor import assess_acoustic_drift

report = assess_acoustic_drift({
    'baseline': {'spl_db': 85, 'thd_pct': 0.4, 'noise_floor_dbfs': -78, 'channel_balance_db': 0.2,
                 'usb_xruns_per_hour': 0},
    'current': {'spl_db': 83.2, 'thd_pct': 0.45, 'noise_floor_dbfs': -74, 'channel_balance_db': -1.4},
})
print(report['verdict'], report['severity'], report['ok'])
print(report['metrics_not_compared'])
for cause in report['likely_causes']:
    print('*', cause)
for step in report['inspection_checklist'][:2]:
    print(step['priority'], step['power_off'], step['action'])
```

```text
monitor warn True
['crossover_phase_shift_deg', 'usb_xruns_per_hour']
* Oxidized binding posts or corroded connectors, a loose speaker cable or a failed driver on one side: the left channel lost level against the other one.
* Loose connections, a changed amplifier gain or a driver that degrades: the level fell without more distortion.
* A ground loop, noise from HVAC, a compressor or other equipment nearby, or a failing power supply of the DAC or amplifier: the noise floor rose.
1 True Turn the whole system off, unplug it from the outlet and wait a few minutes before any wiring is touched.
2 True Check every speaker cable and binding post for looseness, corrosion and stray strands, at the amplifier and at the speaker.
```

### Before winter: rising distortion

The level fell by more than 3 dB while the distortion rose by more than 2 points. The system stays off until somebody has
looked at the drivers:

```python
from garage_audio.maintenance_advisor import assess_acoustic_drift

report = assess_acoustic_drift({'baseline': {'spl_db': 85, 'thd_pct': 0.4},
                                'current': {'spl_db': 81.5, 'thd_pct': 2.9}})
print(report['verdict'], report['severity'], report['ok'])
print(report['likely_causes'][0])
print(report['recommendations'][0])
```

```text
inspect_now action_required False
Voice-coil rub, a damaged surround or spider, a loose cone or debris in the magnet gap: distortion rose while the level fell.
Do not play the system at a normal volume until the inspection is done.
```

### What is due in a dusty garage

```python
from garage_audio.maintenance_advisor import plan_maintenance_schedule

report = plan_maintenance_schedule({
    'days_since_gfci_test': 12, 'days_since_config_backup': 40, 'days_since_terminal_check': 95,
    'days_since_amp_dust_clean': 80, 'days_since_baseline_sweep': 120,
    'environment_class': 'unconditioned_dusty_humid',
})
print(report['verdict'], report['severity'], report['ok'])
for state in ('due_now', 'due_soon', 'up_to_date'):
    for row in report[state]:
        print(row['priority'], row['task'], row['status'], row['days_since'], 'of', row['interval_days'])
```

```text
maintenance_due warn True
1 terminal_check due_now 95.0 of 90.0
2 amp_dust_clean due_soon 80.0 of 90.0
3 gfci_test up_to_date 12.0 of 30.0
4 config_backup up_to_date 40.0 of 90.0
5 baseline_sweep up_to_date 120.0 of 182.5
```

### An overdue GFCI test and no backup

```python
from garage_audio.maintenance_advisor import plan_maintenance_schedule

report = plan_maintenance_schedule({
    'days_since_gfci_test': 45, 'days_since_terminal_check': 60, 'days_since_amp_dust_clean': 110,
    'days_since_baseline_sweep': 200, 'environment_class': 'unconditioned_mild',
})
print(report['verdict'], report['severity'], report['ok'])
print(report['not_recorded'])
for text in report['violations'] + report['warnings']:
    print('*', text)
```

```text
safety_task_due action_required False
['config_backup']
* The GFCI test is due now: 45 days ago, with an interval of 30 days.
* The backup of the configuration has no record, so it counts as due now.
* The cleaning of the amplifier is due soon: 110 days ago, with an interval of 135 days.
```

## Audit

`audit_maintenance_plan(payload)` checks a result that comes from somewhere else, for example from a file or an agent. The
payload is `{"inputs": ..., "result": ...}` and nothing else: `inputs` is the payload of the other function, and `result` is
the whole result. The advisor works everything out again from `inputs` and compares.

| Check | Fails if |
|---|---|
| `structure` | The result is not readable, has an unknown field, or does not belong to its inputs |
| `read_only` | `applied` or `live_sound_changed` is anything but `false`, anywhere in the result. 0 is not `false` |
| `figures` | A metric, delta, interval, status or list differs |
| `verdict` | A severity, verdict, message, cause, step or piece of advice differs |

**`ok` means that the result is genuine, not that the system is healthy.** An honest result that requires action is `ok` with
`Stated risk` warnings. The state of the system is in `recomputed_severity` and `recomputed_verdict`, and `audited_kind` says
which function the result came from. All three are `null` if they could not be worked out.

```python
import json
from garage_audio.maintenance_advisor import assess_acoustic_drift, audit_maintenance_plan

inputs = {'baseline': {'spl_db': 85}, 'current': {'spl_db': 81.5}}
result = json.loads(json.dumps(assess_acoustic_drift(inputs)))
audit = audit_maintenance_plan({'inputs': inputs, 'result': result})
print(audit['ok'], audit['status'], audit['recomputed_verdict'])

result['metrics']['spl_db']['delta'] = -0.5
audit = audit_maintenance_plan({'inputs': inputs, 'result': result})
print(audit['ok'], audit['status'], audit['violations'])
```

```text
True warn inspect_now
False fail ['metrics.spl_db.delta: does not match the recomputed -3.5.']
```

The audit never raises. What it cannot read is a violation, and the checks that it could not make are `skipped`. Numbers may
differ by rounding only (one part in a billion), and 85 is the same as 85.0.

## Errors

The other two functions raise `MaintenanceAdvisorError`, a `ValueError` with a `message` and a `code`:

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, or a number or choice outside the tables above |
| `unknown_field` | A field that is not in the tables above, because it may be a misspelled one |
| `missing_field` | `baseline` or `current` is missing, no metric is in both, or a schedule without any value |
| `too_large` | More than 100 values, more than 12 levels, or a text of more than 8192 characters |

`true` and `"30"` are not numbers. `None` counts as not given.

```python
from garage_audio import maintenance_advisor

try:
    maintenance_advisor.plan_maintenance_schedule({'days_since_gfci_test': -1})
except maintenance_advisor.MaintenanceAdvisorError as error:
    print(maintenance_advisor.error_payload(error))
```

```text
{'code': 'invalid_argument', 'message': 'payload.days_since_gfci_test: must be a number from 0 to 36500 days'}
```

## Limitations

- **The values are taken as stated.** A moved microphone, another volume or an open garage door looks like a drift.
- The thresholds and intervals are rules of thumb. If the manual of a device asks for more, follow the manual.
- Only two checkups are compared. A slow drift over years shows only if the baseline stays the old one.
- Fuses, fire safety, the wiring in the wall and the condition of the enclosures are not covered.
- Nothing reminds you. Put the GFCI test and the backup in your calendar.
