# Agent tools

`garage_audio/capability_registry.py` declares every tool an agent can use. The MCP
descriptors, the OpenAI and Anthropic function schemas, the system prompt summary and the
dashboard operations are generated from it. `garage_audio/control_bridge.py` runs them.

```python
from garage_audio.capability_registry import REGISTRY
REGISTRY.mcp_tools()          # external MCP clients: every tool
REGISTRY.openai_tools()       # on-platform agent: every tool except agent_ask
REGISTRY.anthropic_tools()
REGISTRY.prompt_summary()
application.control.call('audio_volume_set', {'level': 30})   # {ok, result, error}
```

## Setup

| Setting | Meaning |
| --- | --- |
| `GARAGE_MA_URL` | Music Assistant URL. Falls back to `MA_URL`, then `http://music-assistant:8095`. |
| `GARAGE_MA_TOKEN_FILE` | Private token file (mode 600). Compose uses `/auth/ma-token`. Falls back to `MA_TOKEN_FILE`. |
| `GARAGE_MA_TOKEN` | The token itself. Prefer the file. |
| `GARAGE_MA_PLAYER_ID` | The player that feeds the speakers. Tools cannot choose another one. |
| `GARAGE_RECOVERY_STATUS_ROOT` | Optional read-only mount of the recovery status directory. |

Until the token and player are set, playback tools answer `ma_not_configured` and say what to
do. `playback_stop` works without Music Assistant. `ma_enrollment_status` lists the players.

## What needs approval

Nothing: no root record and no confirmation step. These limits stay, and a value outside them
is refused, not clamped:

| Limit | Value |
| --- | --- |
| Volume | 0 to 100 |
| Sub trim | -12 to 0 dB (the device graph is cut-only) |
| Crossover | 40 to 160 Hz; split sub low-pass up to 200 Hz |
| EQ | Gain -12 to 0 dB, Q 0.5 to 10, 20 to 1000 Hz (sub to 300 Hz), 6 filters per channel |
| Measurement level | -60 to -12 dBFS; an owner policy can lower it |
| Playback | Stops after 4 hours; no tool can extend it |

The device worker enforces the EQ, measurement and playback limits itself and keeps the
protection limiter on. The owner can switch direct changes off with `hardware_apply: false` or
`measurement: false` in the tuning policy file. With no policy file they are allowed. The shipped
`config/audio-tuning.example.json` has both set to false.

A DSP change stops playback and takes effect at the next Play. `dsp_revert` undoes the last
one. Actions are logged to `control-audit.jsonl` in the dashboard state directory, without
any text arguments.

## Limits of the dashboard container

It has no access to the service manager, so `recovery_run` and `logs_read` answer
`host_service_required`. PipeWire is private to the audio container; `pipewire_status` reports
what the device worker sees. In `waiting_for_dhcp` the stack retries by itself, and
`recovery_run` refuses to restart it.
