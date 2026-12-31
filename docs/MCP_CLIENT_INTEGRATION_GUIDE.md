# MCP client and agent integration guide

How to connect an MCP client to Garage Audio, what an agent may do on its own, and worked
recipes. The reference for each server is [Connecting MCP clients](guides/mcp.md).

Everything here was checked against the source tree and with synthetic tests only. No client
was connected and no real hardware was used.

All hosts and tokens below are placeholders: `YOUR_API_TOKEN`, `192.0.2.10`,
`garage-audio.example.local`. Keep real values in your client's private file, never in a
committed one.

## The servers

| Server | Name | Code | Transport | Tools |
|---|---|---|---|---|
| Garage Audio MCP | `garage-audio` | `garage_audio/mcp_server.py` | stdio, or HTTP on `127.0.0.1:8770/mcp` | 116: every registry tool plus the legacy names |
| Ops MCP | `garage-audio-ops` | `garage_audio/ops_mcp/` | stdio, or HTTP on `127.0.0.1:8766/mcp` | 197 |
| Remote MCP | `garage-audio`, or `garage-audio-read-only` | `garage_audio/remote_mcp.py` | HTTPS `/mcp` with OAuth 2.1; not deployed | 3 status tools (`garage_status`, `garage_capabilities`, `garage_diagnostics`) plus the registry tools the token's scopes allow |

Use Garage Audio MCP unless you need host-side detail (microphone capture, a legacy native
CamillaDSP, supervisor inspection), which is what Ops MCP is for.

## Client configuration templates

Both local HTTP servers require a bearer token; they are different tokens. Neither has TLS, so
from another machine use an SSH tunnel (`ssh -L 8770:127.0.0.1:8770 user@garage-audio.example.local`)
or a TLS proxy you control.

### Claude Desktop

`claude_desktop_config.json`. stdio over SSH, so the client holds no token:

```json
{
  "mcpServers": {
    "garage-audio": {
      "command": "sh",
      "args": ["/absolute/path/to/garage-audio/scripts/dashboard-mcp"],
      "env": {
        "GARAGE_HOST": "user@garage-audio.example.local",
        "GARAGE_MCP_CONTAINER": "garage-audio-dashboard"
      }
    }
  }
}
```

Over HTTP, Claude Desktop needs the third-party `mcp-remote` bridge (Node.js). Leave
`${AUTH_HEADER}` as written:

```json
{
  "mcpServers": {
    "garage-audio": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://garage-audio.example.local/mcp",
               "--header", "Authorization:${AUTH_HEADER}"],
      "env": {"AUTH_HEADER": "Bearer YOUR_API_TOKEN"}
    }
  }
}
```

### Cursor

`~/.cursor/mcp.json` (through an SSH tunnel):

```json
{
  "mcpServers": {
    "garage-audio": {
      "url": "http://127.0.0.1:8770/mcp",
      "headers": {"Authorization": "Bearer YOUR_API_TOKEN"}
    }
  }
}
```

### OpenCode

OpenCode V2 format, with servers under `mcp.servers`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "garage-audio": {
        "type": "remote",
        "url": "http://127.0.0.1:8770/mcp",
        "oauth": false,
        "headers": {"Authorization": "Bearer YOUR_API_TOKEN"}
      }
    }
  }
}
```

### Generic stdio client

Ops MCP on the audio host itself:

```json
{
  "mcpServers": {
    "garage-audio-ops": {
      "command": "python3",
      "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/ops.json"]
    }
  }
}
```

Run it from the checkout, or use the checkout's own interpreter; see [Ops MCP](ops-mcp.md).

### Generic HTTP client, with a separate read-only entry

```json
{
  "mcpServers": {
    "garage-audio-ops": {
      "url": "https://192.0.2.10:8766/mcp",
      "headers": {"Authorization": "Bearer YOUR_API_TOKEN"}
    },
    "garage-audio-read-only": {
      "url": "https://garage-audio.example.local/mcp",
      "headers": {"Authorization": "Bearer YOUR_READ_ONLY_API_TOKEN"}
    }
  }
}
```

`https://192.0.2.10` assumes your own TLS proxy.

