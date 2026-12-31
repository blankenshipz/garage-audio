# Agent and MCP integration guide

Ask for a sound, not for a filter: "tune my garage for Friday", "why is the bass muddy with the door open?" Your AI client calls typed tools
to inspect, plan, measure and, when you allow it, change the system. Copy a client configuration, start read-only, then try one of the
[four workflows](#four-workflows).

**Status:** the tools are tested in software with fakes and synthetic services. These client templates were checked against the server's
code, not by connecting the real client applications ([project status](../README.md#status)).

| You want to | Go to |
|---|---|
| Connect a client | [Client recipes](#client-recipes) |
| See what an agent can and cannot do to your speakers | [Hard speaker-safety bounds](#hard-speaker-safety-bounds) |
| Copy a useful prompt | [Four workflows](#four-workflows) |
| Check a template before you share it | [Validate the kit](#validate-the-kit) |

## Built for agents

Garage Audio has its own on-platform agent, and MCP servers for the client you already use. Both have broad control of the system.

```text
Claude Desktop, Cursor, OpenCode, your script
        |  MCP: stdio, or HTTP with a bearer token
        v
Ops MCP server --- worker mode ---> dashboard ---> device worker ---> DAC
        |                              ^
        |                              +--- built-in agent (agent_ask)
        +--------- legacy mode ---> your own CamillaDSP
```

- **Changes are applied directly.** With the switches on there is no approval step. An agent acts, reads back and can undo a DSP change.
- **The bounds are in code, not in the prompt.** A value outside them is refused, not silently clamped. Which bounds apply depends on
  [the path](#hard-speaker-safety-bounds).
- **`agent_ask` delegates.** It hands a request in plain words to the [on-platform agent](agent-sdk.md), which has the same tools and
  limits. It needs its own setup, worker mode, all three switches on and `require_approval` off.

### Which server to connect to

| Server | Use it for | Start | HTTP endpoint |
|---|---|---|---|
| **Ops MCP** (`garage-audio-ops`), start here | Diagnosis, planning, measuring, DSP. Has a read-only configuration | `python -m garage_audio.ops_mcp` | `http://127.0.0.1:8766/mcp` |
| **Garage Audio MCP** (`garage-audio`) | Playback, rooms, scenes and schedules of a running dashboard. **No read-only mode** | `sh scripts/dashboard-mcp` (stdio over SSH), or `python -m garage_audio.mcp_server --transport http --token-file PATH` | `http://127.0.0.1:8770/mcp` |
| **Remote MCP** | Access with OAuth from outside. Source only, **not deployed** | - | - |

All entries on this page are for the Ops server. For the others, see [connecting MCP clients](guides/mcp.md).

### Transports and authentication

`python -m garage_audio.ops_mcp [--transport stdio|http] [--config PATH]`

| Transport | Details |
|---|---|
| **stdio** (default) | The client starts the server itself. No token, no port |
| **http** | Streamable HTTP at `/mcp`, on `127.0.0.1:8766` by default. **Every request** needs `Authorization: Bearer <token>`; otherwise the answer is `401` |

For HTTP the server refuses to start without a token. It comes from the private file in `server.token_file`, or from `GARAGE_OPS_MCP_TOKEN`.
There is no TLS, so use an SSH tunnel from another computer, and never forward the port to the internet.

### Permission switches

| Switch | Default | What it allows |
|---|---|---|
| `allow_write` | `true` | DSP, scenes, recovery, stopping playback. The other two switches need it too |
| `allow_playback` | `true` | Starting playback and setting the volume |
| `allow_measure` | `true` | Microphone recordings and audible test signals |
| `require_approval` | `false` | DSP changes and audible measurements wait for a record that root writes. Turns `agent_ask` and applying scenes off |

**Everything is on by default.** The access classes on this page follow the code: `read` needs no switch, `local` stores a file and needs
none either, `write` needs `allow_write`, `playback` and `measure` need `allow_write` and their own switch.

**Worker or legacy mode?** With `worker.url` set, the device worker of the Docker stack makes every change (worker mode). Without it, the server
writes to a CamillaDSP of your own (legacy mode). Scenes, snapshots and speaker identification need worker mode.
[More about the modes](ops-mcp.md#two-modes-worker-docker-stack-and-legacy).

## Hard speaker-safety bounds

**Know your path first.** The [safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md#where-the-protection-applies) describes three situations:

- **Docker stack:** the device worker enforces the bounds for every client, and is the only process that opens the DAC.
- **Ops server in legacy mode:** fewer limits, of its own. **No tweeter high-pass is required, no missing limiter is added, and nothing stops
  the music after 4 hours.**
- **Your own CamillaDSP, edited by hand:** nothing here protects it, unless you run the [DSP linter](dsp-linter.md) on it.

| Bound | Docker stack | Legacy mode of the Ops server | Code |
|---|---|---|---|
| **Cut-only EQ, at most 0 dB** | -12 to 0 dB per filter | Cut-only too. With `require_approval`, boosts up to the configured limit: 3 dB by default, 6 dB at most | `EQ_LIMITS` in `garage_audio/audio_config.py`; `HARD` in `garage_audio/ops_mcp/safety.py` |
| **Shelf Q at most 0.7071**, so a cut never overshoots into a boost | Q 0.4 to 0.7071 | This bound does not apply; the general Q limits do | `SHELF_LIMITS` in `garage_audio/audio_config.py` |
| **Limiter from -12 to -0.1 dBFS** | Always last on every routed output, no "off" | A write that removes or weakens an active limiter is refused | `LIMITER_DB` in `garage_audio/audio_device.py` |
| **Measurement signals at most -12 dBFS** | Yes | Yes | `MEASUREMENT_HARD_CAP_DBFS` in `garage_audio/audio_tuning.py` |
| **Identify tones at most -20 dBFS** | Yes | The tool is not available | `IDENTIFY_MAX_DBFS` in `garage_audio/audio_measure.py` |
| **Bi-amp tweeter high-pass at least 800 Hz** | Required, or the DAC stays closed | **Not checked** | `TWEETER_HIGHPASS_MIN_HZ` in `garage_audio/audio_config.py` |
| **Delays from 0 to 20 ms**, never negative | Yes, subs included | Never negative; 20 ms by default, configurable up to 50 ms | `ALIGNMENT_LIMITS` in `garage_audio/audio_config.py`; `HARD` in `garage_audio/ops_mcp/safety.py` |
| **Ported sub: subsonic high-pass at least max(18.0, 0.7 * Fb) Hz** | **Not checked live**, see below | **Not checked live** | `garage_audio/multisub_optimizer_engine.py` |
| **4-hour play cap, at most 240 minutes** | Counted from Play; nothing extends it | **Not enforced** | `MAX_PLAY` in `garage_audio/audio_container.py` |

**The ported-sub rule is a planning rule.** The worker does not know that your sub has a port. It gives every sub a general high-pass, at 20 Hz by
default, which the owner sets with `sub_highpass_hz` in the root-owned policy (10 to 40 Hz, or off). `max(18.0, 0.7 * Fb)`, with Fb the port tuning,
is enforced by the [multi-sub engine](multisub-optimizer-engine.md), a command-line tool that gives no configuration to a plan that breaks it.
Other checks use their own share of Fb: 0.65 in the DSP linter, 0.75 in the limiter advisor, 0.95 x 0.7 in `multisub_audit`.

**These bounds limit the digital signal, not the loudness.** They do not know your amplifier, wiring or ears, and they have not been confirmed on
real speakers. Set the amplifier so that full volume is safe before you let an agent control it.

## Start read-only

On the audio host, in a checkout with the [dependencies installed](guides/mcp-client-setup.md#1-install-the-pinned-dependencies), save this as
`/absolute/path/to/ops-config.json`. Write all three switches down, because a missing one means `true`:

```json
{
  "allow_write": false,
  "allow_playback": false,
  "allow_measure": false,
  "state_dir": "/absolute/path/to/ops-state",
  "server": {"token_file": "/absolute/path/to/ops-token"}
}
```

Create the state directory and the token, check the configuration, then start the server:

```sh
mkdir -p -m 700 /absolute/path/to/ops-state
(umask 077; .venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(48))' > /absolute/path/to/ops-token)
.venv/bin/python -m garage_audio.ops_mcp --transport http --config /absolute/path/to/ops-config.json --check-config
.venv/bin/python -m garage_audio.ops_mcp --transport http --config /absolute/path/to/ops-config.json
```

From another computer, open a tunnel and use `127.0.0.1` as `<GARAGE_HOST>`:

```sh
ssh -N -L 8766:127.0.0.1:8766 <user>@<audio-host>
```

Another address, such as `192.0.2.10` or `garage-audio.example.local`, works only after you set `server.host`, and for a name also
`server.allowed_hosts` ([quickstart](AI_AGENT_AND_MCP_QUICKSTART.md#2-reach-it-from-your-computer)).

## Client recipes

Replace `<GARAGE_HOST>` and `<YOUR_MCP_TOKEN>` in **your copy**, never in the repository. If your file already lists servers, add only the
`garage-audio-ops` entry. When a template and your client's documentation disagree, follow the client.

### Claude Desktop

File: [`claude_desktop_config.json`](../examples/mcp-client-kit/claude_desktop_config.json). It uses the third-party `mcp-remote` package, which
`npx` downloads, so it needs Node.js. For a host other than `127.0.0.1` or `localhost`, add `"--allow-http"` to the end of `args`.

```json
{
  "mcpServers": {
    "garage-audio-ops": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://<GARAGE_HOST>:8766/mcp", "--header", "Authorization:${AUTH_HEADER}"],
      "env": {
        "AUTH_HEADER": "Bearer <YOUR_MCP_TOKEN>"
      }
    }
  }
}
```

### Cursor

File: [`cursor_mcp.json`](../examples/mcp-client-kit/cursor_mcp.json), for `~/.cursor/mcp.json`. A `.cursor/mcp.json` in a project is easily
committed, so keep the token out of it.

```json
{
  "mcpServers": {
    "garage-audio-ops": {
      "url": "http://<GARAGE_HOST>:8766/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_MCP_TOKEN>"
      }
    }
  }
}
```

### OpenCode

File: [`opencode_mcp.json`](../examples/mcp-client-kit/opencode_mcp.json), in the V2 format with servers under `mcp.servers`. Versions with the
older format put the entry directly under `mcp`; check the [OpenCode MCP documentation](https://opencode.ai/docs/mcp-servers/) for yours.

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "garage-audio-ops": {
        "type": "remote",
        "url": "http://<GARAGE_HOST>:8766/mcp",
        "oauth": false,
        "headers": {
          "Authorization": "Bearer <YOUR_MCP_TOKEN>"
        }
      }
    }
  }
}
```

### Python

With the `mcp` package that `requirements.txt` pins. Over stdio the script starts the server itself:

```python
import asyncio

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

CHECKOUT = '/absolute/path/to/garage-audio'
SERVER = StdioServerParameters(
    command=f'{CHECKOUT}/.venv/bin/python',
    args=['-m', 'garage_audio.ops_mcp', '--config', '/absolute/path/to/ops-config.json'],
    cwd=CHECKOUT)


async def main():
    async with stdio_client(SERVER) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(len((await session.list_tools()).tools), 'tools')
            result = await session.call_tool('get_ops_config', {})
            print(result.content[0].text)


asyncio.run(main())
```

Over HTTP, only the connection differs. Keep the token in a private file:

```python
import asyncio
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

TOKEN = Path('/absolute/path/to/ops-token').read_text().strip()


async def main():
    headers = {'Authorization': f'Bearer {TOKEN}'}
    async with streamablehttp_client('http://127.0.0.1:8766/mcp', headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool('get_status', {})
            print(result.content[0].text)


asyncio.run(main())
```

### More templates

| You need | Go to |
|---|---|
| stdio on the same computer, Claude Code, or stdio over SSH | [MCP client setup](guides/mcp-client-setup.md) and its [templates](../examples/mcp-clients) |
| A generic client, and sample prompts with arguments | [MCP client config kit](../examples/mcp-client-configs/README.md) |
| The shortest path, with a table of connection errors | [5-minute quickstart](AI_AGENT_AND_MCP_QUICKSTART.md) |

### Prove that it works

> Call `get_ops_config` on garage-audio-ops and tell me `allow_write`, `allow_playback`, `allow_measure` and `mode`.

All three switches should be `false`. Look for the tool call in your client: an answer without one proves nothing.

## Four workflows

The prompts are ready to paste. The tables show a sensible order of calls to the Ops server; an agent may choose another. Try each one read-only
first: the planning steps work, and the others are refused with `write_disabled`. "Ask me first" in a prompt is a request, while a switch that is off
is enforced.

### Tune my garage for a Friday workshop session

> Tune my garage for a Friday workshop session, 3 to 6 pm. The mini-split will be running. Cut boominess around 63 Hz a little, cap the volume at
> 45, and start some funk on the garage player. Save a way back first, and tell me before anything makes sound.

Needs worker mode, `allow_write` and `allow_playback`.

| Step | Tool | Access | What it does |
|---|---|---|---|
| 1 | `get_ops_config`, `tuning_status` | read | What may be changed, and the limits in force |
| 2 | `diagnostics_analyze` | read | Is the system ready to play? |
| 3 | `noise_floor_assess` | read | How much the `mini_split_hvac` preset masks. It never advises playing louder |
| 4 | `dsp_snapshot_save` | write | A named copy of the active DSP configuration |
| 5 | `scene_save` | write | Stores a scene with a cut at 63 Hz and `max_volume_pct` 45. Changes no sound |
| 6 | `scene_preview` | read | The exact differences, and anything that would block it |
| 7 | `scene_apply` | write | Applies the scene. **It replaces the correction EQ, also a measured one**, and stops playback until the next Play |
| 8 | `ma_list_players`, `ma_search` | read | Finds the player and the music |
| 9 | `ma_set_volume`, `ma_play_media` | playback | Sets the volume, then starts the music |

- **Bounds:** the scene can only cut. The limiter stays on, and applying a scene never raises the volume. `ma_set_volume` has its own ceiling,
  `limits.ma_volume_max`, which is 50 by default.
- **Ending:** the scene's duration stops nothing. The worker stops playback at most 4 hours after Play. For 6 pm sharp, use
  `playback_sleep_timer_set` on the Garage Audio MCP server.
- **Undo:** `scene_revert` returns to the state before the scene, `dsp_snapshot_restore` to the snapshot.

### Diagnose muddy bass when the garage door is open vs closed

> The bass is muddy, and it changes when I open the garage door. Measure the sub at the workbench with the door closed, then wait for me to open it and
> measure again. Tell me what changed and which problems EQ can fix. The room is 6.1 x 5.5 x 2.7 m. Don't apply anything yet.

Needs a measurement microphone, `allow_write` and `allow_measure`. Turn the amplifier down first: **the tones and sweeps are audible.**

| Step | Tool | Access | What it does |
|---|---|---|---|
| 1 | `measure_status`, `measure_calibration_status` | read | Is the microphone ready and calibrated? |
| 2 | `room_modes_analyze` | read | Which notes a closed room of this size will ring at |
| 3 | `measure_noise_check` | measure | Records the background noise. Plays nothing |
| 4 | `measure_level_check` | measure | Short tones that rise in capped steps |
| 5 | `measure_sweep` | measure | The sub with the door **closed**. Label it |
| 6 | `measure_noise_check`, `measure_level_check`, `measure_sweep` | measure | The same with the door **open**, microphone and volume unchanged |
| 7 | `measure_get`, `room_response_classify` | read | Compares both, and tells peaks that a cut can fix from nulls that it cannot |
| 8 | `room_propose_peq` | local | Stores a proposal for the door position you use most. Changes no sound |
| 9 | `room_apply_correction` | write | **Only after you agree** |

- **Expect:** the open door is a large hole in the room, so the low peaks usually move or shrink. A null comes from position. Move the sub or the seat;
  never boost it.
- **Bounds:** sweeps never exceed -12 dBFS, and the default limits are lower. In worker mode the proposal only cuts, with at most 6 filters per
  channel.
- **One correction does not suit both positions.** In worker mode, keep a snapshot for each with `dsp_snapshot_save`.
- **Undo:** `room_revert_correction` in worker mode, `dsp_restore_backup` in legacy mode.

### Protect my ported sub & bi-amped tweeters before a party

> We have a party on Saturday. My ported 15 inch sub is tuned to 32 Hz, and my tweeters are bi-amped with a 2000 Hz high-pass. Check that the limiter, the
> subsonic filter and the tweeter protection are right. Show me the plan and what is active now. Do not play anything.

Steps 1 to 6 are read-only and need no audio hardware, apart from the readback in step 1.

| Step | Tool | Access | What it does |
|---|---|---|---|
| 1 | `tuning_status`, `dsp_get_config` | read | The active limiter, high-passes and layout |
| 2 | `limiter_design` | read | A ceiling and high-pass for the sub, then for the tweeter, from the ratings of driver and amplifier |
| 3 | `passive_crossover_tweeter_cap` | read | The series capacitor that protects the tweeter if the DSP fails |
| 4 | `crossover_plan_generate`, `crossover_plan_audit` | read | Plans the crossover, and checks a plan for unsafe values |
| 5 | `dsp_lint_check` | read | Checks a configuration that you pass in, **not the active one**. Name every tweeter and ported sub, or their checks are skipped |
| 6 | `spl_headroom_budget` | read | Can the amplifier reach the party level without clipping? |
| 7 | `dsp_set_crossover` | write | Worker mode: sets `tweeter_highpass_hz`, **if you agree** |
| 8 | `dsp_identify_speaker` | measure | Worker mode, **audible**: three short tones, to check the wiring. Ask for it separately |

- **For this sub:** `max(18.0, 0.7 * 32)` is 22.4 Hz, so the worker's default high-pass of 20 Hz is **too low**. No agent tool changes it. The owner sets
  `sub_highpass_hz` in the [root-owned policy](../config/audio-tuning.example.json). The [enclosure guide](guides/subwoofer-enclosure-and-subsonic-protection.md)
  recommends more: 0.8 x 32 = 25.6 Hz.
- **The limiter ceiling is the owner's too**, in the same policy, from -12 to -0.1 dBFS. The limiter clamps peaks. It does not stop the sustained
  power that overheats a voice coil.
- **Tweeters:** on the Docker stack, a bi-amp high-pass below 800 Hz is refused. 800 Hz is a floor, not advice: use the data sheet. In legacy mode
  nothing checks it, so the linter in step 5 matters most there.
- **Identify tones** stay at or below -20 dBFS, and the worker picks a frequency that is safe for tweeters. Software cannot see a swapped cable. Follow the
  [bi-amp guide](guides/active-biamp-guide.md) for the first power-on.

### Run a daily playback & hardware health audit

> Run the daily health audit of my garage audio. Check the service, the containers, Music Assistant, the DSP and today's errors, compare the room with
> its reference, and tell me which maintenance is due. Change nothing. Give me a short list: OK, watch, act now.

Every step is read-only, so this is the best workflow to schedule, in the scheduler of your own client.

| Step | Tool | Access | What it does |
|---|---|---|---|
| 1 | `get_status`, `get_containers`, `get_heartbeat` | read | The service, its containers and the guard |
| 2 | `check_music_assistant`, `ma_list_players` | read | Can it be reached, and are the players there? |
| 3 | `diagnostics_analyze` | read | The root cause when there is no sound, with evidence |
| 4 | `dsp_get_levels`, `tuning_status` | read | Legacy: levels and clipped samples. Worker mode: the status of the worker, and the active protection |
| 5 | `get_recent_logs` | read | Recent lines that look like errors, with credentials redacted |
| 6 | `audit_report_generate` | read | Checks stored records against the safety limits |
| 7 | `acoustic_history_drift` | read | Has the room or system moved away from its reference? Needs recorded snapshots |
| 8 | `maintenance_schedule` | read | What is due, from the days since each task that you give |

- **Keep it read-only.** With `allow_write` off, the agent cannot "helpfully" repair something at night.
- **Do not let an agent restart the service in a loop.** `plan_recovery` explains the next step without acting. `recover_audio_stack` is a write, for when
  you are there.
- **To record a measurement for the trend,** use `acoustic_history_record`. It is a write, and it does not measure.

More ideas: the [prompt cookbook](AGENT_MCP_COOKBOOK.md) and the [agent workflow examples](../examples/agent-workflows/README.md).

## Validate the kit

From the root of the repository, with Python 3.13 or newer. No packages, network or audio hardware are needed:

```sh
python3 examples/mcp-client-kit/validate_mcp_configs.py --guide docs/AGENT_AND_MCP_INTEGRATION_GUIDE.md
```

It checks the shape of the templates, looks for real tokens and addresses, and compares the tool names on this page with the live registry. Exit status
0 is a pass, 1 a validation problem and 2 a leaked secret or host value. Add `--json` for a report that a script can read. See the
[kit README](../examples/mcp-client-kit/README.md).

## Help make it better

Garage Audio is young, so one report from a real garage makes a difference:

- **Connected a client?** Or did it fail? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the client, its version and what you
  saw. Leave out tokens, addresses and host names.
- **Have a better template, prompt or workflow?** Read [CONTRIBUTING](../CONTRIBUTING.md), run the validator and open a
  [pull request](https://github.com/blankenshipz/garage-audio/pulls).
- **Found a way past a safety bound?** Stop the sound and [report it privately](../SECURITY.md#reporting-a-vulnerability).
