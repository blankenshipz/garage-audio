# AI agent and MCP quickstart

Connect the AI client you already use to Garage Audio and ask your first question. About 5 minutes, if the project is already installed on
the audio host.

## What you get

The **Ops MCP server** (`garage-audio-ops`) gives an agent typed tools: it can inspect the system, plan rooms, limiters, amplifiers and
power, and, if you allow it, change the sound. The planners need no audio hardware. The [config kit](../examples/mcp-client-configs/README.md)
holds the templates and sample prompts used here.

This page reaches the server from another computer. For a server on your own computer, Claude Code, or a slower walkthrough, use
[MCP client setup](guides/mcp-client-setup.md). For playing music and running the whole system, there is a second server,
`garage-audio`, with other tools: see [connecting MCP clients](guides/mcp.md). For more things to ask, see the
[prompt cookbook](AGENT_MCP_COOKBOOK.md).

**Status:** the tools are tested with fakes and synthetic services, and these templates have not been connected to the real client
applications ([project status](../README.md#status)).

## Connect

### 1. Start read-only, on the audio host

You need the checkout with its [dependencies installed](guides/mcp-client-setup.md#1-install-the-pinned-dependencies). Create a private
token file and a state directory, in the checkout:

```sh
mkdir -p -m 700 ~/garage-ops ~/garage-ops/state
(umask 077; .venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(48))' > ~/garage-ops/token)
```

Save this as `~/garage-ops/config.json`. Replace `<HOME_DIR>` with the full path of your home directory:

```json
{
  "allow_write": false,
  "allow_playback": false,
  "allow_measure": false,
  "state_dir": "<HOME_DIR>/garage-ops/state",
  "server": {"token_file": "<HOME_DIR>/garage-ops/token"}
}
```

All three switches **default to `true`**, so do not leave one out. For HTTP, start the server and leave it running:

```sh
.venv/bin/python -m garage_audio.ops_mcp --config ~/garage-ops/config.json --transport http
```

With stdio over SSH you skip this command and the token: the client starts the server itself.

### 2. Reach it from your computer

The HTTP server listens on `127.0.0.1:8766` only, refuses to start without a token, and accepts only the `Host` names on its list. So
`http://<GARAGE_HOST>:8766/mcp` does not work from another computer until you do one of these:

- **SSH tunnel (simplest).** Run this on your computer and keep it open. Then `<GARAGE_HOST>` is `127.0.0.1`:

  ```sh
  ssh -N -L 8766:127.0.0.1:8766 <user>@<audio-host>
  ```

- **Private network.** Set `server.host` to the host's address on your LAN or tailnet, and use that address as `<GARAGE_HOST>`. To use a
  name instead, also add it with its port to `server.allowed_hosts`, for example `"allowed_hosts": ["<name>:8766"]`. The server has no TLS
  of its own, so the token crosses that network in clear text unless the network encrypts it. Never forward the port to the internet.

### 3. Pick a client and fill in the placeholders

| Client | Template |
|---|---|
| Claude Desktop | [`claude-desktop.json`](../examples/mcp-client-configs/claude-desktop.json). Needs Node.js. Add `"--allow-http"` to `args` if `<GARAGE_HOST>` is not `127.0.0.1` |
| Cursor | [`cursor-mcp.json`](../examples/mcp-client-configs/cursor-mcp.json) |
| OpenCode | [`opencode-mcp.json`](../examples/mcp-client-configs/opencode-mcp.json) |
| Another client, or stdio over SSH | [`generic-mcp-client.json`](../examples/mcp-client-configs/generic-mcp-client.json). Keep one entry |

Replace `<GARAGE_HOST>` and `<TOKEN>` in your copy, then restart the client. The token is the content of the token file. The stdio entry
takes `<CHECKOUT_PATH>` and `<CONFIG_PATH>` instead of a token: the full paths of the checkout and of `config.json` on the audio host, and
`<GARAGE_HOST>` is then your SSH alias or `user@host`.
**Never commit a filled-in token.**

### 4. Prove it works

> Call `get_ops_config` on garage-audio-ops and tell me `allow_write`, `allow_playback`, `allow_measure` and `mode`.

Expect the three switches to be `false`, and a mode. `legacy` means no device worker is configured (`worker.url` is not set). Look for the
tool call in your client: an answer without one proves nothing.

**A failed connection** looks like one of these:

| You see | Likely cause |
|---|---|
| Connection refused or a timeout | The server or the tunnel is not running, or `<GARAGE_HOST>` is wrong |
| `401` with `missing or invalid bearer token` | The token is wrong, or `<TOKEN>` was not replaced |
| An error about the `Host` header | The name you use is not in `server.allowed_hosts` |
| A line starting with `garage-audio-ops-mcp:` and exit status 2 | The server's configuration or token file is refused. Run it with `--check-config` |
| SSH `Permission denied` | No key works without a prompt. Connect by hand first |
| `write_disabled` | Not a connection fault: the switch is off |

More cases: [troubleshooting](guides/mcp-client-setup.md#troubleshooting).

## From prompt to tools

| You ask | Tools | Access |
|---|---|---|
| "Is it connected, and is it read-only?" | `get_ops_config` | read |
| "Is the system healthy? Change nothing." | `get_status`, `diagnose` | read |
| "Plan a limiter for my 10 inch PA speaker" | `limiter_design` | read |
| "Which bass notes will ring in my garage?" | `room_modes_analyze` | read |
| "Where do my two subs work best?" | `multisub_optimize` | read |
| "Can this amp drive these speakers?" | `amp_match_evaluate` | read |
| "Will music be heard over the mini-split?" | `noise_floor_assess` | read |
| "Will the breaker hold, and why does it hum?" | `power_circuit_budget`, `ground_loop_diagnose` | read |
| "Cut the boom at 63 Hz, with an undo" (worker mode) | `dsp_snapshot_save`, `dsp_get_filters`, `dsp_update_peq`, `dsp_snapshot_list`, `dsp_snapshot_restore` | read, write |
| "Undo the last filter change" (legacy mode) | `dsp_list_backups`, `dsp_restore_backup` | read, write |
| "Ask the on-platform agent why it is quiet" | `agent_ask` | delegate |

The full prompts, with example arguments, are in [`sample-agent-prompts.json`](../examples/mcp-client-configs/sample-agent-prompts.json).
With the read-only configuration, everything marked write or delegate is refused.

## Direct control and hard limits

**With the switches on, an agent applies changes directly, without an approval step.** "Ask me first" in a prompt is only a request, and an
agent can forget. To enforce it, keep `allow_write`, `allow_playback` or `allow_measure` off, or set `require_approval`, which makes audible
measurements and DSP changes wait for an approval record that root holds. Your client may also be able to ask before each tool call.

Some limits are in the code, not in the prompt. On the supported Docker stack the device worker enforces them:

| Limit | Value |
|---|---|
| Limiter | Always on, last on every routed output, -12 to -0.1 dBFS (default -1) |
| Correction EQ | Cut-only: -12 to 0 dB, at most 6 filters per speaker |
| Measurement signals | Peak at -12 dBFS or lower |
| Playback cap | 240 minutes from Play |

**In [legacy mode](ops-mcp.md#two-modes-worker-docker-stack-and-legacy) there is no device worker, so nothing stops the music after 4
hours.** The Ops server has [limits of its own](ops-mcp.md#speaker-protection-limits) there. All of these limits bound the digital signal,
not the loudness in your garage: they do not know your amplifier gain, your wiring or your ears. Details:
[safety invariants](guides/safety-invariants.md) and the [cookbook's guardrails](AGENT_MCP_COOKBOOK.md#guardrails-enforced-automatically).

## The built-in agent

`agent_ask` hands a request in plain words to Garage Audio's own [on-platform agent](agent-sdk.md). It needs its own setup, worker mode,
all three switches on and no `require_approval`, because that agent applies changes directly. It is source only so far and tested with
scripted providers.

## Check the kit

```sh
python3 examples/mcp-client-configs/verify_mcp_configs.py
```

Output from this version:

```console
ok: 5 JSON files parse
ok: 4 client templates have the expected structure and placeholders
ok: no host-specific values in the kit or the quickstart
ok: 11 sample prompts use 18 real ops tools, with matching access and arguments
ok: tool names in the quickstart and the README exist
```

## Tell us how it went

Did a client fail to connect, or a prompt call the wrong tool? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with
your client, its version and what you saw, without the token. A fixed template or a new sample prompt is a welcome
[pull request](https://github.com/blankenshipz/garage-audio/pulls).