## Read-only and write access

* **Remote MCP** is the server with a read-only identity: a token with only the `garage:read`
  scope gets read tools; `garage:control` as well gets the rest. It is not deployed, and its
  token comes from the OAuth flow, so the read-only entry above shows the shape only.
* **Local Garage Audio MCP** has no read-only mode. Anyone with its token controls the system.
* **Ops MCP** can be tightened on the server with `allow_write`, `allow_playback` and
  `allow_measure` set to `false` in its configuration. A client entry cannot do that, and naming
  an entry "read-only" does not make it so.

Give each server its own credential, and never reuse a write credential for a read-only entry.

## Agent autonomy and safety model

**By default agents apply safe changes directly.** There is no root or sudo confirmation step.
Ops MCP has an optional `require_approval` setting, off by default, which adds a root-held
approval record for audible measurements and DSP changes.

The speaker-safety limits are enforced by the servers, not by the agent's good behaviour:

| Limit | Enforced by the servers |
|---|---|
| Correction EQ | Cut-only, -12 to 0 dB. The Ops legacy native path without approval is also cut-only but allows deeper cuts (default -15 dB). With `require_approval` turned on, Ops MCP follows its configured limits instead, which can allow a boost up to its hard ceiling of 6 dB |
| Protection limiter | Always on in the device worker. The Ops legacy native path only refuses a change that would remove or weaken a limiter already there; it does not add one |
| Measurement signals | Peak -12 dBFS or lower |
| Tweeter high-pass in a bi-amp setup | 800 Hz or higher |
| Play time | 4 hours (240 minutes), stopped by the device worker. On the Ops legacy native path the value is only read back |

The offline [starter kit](../examples/mcp-client-starter-kit/README.md) applies stricter rules
before a workflow is sent. It is an advisory check and not the server-side enforcement:

| Kit rule | What the server code does |
|---|---|
| Limiter between -12.0 and -0.1 dBFS | This range comes from the advisor tools; it is not one server-wide bound |
| Delay 0 to 20 ms | The device worker takes 0 to 20 ms. The Ops hard ceiling for `delay_max_ms` is 50 (default 20), so a configured legacy setup can go higher |
| Ported enclosure high-pass at least max(18 Hz, 0.75 × tuning) | Not enforced against your tuning (port velocity and limiter design tools only advise). The device worker applies the owner's policy value, whatever the port tuning |
| Positive boost refused | See the EQ row above |
| Ops main volume at most -10 dB | This is the default `volume_ceiling_db`; an operator can configure up to 0 dB |

**No MCP tool sets the subsonic filter.** It is `protection.sub_highpass_hz` (10 to 40 Hz,
default 20) in the root-owned policy, which only the owner can change. For a ported
subwoofer the agent reads the active value (`dsp_status`, or `tuning_status` on Ops MCP).
It stops and asks the owner, before any sound or change, if the value is:

* lower than the floor above;
* `null`, which means the filter is off;
* missing. `tuning_status` returns no `protection` values in Ops legacy mode, and `null` in
  worker mode when the policy cannot be used. Missing never means "protected".

Ported main speakers use `protection.mains_highpass_hz` (off by default) in the same way.

The `speaker` block in a workflow only declares values for the kit to check. It configures
nothing.

## Recipes

Each JSON block is a workflow the starter kit can check:

```sh
python3 examples/mcp-client-starter-kit/verify_mcp_contracts.py --workflow my-workflow.json
```

The `speaker` block states what you drive and sets nothing; replace it with your own values.

### 1. Health preflight

`health_check` gives a plain-words diagnosis and `dsp_status` the accepted configuration. Stop
here if either reports a problem.

