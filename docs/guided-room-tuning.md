# Guided room tuning

A tuning session takes you from a measurement of the room to a saved correction, one step at a time.
It can stop after any step and continue later, in another process or with another operator: a person
with the command line, or an agent that calls the Python functions. The rules are in
`garage_audio/guided_tuning.py` (standard library only).

What it does not do:

- **It does not measure by itself.** It accepts a measurement you made, or calls the measuring function
  of an adapter.
- **The command line is offline.** `garage-audio tune` plays nothing and does not change the sound
  configuration in use. Only a [live adapter](#adapters) does, and none is included yet.
- **It proves nothing about the sound.** Improvements are predicted from the measurement.
  `acoustic_improvement_verified` is always `false`; only a new measurement and your ears can tell.
- **Of the agent surfaces, only the ops MCP server has it**: seven offline
  [`guided_tuning_*` tools](guides/mcp.md#guided-room-tuning), which keep their session apart from the one of
  `garage-audio tune`. The Garage Audio MCP server and the on-platform agent have no tool for it.

## Quick start

```sh
garage-audio tune start --profile-name evening --measurement-level -30
garage-audio tune next                           # preflight
garage-audio tune next --input measurement.json  # record the measurement
garage-audio tune next                           # analyse it
garage-audio tune next                           # build the candidate
garage-audio tune ab candidate                   # compare
garage-audio tune ab baseline
garage-audio tune commit                         # or: rollback, cancel
```

`garage-audio tune status` shows where the session is and what comes next, at any time.

## Phases

The phase is the step that runs next.

| Phase | What `next` does there | Input |
|---|---|---|
| `preflight` | Repeats the checks and stops if one fails | none |
| `baseline_measure` | Records the measurement made with the baseline active | `measurement` |
| `analyze_room` | Finds resonances and dips, recommends cuts, looks at crossover and delay | `analysis`, optional |
| `propose_correction` | Builds the candidate, checks it and saves it; does not apply it | `candidate`, optional |
| `ab_audition` | Refused: choose a slot, then commit, roll back or cancel | |
| `committed`, `rolled_back`, `cancelled` | The session is finished | |

Only one session can be open. After a finished one, `start` begins a new session and keeps the old
record once, as `guided-tuning-session.previous.json`; the one before that is overwritten.

## Commands and functions

Every function takes the state directory first. All but `get_status` accept `adapter=`.

| Command | Function | Effect |
|---|---|---|
| `tune start` | `start_session(state_dir, target_curve=None, profile_name=None, measurement_level_dbfs=None, identify_level_dbfs=None, baseline=None, tweeter_floor_hz=None, adapter=None)` | Captures the baseline, runs the preflight checks, opens the session |
| `tune status` | `get_status(state_dir)` | Reads only. Without a session: phase `none`, no error |
| `tune next` | `advance_step(state_dir, inputs=None, adapter=None)` | Runs the current step |
| `tune ab baseline`, `tune ab candidate` | `set_ab_slot(state_dir, slot, adapter=None)` | Switches during the audition |
| `tune commit` | `commit_session(state_dir, profile_name=None, adapter=None)` | Makes the candidate active if it is not, saves it, ends the session |
| `tune rollback` | `rollback_session(state_dir, adapter=None)` | Applies the baseline again, always, and ends the session |
| `tune cancel` | `cancel_session(state_dir, adapter=None)` | Ends the session; applies the baseline if the candidate is, or may be, active |

Options:

- `--state-dir DIR`: default `GARAGE_DASHBOARD_DATA_DIR` if it is set, otherwise `./state`. The directory
  must belong to you, have mode 700 and be reached without symbolic links. `start` creates it.
- `--json`: on every action, also for a refusal.
- `start --target-curve JSON`: an object such as `{"low_hz": 20, "high_hz": 1000, "tilt_db": -3}`, or a file
  with one. `tilt_db` is the total change over the band. Without it the target is flat.
- `start --measurement-level DBFS`: default -30, at most -12.
- `start --profile-name NAME`, `commit --profile-name NAME`: 1 to 60 letters, digits, `-` and `_`. The name
  given at `commit` wins. An existing profile is never replaced.
- `next --input FILE`: a JSON object with the input of the current phase, and nothing else.

The exit status is 0 on success, 1 when a step is refused, and 2 on a usage error or an invalid value.

From the command line the baseline is a neutral stereo placeholder, because the command cannot read your
configuration. For another layout (with a sub, or bi-amp) use the Python function with `baseline=`:

```python
from garage_audio import guided_tuning
guided_tuning.start_session('/path/to/state', baseline=configuration)
```

`baseline` is a [DSP configuration](audio-configuration.md), or
`{"configuration": ..., "protection": ...}` to include the protection settings. The other steps then work
from the command line.

## Inputs

A measurement:

```json
{"measurement": {
  "source": "measured",
  "level_dbfs": -30,
  "sample_rate": 48000,
  "calibration_applied": true,
  "channels": {
    "left": {"seat": [[20, -3.1], [21.2, -2.8]], "bench": [[20, -4.0], [21.2, -3.6]]},
    "right": {"seat": [[20, -2.9], [21.2, -2.5]], "bench": [[20, -3.7], [21.2, -3.4]]}
  }
}}
```

- Channels are `left`, `right` and `sub`, and only those that the baseline routes. Each has 1 to 5 named
  positions, the same for all channels, or directly one list of points.
- A position has 3 to 2000 points, `[hz, db]` or `{"frequency_hz": ..., "db": ...}`, in increasing
  frequency (the example is shortened). They must cover at least one octave.
- Only `channels` is required. `source` is `measured`, `synthetic` or `unspecified`.
- `arrival_ms`, such as `{"left": 5.0, "right": 5.1, "sub": 9.0}`, are arrival times against one common
  clock. Delays are suggested only with it: a frequency response contains no timing.

An `analysis` replaces the fitted cuts with your own: `{"analysis": {"filters": {"left": [{"freq": 60,
"q": 4, "gain": -4}]}}}`. A `candidate` replaces the whole proposal with a complete DSP configuration.
Both pass the same safety checks.

## What the analysis reports

- `channels.*.modal_peaks`: resonances up to 300 Hz, whether a cut is useful, and the predicted change.
- `channels.*.nulls`: dips. They are never filled; move the speaker or the seat.
- `recommended_filters`: at most four cuts per channel, up to 6 dB each.
- `crossover` and `delay`: suggestions only. They are **not** part of the automatic candidate, because they
  change how sub and mains add up. Change them separately and measure again.
- `findings`: the same in sentences, with a stable `code`: `modal_peak`, `null`, `no_useful_cut`,
  `calibration_unconfirmed`.

If the baseline already has a correction, the automatic proposal is refused: the new filters would replace
a correction that was active during the measurement.

## Status

Every successful call returns this shape. Calls that change something add `result`.

```json
{
  "ok": true,
  "schema": 1,
  "session_id": "0123456789abcdef0123456789abcdef",
  "phase": "ab_audition",
  "terminal": false,
  "completed_steps": ["preflight", "baseline_measure", "analyze_room", "propose_correction"],
  "next_action": {"operation": "set_ab_slot", "command": "garage-audio tune ab candidate", "description": "..."},
  "guardrails": {
    "status": "enforced", "eq_gain_max_db": 0.0,
    "measurement_level_max_dbfs": -12.0, "measurement_level_dbfs": -30.0,
    "identify_level_max_dbfs": -20.0, "tweeter_highpass_min_hz": 800,
    "limiter_enabled": true, "limiter_db": -1.0,
    "play_cap_seconds": 14400, "baseline_captured": true
  },
  "ab": {"active_slot": "baseline", "pending_slot": null, "candidate_ready": true, "auditioned": false},
  "adapter": {"name": "offline", "live": false},
  "baseline": {"snapshot_id": "...", "source": "placeholder", "sha256": "..."},
  "checks": [{"check": "microphone", "status": "not_checked", "detail": "..."}],
  "target_curve": null,
  "profile_name": "evening",
  "analysis": {"channels": {}, "recommended_filters": {}, "findings": [], "crossover": {}, "delay": {}},
  "candidate": {"snapshot_id": "...", "source": "analysis", "configuration": {}, "diff": {}},
  "profile": null,
  "discarded": null,
  "acoustic_improvement_verified": false,
  "created_unix": 0,
  "updated_unix": 0
}
```

Without a session, `phase` is `none`, the last two keys are absent and the values that describe a session
are null or empty.

`pending_slot` is not null when a switch was interrupted. The configuration in effect is then not certain:
select a slot again, or cancel. In an offline session `active_slot` is only a record.

## Refusals

The functions raise `GuidedTuningError`, or its subclass `SafetyError` for a safety limit. Both have
`code`, `message`, `requirements` (what to do) and `payload()`. With `--json` the command prints
`{"ok": false, "error": {"code": ..., "message": ..., "requirements": [...]}}`, sometimes with `details`.

| Safety code | Meaning |
|---|---|
| `eq_boost_refused` | A filter gain above 0 dB or not finite, or a raised headroom gain |
| `measurement_level_refused` | Above -12 dBFS or not finite |
| `identify_level_refused` | Above -20 dBFS or not finite |
| `tweeter_highpass_refused` | No tweeter high-pass, or one below the protection floor |
| `limiter_required` | The limiter is disabled, missing or out of range |
| `protection_change_refused` | The candidate changes the protection settings |
| `routing_change_refused` | The candidate changes the layout or an output |
| `unsafe_configuration` | Another value outside the DSP limits |

| Code | Meaning |
|---|---|
| `invalid_arguments` | Malformed input, or input for another phase (exit status 2) |
| `no_session`, `session_active`, `session_finished` | No session, one is already open, or it has ended |
| `invalid_transition` | A/B or commit before the audition |
| `decision_required` | `next` during the audition |
| `preflight_failed`, `baseline_capture_failed` | A check failed, or the current configuration could not be read |
| `measurement_required`, `measurement_failed` | No measurement was supplied, or the adapter could not make one |
| `channel_not_routed` | The baseline has no such speaker |
| `analysis_failed` | The measurement cannot be analysed, for example because its range is too narrow |
| `no_useful_cut` | Nothing to correct. Keeping the baseline is a valid result |
| `uncorrected_baseline_required` | The baseline already has a correction |
| `candidate_not_supported` | The filters do not fit the baseline's layout |
| `apply_failed` | A switch was not confirmed; `details.baseline_restored` says whether the baseline is active |
| `adapter_mismatch`, `adapter_invalid` | Not the adapter that started the session, or an incomplete one |
| `profile_exists` | Choose another name |
| `session_unreadable`, `session_tampered` | The record is damaged or unknown, or a snapshot fails its checksum |
| `session_busy` | Another operation is running |
| `state_dir_unusable`, `storage_failed`, `storage_limit` | The directory or a file cannot be used, or the record is too large |

## Safety

These limits come from the modules that enforce them during playback, and no option relaxes them. They are
checked when a value is recorded, each time the session is read, and again before anything is applied.

- Correction only cuts: peaking filters and shelves have a gain of at most 0 dB.
- Measurement signals are at most -12 dBFS, speaker identification at most -20 dBFS.
- A bi-amp tweeter high-pass is at least 800 Hz. The protection settings of the baseline, or
  `tweeter_floor_hz`, can raise this floor and never lower it.
- The protection limiter is always on. It is confirmed as the last step of the compiled DSP graph.
- The 4-hour play cap is reported and cannot be changed here.
- The baseline is saved before a candidate can exist. A candidate keeps its outputs and protection.
- If the saved candidate was changed, it is not applied. `rollback` and `cancel` still work and report the
  reason in `discarded`. If the **baseline** was changed, nothing is applied: check the configuration by hand.

The checksum finds damage and careless edits. It is no protection against someone who can write to the
directory and recomputes it; the limits above still hold for such a file.

## Files

All files are private (mode 600) and replaced atomically: temporary file, `fsync`, rename, `fsync` of the
directory. The next change removes a temporary file left by a crash.

| File in the state directory | Content |
|---|---|
| `guided-tuning-session.json` | The current session |
| `guided-tuning-session.previous.json` | The finished session before it |
| `guided-tuning-profiles/NAME.json` | A committed profile, with the baseline it replaced |
| `guided-tuning-profiles/NAME.snapshot.json` | The snapshot of its DSP configuration |

A committed profile is a record. The dashboard does not list or load it, and it is separate from the
dashboard's own DSP snapshots. A damaged session file is reported and left as it is; move it away to start again.

## Adapters

An adapter connects a session to real equipment, or to a test. Every callback is optional for an offline
adapter; a live one needs at least `capture_baseline` and `apply`.

```python
from garage_audio import guided_tuning as tuning

adapter = tuning.Adapter(
    'my-system', live=True,
    preflight=lambda context: {'hardware': True, 'dac': True, 'microphone': {'ok': True, 'detail': 'found'}},
    capture_baseline=read_configuration,  # -> {'configuration': ..., 'protection': ...}
    measure=run_sweep,                    # (context) -> a measurement as above
    apply=apply_configuration)            # (state, context) -> {'ok': True, 'zero_pop': True}

tuning.start_session(state_dir, adapter=adapter)
tuning.advance_step(state_dir, adapter=adapter)
```

- `preflight`: a live check that is missing or `None` counts as failed. Offline it is `not_checked`.
- `measure` must stay at or below `context['measurement_level_dbfs']`. Report the level used as `level_dbfs`.
- `apply` receives a checked state: `configuration`, `protection` and `limiter_enabled`. It must mute or ramp
  around the change, and return `ok` only once the complete state is in effect. `context` has `slot`,
  `previous_slot` and `reason` (`audition`, `commit`, `rollback`, `cancel` or `recovery`).
- `zero_pop` is what the adapter observed: `True`, `False` or `None` for unknown. The engine cannot hear a
  pop. It refuses a candidate reported with `False` and returns to the baseline.
- If `apply` raises or does not confirm a candidate, the baseline is applied. If that fails too, the session
  stays open with `pending_slot` set.
- Use the same adapter for the whole session. An offline caller cannot end a live session whose candidate is
  active, because it could not restore anything.
- `apply` must also keep the checks of the system it drives. This module does not replace them.

The tests in `tests/guided_tuning.py` use computed curves and an adapter in memory. They check the
rules, not the sound.
