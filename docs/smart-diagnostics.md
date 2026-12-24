# Smart diagnostics

Two tools answer "there is no sound" in one call. The rules are in
`garage_audio/smart_diagnostics.py`; `garage_audio/control_schema.py` declares the tools.

| Tool | Access | Arguments | What it does |
| --- | --- | --- | --- |
| `diagnostics_analyze` | read | `include_logs` (default true) | Reads every layer and names the one that fails. Changes nothing. |
| `diagnostics_remediate` | control | `dry_run` (default false) | Diagnoses, applies only the safe fixes, then diagnoses again. |

```python
from garage_audio.control_bridge import ControlBridge
bridge = ControlBridge(execute)   # execute(operation, arguments): the dashboard operations
bridge.call('diagnostics_analyze')
bridge.call('diagnostics_remediate', {'dry_run': True})
```

The tools are in `capability_registry.REGISTRY` too, so whatever is generated from it (the dashboard
operations, the on-platform agent's tool list and the [MCP tool list](guides/mcp.md#tools)) offers them.
The ops MCP server has both as well ([differences by mode](guides/mcp.md#diagnostics-and-discovery)).

## What is read

The device worker status, the sound configuration, the Music Assistant player and queue, the ALSA
cards, the receiver readings, the measurement state and the recovery state. Host logs are read only
where the host service is available. A reading that fails is listed in `unavailable_readings`, and
the diagnosis uses the rest. Log lines only support a cause that the readings show. They are
searched for known fault codes and never quoted.

## Output

```json
{
  "healthy": false,
  "severity": "blocked",
  "root_cause": "muted_or_zero_volume",
  "summary": "The player is muted or its volume is zero.",
  "root_causes": [{"code": "muted_or_zero_volume", "severity": "blocked", "summary": "..."}],
  "evidence": ["The player is muted.", "The highest output peak is -12 dBFS."],
  "recommended_actions": [
    {"tool": "audio_mute_set", "arguments": {"muted": false},
     "reason": "Unmute; the volume stays as it is", "auto_safe": true}
  ],
  "facts": {"worker_state": "playing", "volume_level": 30, "muted": true},
  "unavailable_readings": {}
}
```

`facts` is shortened here. `root_causes` lists everything found, the primary cause first: `blocked`
before `degraded` before `ok`, and within one severity the lower layer first.

`diagnostics_remediate` returns compact `before` and `after` diagnoses, `actions_taken` with each
result, `actions_skipped` with the reason, `remaining_actions` and `resolved`. A queued recovery
takes longer than the call, so run `diagnostics_analyze` again after it. `resolved` describes the
readings. It does not prove that sound is audible.

## Root causes

| Code | Meaning |
| --- | --- |
| `worker_unreachable` | The audio worker does not answer |
| `worker_standby` | The worker has no authority to play |
| `guardian_fault` | The safety guardian is not running |
| `network_unavailable` | The worker's network is not admitted, or the stack waits for DHCP |
| `dac_missing` | The audio interface is missing, off or a different one |
| `policy_stale` | The device or tuning policy changed or is unusable |
| `layout_unconfigured` | The speaker layout does not match the device policy |
| `capture_connect_failed` | The capture could not connect to the receiver |
| `owned_child_exited` | A capture or DSP process stopped unexpectedly. Right after every Play, see [troubleshooting](guides/troubleshooting.md#sound-stops-as-soon-as-playback-starts) |
| `output_fault` | Another worker fault halted the output |
| `measurement_preempting` | A measurement holds the output; `blocked` only when music should be playing |
| `receiver_inactive` | The receiver is not active or not signed in |
| `muted_or_zero_volume` | Muted, or volume 0 |
| `stream_not_reaching_worker` | Music Assistant plays, but the worker got no Play |
| `silent_signal`, `signal_unverified` | Playing, with a silent signal or without a fresh level |
| `music_assistant_unavailable` | Music Assistant or its player cannot be reached |
| `trial_unconfirmed` | A configuration change is still on trial |
| `healthy_playing`, `playback_paused`, `idle_waiting_for_play` | Not faults |

## Safe fixes

An action runs by itself only if it is marked `auto_safe`, is in this table with exactly these
arguments, and the readings support it. Each runs at most once per call, through the normal tool
with its own checks and audit line.

| Fix | Runs only when |
| --- | --- |
| `audio_mute_set` with `muted: false` | The player is muted and its volume is 1 to 100. The volume is not changed. |
| `measurement_abort` | A measurement holds the output while Music Assistant reports playback |
| `dsp_revert` | A trial expired or its audio processing failed, and the worker is off. It returns to the configuration accepted before the trial. |
| `recovery_run` without `force` | The guardian or network failed, the worker is off and the recovery state is `ready`. The tool's rate limit and refusals apply. |

Everything else is only recommended, including pressing Play and choosing a volume.

## Limits stay as they are

No fix sets a volume, starts playback, or edits EQ, crossover, protection or a limit. The worker
still enforces the protection limiter and the 4-hour play cap. Unmuting while a stream is running
does make sound at the volume already set, so use `dry_run` first if that could be a surprise.