```json
{
  "name": "preflight",
  "steps": [
    {"server": "garage-audio", "tool": "health_check"},
    {"server": "garage-audio", "tool": "dsp_status"}
  ]
}
```

### 2. Sweep, one cut, verify, roll back

Audible: tell the user before the sweep, and stop music first. The device worker plays the
signal; recording it needs a microphone on the host or in REW. `measurement_start` returns
while the sweep plays: repeat `measurement_status` until its state is no longer `running`,
and change nothing unless it is `complete`. The JSON lists that call once. `dsp_eq_set` replaces the whole
EQ of the channel, so include the filters you want to keep (read them with `dsp_status`).

```json
{
  "name": "sweep-cut-rollback",
  "speaker": {"drivers": ["woofer", "tweeter"], "enclosure": "sealed",
              "tweeter_highpass_hz": 2500, "limiter_dbfs": -3.0},
  "steps": [
    {"server": "garage-audio", "tool": "health_check"},
    {"server": "garage-audio", "tool": "measurement_start",
     "arguments": {"channel": "left", "level_dbfs": -30}},
    {"server": "garage-audio", "tool": "measurement_status"},
    {"server": "garage-audio", "tool": "dsp_snapshot_save", "arguments": {"name": "before-eq"}},
    {"server": "garage-audio", "tool": "dsp_eq_set",
     "arguments": {"channel": "left",
                   "filters": [{"type": "Peaking", "freq": 110, "q": 2.0, "gain": -3.0}]}},
    {"server": "garage-audio", "tool": "dsp_status"},
    {"server": "garage-audio", "tool": "dsp_revert"}
  ]
}
```

`dsp_revert` undoes the last change only. To go further back, call `dsp_snapshot_restore` with
the id that `dsp_snapshot_save` returned. Both stop playback; the earlier configuration loads at
the next Play. Leave the `dsp_revert` step out if you want to keep the change.

### 3. Room correction on Ops MCP

The ids in this example are made up to show their format. Use the `measurement_id` from
`measure_sweep`, the `proposal_id` from `room_propose_peq`, and, for the rollback, the
`worker_proposal_id` returned by `room_apply_correction`. `room_revert_correction` is for worker
mode and works once after an apply.

The `subsonic_hpf_hz` of 24 below is a declaration. Before the sweep, check in
`tuning_status` that the owner's `sub_highpass_hz` is at least 24. If it is lower (the
default is 20), `null` or not reported (Ops legacy mode), stop and ask the owner.
`max_boost_db` is given as 0 so that the proposal only cuts in either mode. Left out, worker
mode uses 0, but legacy mode uses its configured limit, which can allow a boost.

```json
{
  "name": "room-correction",
  "speaker": {"drivers": ["subwoofer"], "enclosure": "ported",
              "ported_tuning_hz": 32, "subsonic_hpf_hz": 24},
  "steps": [
    {"server": "garage-audio-ops", "tool": "get_status"},
    {"server": "garage-audio-ops", "tool": "tuning_status"},
    {"server": "garage-audio-ops", "tool": "measure_level_check", "arguments": {"channel": "sub"}},
    {"server": "garage-audio-ops", "tool": "measure_sweep", "arguments": {"channel": "sub"}},
    {"server": "garage-audio-ops", "tool": "room_propose_peq",
     "arguments": {"measurement_id": "20260101T000000.000000Z-00000000", "max_boost_db": 0}},
    {"server": "garage-audio-ops", "tool": "room_apply_correction",
     "arguments": {"proposal_id": "20260101T000000.000000Z-00000000"}},
    {"server": "garage-audio-ops", "tool": "room_revert_correction",
     "arguments": {"proposal_id": "0000000000000000000000000000000000000000000000000000000000000000"}}
  ]
}
```

## Help

Report problems in [Issues](https://github.com/blankenshipz/garage-audio/issues) or send a pull
request; see [CONTRIBUTING.md](../CONTRIBUTING.md).
