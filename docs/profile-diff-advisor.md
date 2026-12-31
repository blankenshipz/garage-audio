# Profile diff advisor

You have a working audio profile and a new one that should replace it. The profile diff advisor answers three questions
before you switch: what is different, does the new profile protect the speakers less, and in which order should a person make
the change. The code is in `garage_audio/profile_diff_advisor.py` (standard library only). Use it from Python, with a
[command](#command) or through three read-only [ops MCP tools](#ops-mcp-tools).

It is read-only: it plays nothing, records nothing, opens no file or device and applies nothing. Every result is marked
`"applied": false` and `"live_sound_changed": false`. It compares the values you give it and does not read the real settings.

## Safety rules

- **A tweeter keeps its high-pass.** It is never removed, never below 800 Hz and never more than 1/3 octave lower than before.
- **A ported sub keeps its subsonic high-pass**, at 0.65 times the port tuning or more.
- **EQ is cuts only.** A single band above 0 dB blocks the change.
- **The limiter ceiling is never above 0 dBFS**, nor above your own `max_safe_ceiling_dbfs`. Raising it at all needs a review.
- **Music plays for at most 4 hours**, and measurements run at -12 dBFS or less.
- **A protection that is no longer stated counts as lost.** Leaving a field out does not get around a check.
- **Always keep a way back.** Every plan starts with a snapshot of the current profile.

## Functions

| Function | Answers |
|---|---|
| `diff_audio_profiles` | What changes, and whether a protection is lost |
| `plan_safe_migration` | The ordered steps for the change, or a refusal |
| `audit_profile_diff` | Whether a result of the first two is genuine and unchanged |

Each takes one dict. The first two take the same input and refuse bad input with a `ProfileDiffAdvisorError`; the
[audit](#audit) never raises.

## Command

| Command | Function | Reads |
|---|---|---|
| `garage-audio profile-diff diff` | `diff_audio_profiles` | An object with `before` and `after` |
| `garage-audio profile-diff plan` | `plan_safe_migration` | The same |
| `garage-audio profile-diff audit` | `audit_profile_diff` | An object with `inputs` and `result` |

Each takes a JSON file, or `-` for standard input, and `--json` prints the whole result:

```sh
echo '{"before": {"limiter_ceiling_dbfs": -3}, "after": {"limiter_ceiling_dbfs": -4}}' | garage-audio profile-diff diff -
```

The exit status is 0 for the status `pass` or `warn`, 1 for `fail`, a blocked plan or a file that cannot be read, and 2 for a
usage error or a refused value.

An agent on the Garage Audio MCP server calls the same functions through `garage_operation`, as the read-only operations
`profile_diff.diff`, `profile_diff.migration_plan` and `profile_diff.audit`
([API contract](../API_CONTRACT.md#profile-diff-operations)).

## Ops MCP tools

| Tool | Function | Takes |
|---|---|---|
| `profile_diff_compare` | `diff_audio_profiles` | The [input](#input) below |
| `profile_diff_migration_plan` | `plan_safe_migration` | The same |
| `profile_diff_audit` | `audit_profile_diff` | `plan`: a result of the other two |

All three only read ([arguments](guides/mcp.md#maintenance-cables-and-profile-comparison)). `safe` is `false` if a protection is
lost or the change is blocked. For an audit it is `true` only if the result is genuine and the change in it is safe too.

## Input

| Field | Limits |
|---|---|
| `before`, the profile in use | A [profile](#profile); required |
| `after`, the new profile | A [profile](#profile) with at least one value; required |
| `max_safe_ceiling_dbfs`, the highest limiter ceiling you allow | -120 to 0 dBFS |
| `notes` | Text of 1 to 500 characters |

`None` (`null`) stands for a value that is not given. NaN, an infinity, `true` or a text in place of a number, a number outside
the limits and an unknown field are refused, and so is an input with more than 1000 values.

### Profile

Every field is optional, but state all you know: a check can only judge what is there.

| Field | Limits |
|---|---|
| `name` | Text of 1 to 64 characters |
| `topology` | `2.0`, `2.1` or `biamp`, as a text |
| `limiter_ceiling_dbfs` | -200 to 200 dBFS |
| `tweeter_highpass_hz` | -100000 to 100000 Hz; 0 or less means off |
| `tweeter_highpass_slope_db_per_oct` | -1000 to 1000 dB/oct |
| `sub_ported` | `true` or `false` |
| `subsonic_highpass_hz` | -100000 to 100000 Hz; 0 or less means off |
| `port_tuning_hz` | 5 to 200 Hz |
| `peq_bands` | A list of at most 32 bands |
| `delays_ms` | An object of at most 16 channel names, each with -10000 to 10000 ms |
| `playback_cap_minutes` | -1000000 to 1000000 minutes |
| `measurement_ceiling_dbfs` | -200 to 200 dBFS |
| `target_curve_tilt_db_per_oct` | -24 to 24 dB/oct |
| `driver_notes`, `room_notes` | Text of 1 to 500 characters |

These limits are wide on purpose. A dangerous value such as a negative delay is not refused as bad input; it is reported as a
failed [check](#safety-checks).

Each band has all three of these:

| Field | Limits |
|---|---|
| `freq_hz` | 5 to 40000 Hz |
| `gain_db` | -60 to 60 dB |
| `q` | 0.05 to 100 |

Names and notes are compared, but they never change a check.

## Deltas

`deltas` has one entry per field, and `changed_fields` lists those that differ. An entry has `before`, `after`, `change` and
`delta`:

- `change` is `added`, `removed`, `modified` or `unchanged`.
- `delta` is after minus before. It is `null` if one side is missing or the value is not a number.
- `delta_octaves` stands beside it for `tweeter_highpass_hz` and `subsonic_highpass_hz`. Minus one is half the frequency.

`deltas.delays_ms` has one such entry per channel.

`deltas.peq_bands` compares the EQ. Bands within 1 % in frequency are the same band; the closest are paired first.

| Field | Meaning |
|---|---|
| `bands` | The pairs, each with its `change` and the differences in frequency, gain and Q |
| `counts` | How many bands are added, removed, modified and unchanged |
| `net_worst_case_gain_delta_db`, `net_worst_case_at_hz` | The most by which the whole new curve is above the old one, and where |
| `highest_band_gain_after_db` | The highest gain of a single new band |
| `highest_response_after_db`, `highest_response_after_at_hz` | The highest point of the whole new curve, and where |

The net gain matters because taking away a cut also makes the system louder, although no band is a boost. That passes the
checks, but above 3 dB the advisor recommends to start at a low volume.

## Safety checks

A value exactly on a limit passes.

| Check | Warning | Fail |
|---|---|---|
| `topology_change` | The topology changes | None |
| `tweeter_hpf_regression` | Lowered by up to 1/3 octave | Missing, off, below 800 Hz, or lowered by more than 1/3 octave |
| `tweeter_hpf_slope` | Lowered, no longer stated, or below 12 dB/oct as before | Off, or lowered to less than 12 dB/oct |
| `subsonic_hpf_regression` | Port tuning unknown or lowered, it is unclear whether the sub is ported, or the sub is gone with a change from `2.1` to `2.0` | Ported sub without the filter, or with one below 0.65 times the tuning |
| `positive_peq_boost` | None | Any band above 0 dB |
| `limiter_headroom_regression` | Raised at all, or not stated although `max_safe_ceiling_dbfs` is given | Above 0 dBFS or `max_safe_ceiling_dbfs`, or no longer stated |
| `play_cap_violation` | No longer stated | 0 or less, or above 240 minutes |
| `measurement_ceiling_violation` | No longer stated | Above -12 dBFS |
| `negative_delay` | None | Any delay below 0 ms |

The tweeter checks apply to a biamp, and wherever a tweeter high-pass was in use. The sub counts as ported if either profile
says so or gives a port tuning, unless the new profile states `"sub_ported": false`; then there is a warning to look at the box.
If the new profile leaves out the port tuning, the old one is used.

The topology `2.0` alone does not mean that there is no sub to protect. If the old profile states a ported sub, a port tuning or
a subsonic high-pass and the new one leaves all of it out, only a change from `2.1` to `2.0` counts as taking the sub away, and
that is a warning. With any other old topology the protection counts as lost.

## Verdicts

| `status` | `migration_verdict` | `verdict` of a plan | Meaning |
|---|---|---|---|
| `pass` | `safe_upgrade` | `pass` | No protection is weakened |
| `warn` | `review_changes` | `review` | A person has to look at the warnings first |
| `fail` | `safety_regression_blocked` | `fail` | Do not use the new profile |

`ok` is `false` only for `fail`. `blocking_regressions` then lists each failure with its `check`, `message` and `fix`.

## Migration plan

If a check fails, `plan_safe_migration` refuses: `blocked` is `true` and `steps` is empty. Otherwise there are always these seven
steps. Each has `required`, which says whether this change needs it, and `why`.

| Step | Action |
|---|---|
| `snapshot` | Export the current profile and read it back |
| `mute` | Mute the outputs or turn the amplifiers down |
| `apply` | Make the changes one by one, in the order of `changes` |
| `validate` | Run the [DSP linter](dsp-linter.md) and the profile validation |
| `measure` | Verify with a measurement at a low level, -12 dBFS or less |
| `listen` | Listen at a low volume first, one channel at a time |
| `keep_rollback` | Keep the snapshot until the new profile is verified |

`changes` puts protection first: a lower limiter ceiling, then the high-passes, the caps, the topology, the EQ, the delays and
the tilt. A raised limiter ceiling comes last. The steps are a checklist for a person; nothing carries them out.

## Examples

Each example has the input and the parts of the result that matter.

### Safe upgrade with a deeper cut

A room mode at 48 Hz gets a deeper cut and the limiter goes down by 1 dB. `diff_audio_profiles`:

<!-- example: diff_audio_profiles -->
```json
{
  "before": {
    "name": "garage v1", "topology": "biamp", "limiter_ceiling_dbfs": -3,
    "tweeter_highpass_hz": 2500, "tweeter_highpass_slope_db_per_oct": 24,
    "sub_ported": true, "port_tuning_hz": 30, "subsonic_highpass_hz": 25,
    "peq_bands": [{"freq_hz": 48, "gain_db": -4, "q": 5}],
    "delays_ms": {"left": 0, "right": 0.5}, "playback_cap_minutes": 240, "measurement_ceiling_dbfs": -12
  },
  "after": {
    "name": "garage v2", "topology": "biamp", "limiter_ceiling_dbfs": -4,
    "tweeter_highpass_hz": 2500, "tweeter_highpass_slope_db_per_oct": 24,
    "sub_ported": true, "port_tuning_hz": 30, "subsonic_highpass_hz": 25,
    "peq_bands": [{"freq_hz": 48, "gain_db": -6, "q": 5}],
    "delays_ms": {"left": 0, "right": 0.5}, "playback_cap_minutes": 240, "measurement_ceiling_dbfs": -12
  }
}
```

```json
{
  "applied": false,
  "live_sound_changed": false,
  "ok": true,
  "status": "pass",
  "migration_verdict": "safe_upgrade",
  "changed_fields": ["limiter_ceiling_dbfs", "name", "peq_bands"],
  "deltas": {
    "limiter_ceiling_dbfs": {"before": -3, "after": -4, "delta": -1, "change": "modified"},
    "peq_bands": {"counts": {"added": 0, "removed": 0, "modified": 1, "unchanged": 0}, "highest_band_gain_after_db": -6}
  },
  "blocking_regressions": []
}
```

### The plan for a small change

`plan_safe_migration`:

<!-- example: plan_safe_migration -->
```json
{
  "before": {"limiter_ceiling_dbfs": -3, "peq_bands": [{"freq_hz": 48, "gain_db": -4, "q": 5}]},
  "after": {"limiter_ceiling_dbfs": -4, "peq_bands": [{"freq_hz": 48, "gain_db": -6, "q": 5}]}
}
```

```json
{
  "verdict": "pass",
  "blocked": false,
  "requires_rollback_snapshot": true,
  "steps": [
    {"step": 1, "id": "snapshot", "required": true},
    {"step": 2, "id": "mute", "required": false},
    {"step": 3, "id": "apply", "required": true,
     "changes": [{"order": 1, "field": "limiter_ceiling_dbfs"}, {"order": 2, "field": "peq_bands"}]},
    {"step": 4, "id": "validate", "required": true},
    {"step": 5, "id": "measure", "required": true},
    {"step": 6, "id": "listen", "required": true},
    {"step": 7, "id": "keep_rollback", "required": true}
  ]
}
```

### Blocked: a lowered tweeter high-pass

Someone wants more from the tweeter and moves its high-pass down by an octave:

<!-- example: plan_safe_migration -->
```json
{
  "before": {"topology": "biamp", "tweeter_highpass_hz": 2500, "tweeter_highpass_slope_db_per_oct": 24},
  "after": {"topology": "biamp", "tweeter_highpass_hz": 1250, "tweeter_highpass_slope_db_per_oct": 24}
}
```

```json
{
  "ok": false,
  "status": "fail",
  "verdict": "fail",
  "blocked": true,
  "migration_verdict": "safety_regression_blocked",
  "blocking_regressions": [
    {
      "check": "tweeter_hpf_regression",
      "message": "The tweeter high-pass goes down from 2500 to 1250 Hz, by 1.00 octaves, more than the 1/3 octave allowed.",
      "fix": "Keep the tweeter high-pass on, at 800 Hz or more and not lower than before."
    }
  ],
  "steps": []
}
```

1250 Hz is above the floor of 800 Hz, but the tweeter would get far more bass than it was set up for.

### Blocked: a bass boost

<!-- example: diff_audio_profiles -->
```json
{
  "before": {"topology": "2.1", "peq_bands": []},
  "after": {"topology": "2.1", "peq_bands": [{"freq_hz": 40, "gain_db": 6, "q": 1}]}
}
```

```json
{
  "status": "fail",
  "migration_verdict": "safety_regression_blocked",
  "deltas": {"peq_bands": {"net_worst_case_gain_delta_db": 6, "net_worst_case_at_hz": 40}},
  "violations": ["The EQ has a boost: +6 dB at 40 Hz."]
}
```

Cut the frequencies that are too loud instead.

### Review: a raised limiter

<!-- example: plan_safe_migration -->
```json
{
  "before": {"limiter_ceiling_dbfs": -6},
  "after": {"limiter_ceiling_dbfs": -4},
  "max_safe_ceiling_dbfs": -3
}
```

```json
{
  "status": "warn",
  "verdict": "review",
  "blocked": false,
  "migration_verdict": "review_changes",
  "warnings": ["The limiter ceiling goes up by 2 dB."]
}
```

The new ceiling is within the limit, but the speakers get more power. See the [limiter advisor](limiter-advisor.md).

## Audit

`audit_profile_diff` takes the inputs and the result, and works everything out again. The result may have gone through JSON:

```python
from garage_audio import profile_diff_advisor

inputs = {'before': {'limiter_ceiling_dbfs': -3}, 'after': {'limiter_ceiling_dbfs': -4}}
result = profile_diff_advisor.diff_audio_profiles(inputs)
audit = profile_diff_advisor.audit_profile_diff({'inputs': inputs, 'result': result})
```

| Check | Fails if |
|---|---|
| `structure` | Something is unreadable, too large, NaN or an infinity, or a field is missing, unknown or belongs to other inputs |
| `read_only` | `applied` or `live_sound_changed` is missing, or is anything but `false` at any depth |
| `figures` | A delta or `changed_fields` is not what the inputs give |
| `safety_verdict` | A verdict, check, step or advice differs, or a risk is hidden |
| `safe_text` | A text tells to boost, to raise the limiter, to remove a high-pass or to skip a check |

A failed check makes `ok` `false`. What could not be checked is `skipped`. `safe_text` searches for words and is strict: a note
that says "do not raise the limiter" is found too, and an unusual wording can be missed.

**`ok` means that the result is genuine, not that the change is safe.** An honest result that blocks the change passes the audit
with warnings. Look at `recomputed_status` and `recomputed_migration_verdict` for the change itself.

## Errors

`ProfileDiffAdvisorError` is a `ValueError` with a `code`: `missing_field`, `unknown_field`, `too_large` or `invalid_argument`.
`error_payload` turns it into a dict with `code` and `message`.

## Limitations

- **Garbage in, garbage out.** Nothing is read from the hardware, and the advisor cannot tell whether a profile is what is
  really loaded.
- **What neither profile states is not checked.** A missing limiter in both profiles passes unless you give
  `max_safe_ceiling_dbfs`.
- **The limits are general.** Your tweeter may need a much higher high-pass than 800 Hz. Its data sheet decides; see the
  [crossover advisor](crossover-advisor.md).
- **It compares with `before` only.** Several small steps down can add up. Compare with the original profile as well.
- **The EQ curve is that of analog filters.** Close to half the sample rate a digital filter differs a little.
