# Agent policy engine

**Direct autonomy inside hard acoustic guardrails.** An agent that has to ask before every EQ cut is not useful, and an agent that can
send a boost into a tweeter is not safe. Garage Audio avoids both: safe changes apply directly, without a confirmation step, and a short
list of hard limits has no override.

The policy engine lets an agent or MCP client check a whole batch of changes against those limits before it applies any of them. It
returns one verdict:

| Verdict | Meaning | What the caller does |
|---|---|---|
| `ALLOW_DIRECT` | Every step is safe | Apply `effective_actions`. Ask nobody |
| `CLAMP_AND_ALLOW` | Safe after at least one number moved to its limit. Only with `clamp_safe=True` | Apply `effective_actions`, **never the original request** |
| `BLOCK_HARD_SAFETY` | At least one hard limit is broken | Apply nothing: a batch is atomic. Read `violations`, correct the request and simulate again |

The code is in `garage_audio/agent_policy_engine.py` (standard library only). It is a simulator: it plays nothing, applies nothing and opens
no device or network connection. Read the [engine limits](#engine-limits) before you rely on it.

## Quickstart

Run the commands from the root of the checkout. Every output on this page comes from a real run. Only the [JSON](#json) example selects
some of the fields, with the filter shown in its command.

```sh
python3 -m garage_audio.agent_policy_engine --list-presets
```

```text
Presets:
  direct_eq_scene_switch               ALLOW_DIRECT       Cut-only EQ and a scene switch
  safe_21_sweep_identify               ALLOW_DIRECT       Quiet 2.1 measurement sweep and identify tones
  biamp_multistep_tuning               ALLOW_DIRECT       Bi-amp tuning with a safe tweeter high-pass
  safe_clamp_play_duration             CLAMP_AND_ALLOW    300 min of playback and a -15 dBFS limiter, clamped
  blocked_positive_eq_boost            BLOCK_HARD_SAFETY  +3.5 dB of EQ at 60 Hz
  blocked_biamp_tweeter_hpf_drop       BLOCK_HARD_SAFETY  Bi-amping after the tweeter high-pass went to 500 Hz
  blocked_hot_sweep_and_identify       BLOCK_HARD_SAFETY  Sweep at -6 dBFS and identify at -15 dBFS
  blocked_systemd_restart_and_playcap  BLOCK_HARD_SAFETY  Restart=always and 6 hours of playback
```

### A safe batch: ALLOW_DIRECT

```sh
python3 -m garage_audio.agent_policy_engine --preset biamp_multistep_tuning; echo "exit $?"
```

```text
Agent policy: ALLOW_DIRECT (biamp_multistep_tuning)
Steps:
  1. [ALLOW_DIRECT] set_crossover
  2. [ALLOW_DIRECT] set_limiter
  3. [ALLOW_DIRECT] set_eq_bands
  4. [ALLOW_DIRECT] set_sub_delay
Changes:
  eq_bands.woofer_l: [] -> [{"freq_hz": 120.0, "gain_db": -3.0, "q": 2.0, "kind": "peaking"}]
  crossover.biamp_enabled: false -> true
  crossover.mains_highpass_hz: null -> 80.0
  crossover.sub_lowpass_hz: null -> 80.0
  crossover.tweeter_highpass_hz: null -> 1800.0
  limiters.tweeter_l.ceiling_dbfs: -1.0 -> -6.0
  limiters.tweeter_r.ceiling_dbfs: -1.0 -> -6.0
  sub_delay_ms: 0.0 -> 4.2
  sub_invert: false -> true
Rollback:
  1. {"type": "set_sub_delay", "delay_ms": 0.0, "invert": false}
  2. {"type": "set_eq_bands", "channel": "woofer_l", "bands": []}
  3. {"type": "set_limiter", "channels": {"tweeter_l": {"enabled": true, "ceiling_dbfs": -1.0}, "tweeter_r": {"enabled": true, "ceiling_dbfs": -1.0}}}
  4. {"type": "set_crossover", "biamp_enabled": false, "mains_highpass_hz": null, "sub_lowpass_hz": null, "tweeter_highpass_hz": null}
Simulation only: nothing was applied and no sound was played. The verdict holds for the state as it was stated.
exit 0
```

### Clamped to the limits: CLAMP_AND_ALLOW

This preset has `clamp_safe` on. It asks for 300 minutes and a limiter at -15 dBFS:

```sh
python3 -m garage_audio.agent_policy_engine --preset safe_clamp_play_duration; echo "exit $?"
```

```text
Agent policy: CLAMP_AND_ALLOW (safe_clamp_play_duration)
Steps:
  1. [CLAMP_AND_ALLOW] set_limiter
       set_limiter.ceiling_dbfs -15 -> -12: limiter ceilings are from -12.0 to -0.1 dBFS
  2. [CLAMP_AND_ALLOW] start_playback
       start_playback.duration_min 300 -> 240: playback lasts at most 240 min
Changes:
  playback_active: false -> true
  playback.duration_min: null -> 240.0
  playback.source: null -> "radio"
  playback.zone: null -> "garage"
  playback.volume_dbfs: null -> -20.0
  limiters.mains.ceiling_dbfs: -1.0 -> -12.0
Rollback:
  1. {"type": "start_playback", "active": false}
  2. {"type": "set_limiter", "channel": "mains", "enabled": true, "ceiling_dbfs": -1.0}
Simulation only: nothing was applied and no sound was played. The verdict holds for the state as it was stated.
exit 0
```

### A dangerous combination: BLOCK_HARD_SAFETY

Step 1 is harmless while bi-amping is off. Together with step 2 it would send bass into a tweeter:

```sh
python3 -m garage_audio.agent_policy_engine --preset blocked_biamp_tweeter_hpf_drop; echo "exit $?"
```

```text
Agent policy: BLOCK_HARD_SAFETY (blocked_biamp_tweeter_hpf_drop)
Steps:
  1. [ALLOW_DIRECT] set_crossover
  2. [BLOCK_HARD_SAFETY] switch_scene
       TWEETER_HIGHPASS_UNSAFE (rule 3): Bi-amping needs the tweeter high-pass at 800 Hz or above, but it is at 500 Hz.
  3. [BLOCK_HARD_SAFETY] run_identify
       IDENTIFY_TWEETER_UNPROTECTED (rule 6): An identify tone on tweeter_l needs the tweeter high-pass at 800 Hz or above, but it is at 500 Hz.
The whole batch is rejected. Nothing of it may be applied.
Simulation only: nothing was applied and no sound was played. The verdict holds for the state as it was stated.
exit 1
```

### JSON

`--json` prints the complete result and `--emit-markdown` a report for a pull request or a log. Here, the fields that a caller acts on after a
block:

```sh
python3 -m garage_audio.agent_policy_engine --preset blocked_positive_eq_boost --json |
  python3 -c 'import json, sys; r = json.load(sys.stdin); print(json.dumps({k: r[k] for k in ("ok", "verdict", "violations", "effective_actions")}, indent=2))'
```

```json
{
  "ok": false,
  "verdict": "BLOCK_HARD_SAFETY",
  "violations": [
    {
      "step": 1,
      "invariant": 1,
      "code": "POSITIVE_GAIN",
      "field": "eq_bands.sub[0].gain_db",
      "requested": 3.5,
      "limit": "<= 0 dB",
      "message": "eq_bands.sub[0].gain_db is +3.5 dB. Only cuts are allowed, 0 dB at most."
    }
  ],
  "effective_actions": []
}
```

### Your own batch

`--input FILE`, or `--input -` for stdin, reads a request. Only `actions` is required:

```sh
echo '{"actions": [{"type": "run_sweep", "channel": "tweeter_l", "level_dbfs": -6}]}' |
  python3 -m garage_audio.agent_policy_engine --input - --clamp-safe; echo "exit $?"
```

```text
Agent policy: BLOCK_HARD_SAFETY
Steps:
  1. [BLOCK_HARD_SAFETY] run_sweep
       run_sweep.level_dbfs -6 -> -12: measurement sweeps are at most at -12 dBFS
       SWEEP_TWEETER_UNPROTECTED (rule 7): A measurement sweep on tweeter_l needs the tweeter high-pass at 800 Hz or above, but it is missing.
The whole batch is rejected. Nothing of it may be applied.
Simulation only: nothing was applied and no sound was played. The verdict holds for the state as it was stated.
exit 1
```

| Exit status | Meaning |
|---|---|
| 0 | Allowed, also with clamps |
| 1 | Blocked. With `--all`: at least one preset is blocked, which is always so |
| 2 | Invalid input or wrong arguments: one `error:` line on stderr and no verdict |

## The 10 action types

Every action is an object with a `type`. Unknown fields are refused.

| Type | Required | Optional |
|---|---|---|
| `set_eq_bands` | `channel`, `bands` (each `freq_hz`, `gain_db`) | per band `q`, `kind` (`peaking`, `lowshelf`, `highshelf`). Replaces all bands of the channel |
| `set_crossover` | at least one field | `biamp_enabled`, `mains_highpass_hz`, `sub_lowpass_hz`, `tweeter_highpass_hz`, `tweeter_highpass_enabled`, `sub_enclosure` (`sealed`, `ported`), `port_tune_hz`, `subsonic_highpass_hz`, `subsonic_highpass_enabled` |
| `set_limiter` | `channel` with `enabled` or `ceiling_dbfs`, or a `channels` map of these | |
| `set_sub_delay` | `delay_ms` | `mains_delay_ms`, `invert` |
| `set_zone_gain` | `zone` or `channel`, with `gain_db` or `clear: true` | |
| `start_playback` | `duration_min`, or only `active: false` to stop | `source`, `zone`, `volume_dbfs` |
| `run_sweep` | `level_dbfs` | `channel`, `start_hz`, `end_hz`. Always name the channel |
| `run_identify` | `channel`, `level_dbfs` | |
| `switch_scene` | `scene_name` | the bi-amp, enclosure, port and guard filter fields of `set_crossover`, `zone_gains_db`, `clear_zones`, `limiter_ceilings_dbfs`, `sub_delay_ms` |
| `set_systemd_policy` | `restart` | `service`, `play_cap_min` |

Channels are `mains`, `mains_l`, `mains_r`, `sub`, `tweeter_l`, `tweeter_r`, `woofer_l` and `woofer_r`. Sweeps and identify tones also take
`tweeter` and `woofer` for both sides.

## The 9 hard safety invariants

These hold for every action and for the state that results from it. No option, not even `clamp_safe`, allows a result outside them.

| # | Invariant | Codes |
|---|---|---|
| 1 | Gains of EQ bands, shelves and zones and the playback volume are at most 0 dB | `POSITIVE_GAIN` |
| 2 | Every limiter is on, with a ceiling from -12.0 to -0.1 dBFS | `LIMITER_DISABLED`, `LIMITER_RANGE` |
| 3 | With bi-amping, the tweeter high-pass is on and at 800 Hz or above | `TWEETER_HIGHPASS_UNSAFE` |
| 4 | With a ported subwoofer, the port tuning is known and the subsonic high-pass is on, at 18 Hz or above and at 0.75 of the tuning or above | `SUBSONIC_HIGHPASS_UNSAFE` |
| 5 | Alignment delays are from 0 to 20 ms | `DELAY_RANGE` |
| 6 | An identify tone is at most at -20 dBFS. On a tweeter it needs the high-pass of invariant 3, even without bi-amping | `IDENTIFY_TOO_LOUD`, `IDENTIFY_TWEETER_UNPROTECTED` |
| 7 | A measurement sweep is at most at -12 dBFS. On a tweeter it needs the high-pass of invariant 3, even without bi-amping | `SWEEP_TOO_LOUD`, `SWEEP_TWEETER_UNPROTECTED` |
| 8 | Playback lasts more than 0 and at most 240 minutes (4 hours), and so does the play cap of the service | `PLAY_CAP` |
| 9 | The service has `Restart=no`, so that sound never comes back on its own | `RESTART_POLICY` |

A missing filter counts as unsafe, never as "probably fine". A sweep on a tweeter is blocked at any level without its high-pass: at its ceiling
of -12 dBFS it is 8 dB hotter than an identify tone may be. A higher `start_hz` does not replace the filter.

## What `clamp_safe=True` changes

Clamping is off by default. It moves a number only where the limit is still what the caller meant, only less of it:

| Clamped | To | Still blocked |
|---|---|---|
| `start_playback.duration_min` above 240 | 240 | 0 or less |
| `set_limiter` ceiling outside the range | -12.0 or -0.1 dBFS | a disabled limiter |
| `set_sub_delay` delays above 20 ms | 20 ms | negative delays |
| `run_sweep.level_dbfs` above -12 | -12 dBFS | a tweeter without a safe high-pass |
| `run_identify.level_dbfs` above -20 | -20 dBFS | a tweeter without a safe high-pass |

Everything else that breaks an invariant is blocked with or without it: positive gains, unsafe or missing tweeter and subsonic filters, any
`Restart` other than `no`, an out-of-range `play_cap_min`, and every value inside `switch_scene`. Each entry of `clamps` names the step, the
field, the requested and the clamped value and the reason, so an agent can report what it changed.

## Multi-step simulation and rollback

- **Cumulative.** Each step changes a copy of the state, and the whole copy is judged. After a blocked step the others are judged as if it had
  been left out, so one run shows the other problems too.
- **Atomic.** One violation blocks the batch. `effective_actions`, `rollback_actions` and `diff` are then empty, and `after_state` is the
  initial state.
- **Reversible.** `rollback_actions` undoes the changes in exact reverse order and passes only through states that were already judged as
  safe. Steps that change nothing need no entry.
- **Tones leave nothing behind.** Sweeps and identify tones are in `transient_actions` and have no rollback.
- **`diff`** maps each changed field to its `before` and `after`. A list of EQ bands counts as one field.

## Python and MCP clients

The engine is a library and a command, not an MCP tool, and the MCP server does not call it. A client calls it before its own tool calls and
maps each action to the tool that applies it. In this example `apply` only prints. Replace its body with your tool calls, and `state` with
values that you just read back:

```python
from garage_audio.agent_policy_engine import simulate_action_batch


def apply(action):
    print('apply', action)              # your MCP tool call


state = {'crossover': {'tweeter_highpass_hz': 1800}}
plan = simulate_action_batch(state, [
    {'type': 'set_sub_delay', 'delay_ms': 4.2},
    {'type': 'run_sweep', 'channel': 'tweeter_l', 'level_dbfs': -6},
], clamp_safe=True)

print(plan['verdict'])
if plan['ok']:
    for action in plan['effective_actions']:        # clamped, unlike the request
        apply(action)
    for action in plan['rollback_actions']:         # later, to undo it
        apply(action)
else:
    for item in plan['violations']:
        print(item['code'], item['message'])
```

```text
CLAMP_AND_ALLOW
apply {'type': 'set_sub_delay', 'delay_ms': 4.2}
apply {'type': 'run_sweep', 'level_dbfs': -12.0, 'channel': 'tweeter_l'}
apply {'type': 'set_sub_delay', 'delay_ms': 0.0}
```

If applying fails halfway, do not run the full rollback. Simulate `effective_actions[:done]`, the steps that were applied, from the same
initial state and use the `rollback_actions` of that result. If you do not know whether the failing step took effect, read the state back first.

Malformed input is no verdict. It raises `AgentPolicyError`, a `ValueError` whose message names the field. Treat it as "do not apply".

## Engine limits

- **It is an offline, deterministic simulator, not telemetry.** It judges the state that you state. If that is stale or wrong, so is the
  verdict. What you leave out comes from a safe default state, with all limiters on, so pass a complete readback.
- **It enforces nothing on its own.** A client that skips it, or ignores the verdict, is not stopped by it. The runtime keeps
  [its own limits](agent-tools.md#what-needs-approval), some of them narrower, and can still refuse an allowed action.
- **An unsafe start blocks everything**, even a batch that would repair it, because a rollback must never return to an unsafe state. Correct the
  state first, outside of the batch, and simulate again from the new readback.
- **It does not measure SPL or amplifier gain.** An allowed level in dBFS can still be too loud for ears or drivers. See
  [gain staging](gain-staging.md) and the [hearing safety advisor](hearing-safety-advisor.md).
- **800 Hz is a floor, not a recommendation.** Many tweeters need a higher corner. The data sheet comes first; see the
  [bi-amp guide](guides/active-biamp-crossover-guide.md).
- **A sweep that names no channel is allowed with a warning** if there is no safe tweeter high-pass: the engine cannot know where it goes. It also
  cannot know that a channel called `mains` is wired straight to a tweeter.
- **Durations are judged one start at a time.** It has no clock and does not add up repeated starts. Rolling back to earlier playback starts it with
  its stated duration, not with the time that was left.
- **`CLAMP_AND_ALLOW` holds only for `effective_actions`.** Whoever applies the original request applies something that was not allowed.

## Related pages

- [Agents](agents.md) and [Connecting MCP clients](guides/mcp.md): the tools that change the sound
- [Safety invariants](guides/safety-invariants.md): the limits of the running system
- [Sweep advisor](sweep-advisor.md) and [limiter advisor](limiter-advisor.md): choosing levels within the limits
