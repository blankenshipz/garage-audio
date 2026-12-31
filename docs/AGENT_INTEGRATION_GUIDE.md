# Give your garage an audio engineer: the agent integration guide

It is Friday, the bench is clear, and you would rather say "something mellow until ten, and don't annoy the neighbors" than open
three apps. Or the bass booms at one end of the shop and you want someone patient to measure it with you.

Garage Audio is built for that. It gives an AI agent typed tools for music, scenes, measurement, room correction and diagnosis, and
puts the limits that protect your speakers **in code instead of in the prompt**. This guide takes you from a read-only first
connection to workflows you can use every weekend.

| You want to | Go to |
|---|---|
| Connect something in about five steps | [Quickstart](#quickstart-connect-read-only) |
| Set up a particular client | [Claude Desktop](#claude-desktop), [Cursor](#cursor), [your own client](#your-own-mcp-client), [Home Assistant](#home-assistant-and-the-rest-api) |
| See what an agent can do for you | [Workflows](#four-workflows-for-a-real-shop) |
| Decide whether to trust it | [Why autonomy is safe by design](#why-autonomy-is-safe-by-design) |

> **What has been tested:** the software is tested with fakes and synthetic data. Only stereo playback has been reported to work on
> real hardware ([project status](../README.md#status)). The client entries follow the code and each client's usual format; we have
> not connected every client. The workflows below are recipes, not recordings of real sessions.

## Pick your door

| | Ops MCP server | Garage Audio MCP server | REST API |
|---|---|---|---|
| **Best for** | Planning, measuring, room correction | Everyday music, volume, scenes, quiet hours | Home automation and scripts |
| **Name used here** | `garage-audio-ops` | `garage-audio` | Dashboard, port 8098 |
| **Starts with** | `python -m garage_audio.ops_mcp` | `sh scripts/dashboard-mcp` | The running dashboard |
| **Needs audio hardware** | Not for the planners | A running dashboard and stack | A running dashboard and stack |
| **Read-only mode** | Yes, three switches | **No** | View-only sessions on a trusted LAN |

**Start with the ops server.** It has 197 tools, 136 of them read-only, and its planners work on a laptop with no speakers attached. You
can add the second server later. Some tool names exist on both, so the workflows say which server they use.

## Quickstart: connect read-only

You need Linux and Python 3.13 or newer. macOS is unreported. The server does not run on native Windows; from there, connect
[over SSH](#server-on-another-computer).

**1. Install** from your checkout:

```sh
cd /path/to/garage-audio
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
mkdir -p -m 700 /path/to/ops-state
```

**2. Save a read-only configuration** as `/path/to/ops-config.json`:

```json
{
  "allow_write": false,
  "allow_playback": false,
  "allow_measure": false,
  "state_dir": "/path/to/ops-state"
}
```

**Do not skip this file.** All three switches default to `true`.

**3. Check it.** The output must show all three switches as `false`:

```sh
/path/to/garage-audio/.venv/bin/python -m garage_audio.ops_mcp \
  --config /path/to/ops-config.json --check-config
```

**4. Add the server to your client**, using one of the entries below. Write full paths, because clients usually do not expand `~`.

**5. Ask your first question:**

> Use garage-audio-ops. Call `system_capabilities` and tell me what you can do here. Then plan my day with `noise_exposure_plan`: 30
> minutes at the table saw with NRR 25 earmuffs, then an hour of cleanup with music at 72 dBA.

That needs no hardware and changes no sound. The answer shows that the saw, not the music, uses up nearly all of the day's noise dose.

## Connect your client

### Claude Desktop

Open **Settings, Developer, Edit Config** and merge this into the file:

```json
{
  "mcpServers": {
    "garage-audio-ops": {
      "command": "/path/to/garage-audio/.venv/bin/python",
      "args": ["-m", "garage_audio.ops_mcp", "--config", "/path/to/ops-config.json"],
      "cwd": "/path/to/garage-audio"
    }
  }
}
```

If `mcpServers` already exists, add only the inner entry. Then quit Claude Desktop completely and start it again.

### Cursor

Put **the same JSON** in `.cursor/mcp.json` for one project, or in `~/.cursor/mcp.json` for all of them. Then check in the MCP
settings that the server is on and lists its tools. Cursor may limit how many tools the model sees at once; if one is missing, switch
off tools you do not need.

For Claude Code, see the [client setup page](guides/mcp-client-setup.md#claude-code).

### Server on another computer

Let the client start the server through SSH. No MCP port is opened. Test the key first with
`ssh -T -o BatchMode=yes <user>@<audio-host> true`, which must not ask for anything.

```json
{
  "mcpServers": {
    "garage-audio-ops": {
      "command": "ssh",
      "args": [
        "-T", "-o", "BatchMode=yes", "<user>@<audio-host>",
        "exec /path/to/garage-audio/.venv/bin/python -m garage_audio.ops_mcp --config /path/to/ops-config.json"
      ]
    }
  }
}
```

The paths are those of the audio host.

### Add everyday control

The `garage-audio` server plays music and controls the running stack. Let the command line write its entry:

```sh
garage-audio mcp-config --client claude-desktop --ssh-host '<user>@<audio-host>'
garage-audio mcp-config --client cursor --ssh-host '<user>@<audio-host>'
```

This prints JSON and changes no file. Two things to know before you add it:

- **It has no read-only mode.** Whoever can use it controls the system, inside the fixed limits.
- It runs `docker exec` over SSH. That access is equivalent to root on the audio host.

### Your own MCP client

Any client that speaks MCP over stdio works. With the Python SDK, which `requirements.lock` installs:

```python
import asyncio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = StdioServerParameters(
    command="/path/to/garage-audio/.venv/bin/python",
    args=["-m", "garage_audio.ops_mcp", "--config", "/path/to/ops-config.json"],
    cwd="/path/to/garage-audio",
)

SHOP_DAY = {
    "target_spl_dba": 75,
    "segments": [
        {"label": "table saw", "minutes": 30, "preset": "table_saw", "hearing_protection_nrr": 25},
        {"label": "cleanup with music", "minutes": 60, "preset": "idle_garage", "music_dba": 72},
    ],
}


async def main():
    async with stdio_client(SERVER) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = (await session.list_tools()).tools
        print(len(tools), "tools")
        result = await session.call_tool("noise_exposure_plan", SHOP_DAY)
        print("refused" if result.isError else "ok", result.structuredContent)


asyncio.run(main())
```

**A successful call is not a safe plan.** This one succeeds and returns `safe: false`, because the saw is too loud. Show people the
verdict, not only the status.

Both servers also offer HTTP on loopback, always with a bearer token: see [ops MCP over HTTP](guides/mcp.md#ops-mcp-over-http). Without an
MCP library, use [raw JSON-RPC](guides/agent-integration.md#raw-json-rpc).

### Home Assistant and the REST API

**There is no native Home Assistant integration**, add-on, webhook receiver or built-in MQTT. What exists is the dashboard's HTTP API, an
[example package](../examples/home-assistant/garage_audio_packages.yaml) and an optional MQTT script. The package has not been loaded in
a real Home Assistant yet, so a report from you would be valuable.

| Endpoint | Use |
|---|---|
| `GET /healthz` | Is the web server up? No login; says nothing about audio |
| `POST /api/login` | Exchange the dashboard token for a session cookie and a CSRF token |
| `GET /api/status` | State, readiness, and time left under the play cap |
| `POST /api/operations` | Run one operation: `{"operation": "...", "args": {...}}` |

Log in and apply the quiet scene. The token stays in a private file, out of your shell history:

```sh
BASE=http://garage-audio.example.local:8098
TOKEN_FILE=/path/to/dashboard-token   # mode 600
umask 077
JAR=$(mktemp)
CSRF=$(python3 -c 'import json, sys; print(json.dumps({"token": open(sys.argv[1]).read().strip()}))' "$TOKEN_FILE" |
  curl -fsS -c "$JAR" -H "Origin: $BASE" -H 'Content-Type: application/json' --data-binary @- "$BASE/api/login" |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["result"]["csrf"])')
curl -fsS -b "$JAR" -H "Origin: $BASE" -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  --data '{"operation": "scene_apply", "args": {"id": "late_night"}}' "$BASE/api/operations"
rm -f "$JAR"
```

- **Check `ok` in the reply.** A refused operation still answers HTTP 200.
- The address must be listed in `GARAGE_APP_AUTHORITIES` on the audio host, or you get `host_rejected`.
- A session lasts one hour. The [Home Assistant guide](guides/home-assistant-and-webhooks.md#install-the-package) has a login script that
  renews it, and the steps to install the package.
- Never expose the dashboard to the internet.

With the package installed, a door or a clock can change the scene:

```yaml
automation:
  - alias: Garage - quiet scene at ten
    triggers:
      - trigger: time
        at: "22:00:00"
    actions:
      - action: rest_command.garage_audio_scene_apply
        data:
          scene_id: late_night
```

Let Home Assistant lower, change or stop the sound, and leave Play to a person. An automation cannot see who has an ear at the tweeter.

## Four workflows for a real shop

Paste the prompts as they are and change the details. Turn on only what a workflow needs.

| Workflow | Server | Needs |
|---|---|---|
| [Friday night](#1-friday-night-workshop-mode) | `garage-audio` | Running stack, Music Assistant |
| [Calibration and boom](#2-calibration-sweep-and-boom-tame) | `garage-audio-ops` | Worker mode, a measurement microphone, `allow_write` and `allow_measure` |
| [Distortion](#3-find-out-why-a-speaker-distorts) | `garage-audio-ops` | The read-only steps need no switch |
| [Quiet hours](#4-quiet-hours-that-hold) | `garage-audio` | Running stack, Music Assistant, something that calls every minute |

### 1. Friday night workshop mode

> It's Friday night in the shop. Check that the system is ready, apply the `garage_party` scene, set the volume to 35, find a classic soul
> playlist and play it. Stop after three hours. Tell me before you make sound.

| Step | Tool | Detail |
|---|---|---|
| Is it ready? | `system_status` | Stop here if something is wrong |
| What would change? | `scene_preview` | `{"id": "garage_party"}` |
| Set the mood | `scene_apply` | Cuts 2.5 dB around 500 Hz; volume ceiling of 85 |
| Start gently | `audio_volume_set` | `{"level": 35}` |
| Find music | `playback_search` | `{"query": "classic soul", "media_types": ["playlist"]}` |
| Play | `playback_play` | The `uri` from the search |
| Do not run all night | `playback_sleep_timer_set` | `{"minutes": 180}` |

**The order matters.** A scene that changes the EQ stops the music, so apply it before Play. It also replaces a measured room correction;
`scene_revert` brings that back. The scene lowers a volume above 85 once and does not hold it there. The timer is lost if the dashboard
restarts, but the 4-hour cap still applies.

### 2. Calibration sweep and boom tame

This is where an agent shines: it keeps track of positions, channels and quality checks while you hold the microphone. New to measuring?
Read the [DIY acoustic measurement guide](DIY_ACOUSTIC_MEASUREMENT_GUIDE.md) first. The server also needs its
[measurement setup](ops-mcp-measurement.md#normal-journey), and worker mode for the path below.

> Help me tame the boom at my bench. Guide me through a measurement of left and right. Wait for my "ready" at every microphone position and
> before every sound. Then propose at most three cuts between 30 and 200 Hz, with no boost. Show me the preview and wait for my OK before
> you apply anything.

1. **Prepare.** `tuning_status`, `measure_calibration_status`, then `measure_session_start` with
   `{"channels": ["left", "right"], "positions": 6}`: the main position and 6 around it. Nothing plays yet.
2. **Measure each position.** You place the microphone. The agent calls `measure_session_confirm_placement` and `measure_noise_check`,
   at the first position `measure_level_check` per channel, then `measure_sweep` per channel and `measure_session_advance`.
   `measure_abort` stops a run at any time.
3. **Average.** `measure_session_finish` stores one average per channel.
4. **Look for the boom.** `room_compare_to_target`, and `room_modes` if the room's dimensions are stored. A peak that lines up with a room mode is a good
   candidate for EQ. A narrow dip usually is not: move the speaker or the seat instead.
5. **Propose cuts.** `room_propose_peq`, once per averaged measurement:

   ```json
   {"measurement_id": "<id from measure_session_finish>", "freq_min_hz": 30, "freq_max_hz": 200, "max_filters": 3, "max_boost_db": 0}
   ```

6. **Review and apply.** `room_preview_yaml`, your OK, then `room_apply_correction`. The music stops; press Play again.
7. **Prove it.** Press Stop, because a sweep is refused while music plays. Repeat `measure_sweep` at one of the positions with
   `"bypass_correction": false`, and compare it with the earlier sweep from that same position, not with the average. Then listen. If it is
   not better, `room_revert_correction` with the `worker_proposal_id` from step 6 undoes it.

The improvement in a proposal is a prediction from filter math. Only the second sweep and your ears can confirm it.

### 3. Find out why a speaker distorts

> The right speaker sounds crunchy on loud songs. Investigate with read-only tools first: no sound and no changes. Separate what you
> measured from what you guess, and give me the cheapest physical check first.

1. **Turn it down.** Distortion at high level can mean a clipping amplifier, which can destroy a tweeter.
2. **Read the state.** `get_status`, `dsp_get_filters`, and `get_recent_logs` with `{"errors_only": true}`. `diagnostics_analyze` finds
   the cause of *silence*, not of distortion, but it also shows faults in the stack.
3. **Check the levels.** `gain_staging_analyze` compares DAC, amplifier and speaker. `limiter_simulate` shows how hard a driver works
   behind its limiter, and `amp_match_evaluate` checks the load. They calculate from what you enter; they do not hear anything.
4. **Swap the sides.** With everything powered off, swap the left and right speaker cables at the amplifier. If the crunch stays with
   the speaker, suspect the speaker or its cable. If it stays with the amplifier channel, look upstream.
5. **Measure, if you want numbers.** With a microphone and `allow_measure`, `measure_sweep` reports 2nd and 3rd harmonic distortion.
   Compare left and right at the same *low* level, and stop if it sounds wrong.

The protection limiter is a clipper: when it works hard, it distorts too. **Turning down is the fix; a higher ceiling is not.** More:
[sound troubleshooting](guides/sound-troubleshooting.md).

### 4. Quiet hours that hold

> Create a quiet-hours rule called "Weeknights": Sunday to Thursday, 22:00 to 07:00, at most 30 % volume, with the `late_night` scene.
> Then do a dry run and tell me what would happen right now.

The agent saves the rule with `schedule_save`:

```json
{"id": "weeknight", "name": "Weeknights", "days": ["sun", "mon", "tue", "wed", "thu"],
 "start_hhmm": "22:00", "end_hhmm": "07:00", "max_volume_pct": 30, "scene_id": "late_night"}
```

`schedule_evaluate` with `{}` is the dry run. For silence instead of a ceiling, use `"action": "stop_playback"`.

**Saving a rule does not enforce it.** Nothing runs by itself. Something must call `schedule_evaluate` with `{"apply": true}` regularly,
for example every minute. A chat client is the wrong tool for that; use a scheduler. In Home Assistant, copy
`garage_audio_scene_list` from the package under a new name, such as `garage_audio_quiet_hours`, and change its payload:

```yaml
payload: '{"operation": "schedule_evaluate", "args": {"apply": true, "timezone": "Europe/Berlin"}}'
```

Then call it from an automation with a `time_pattern` trigger and `minutes: "/1"`. Use your own time zone; containers often run in UTC.

- Volume raised during the window is lowered again at the next call. Between calls, anyone can turn it up.
- Applying the scene for the first time can stop the music.
- Nothing is restored in the morning. Use `scene_revert`, and set the volume yourself.
- 30 % is a player setting, not a sound level. Walk to the property line once and listen.

All rules and fields: [quiet hours](playback-schedules.md).

## Why autonomy is safe by design

By default, an agent may change the sound **without asking you**. That is deliberate, and it is reasonable only because the model is not
what protects the speakers. On the supported Docker stack, one process opens the DAC: the device worker. It builds the signal graph itself,
checks it, and refuses what is out of bounds, whether the request came from an agent, a script or the dashboard.

A persuasive prompt, a hallucinated number or a malicious track title all meet the same checks.

| Bound | Value | What the code does |
|---|---|---|
| **EQ only cuts** | -12 to 0 dB, at most 6 filters per speaker | Refuses a boost |
| **Limiter always on** | -12 to -0.1 dBFS, default -1 | Last step on every routed output. No tool moves it; only the owner's root-owned policy does |
| **Measurement ceiling** | Peak of -12 dBFS | Refuses a louder signal. Without a policy file the cap is -18 |
| **Speaker-identify tones** | -20 dBFS | Refuses a louder tone |
| **Bi-amp tweeter high-pass** | At least 800 Hz | Refuses to open the DAC without it. The owner can only raise the floor |
| **Delay, subs included** | 0 to 20 ms | Refuses negative or longer delays |
| **Playback cap** | 4 hours from the start | Stops the music. A pause does not extend it |

The names and files behind each row are in the [safety invariants](guides/safety-invariants.md#the-table). Please audit them.

### The fine print

- **These bounds are for the Docker stack.** In *legacy mode* the ops server writes to a CamillaDSP that you built yourself. There, a
  boost of up to 6 dB is possible if the owner sets `require_approval: true`, configures it **and** a human approves as root. The owner
  can also allow delays up to 50 ms. The server refuses to remove or weaken an active limiter, but does not add one that you left out.
- **Planners have their own ranges.** A multi-sub plan may use up to 25 ms of delay and a zone plan up to 1000 ms. The live worker still
  refuses more than 20 ms per speaker or sub.
- **A bass shelf in a target curve may be positive.** It describes the response you aim for, not a filter. In worker mode the
  filters that follow from it are still cuts.
- **4 hours is not a daily limit.** A new Play after a stop starts a new 4 hours.
- **800 Hz is a floor, not a recommendation.** Many tweeters need far more. Use the data sheet.

### What stays your job

**dBFS is not loudness.** The code bounds the digital signal. It does not know your amplifier's gain, your speakers or how close you stand.

- **Protect your hearing.** An agent can set the volume to 100. Set the amplifier so that full volume is still safe, and wear
  protection near tools instead of playing over them. See the [hearing guide](guides/hearing-safety-and-noise-dose-guide.md).
- **Check the wiring** before the first sound, above all on a bi-amp system. Software cannot see swapped cables.
- **Protect ported subs.** The worker does not know that a box has a port. Check its subsonic filter with `limiter_design`.
- **Stay in the room** for sweeps and tones, with a hand near the amplifier. The server does not verify that you said "ready".
- **Guard access.** Tokens, SSH keys and Docker access are the real front door. Never paste a token into a chat.
- **Mind your data.** Room names, notes, track titles and log lines in tool results normally go to your client's AI provider.

There has been no independent safety review.

### Give trust in steps

| Step | Ops server configuration | The agent can |
|---|---|---|
| 1. Advisor | All three switches `false` | Inspect, plan and explain |
| 2. Tuner | `allow_write: true` | Also change EQ and scenes, and restart the stack |
| 3. Measurer | Also `allow_measure: true` | Also play sweeps and tones |
| 4. Operator | Also `allow_playback: true` | Also start music and set the volume |

Prefer a human in the loop? `require_approval: true` makes a person approve each DSP change and measurement session as root on the audio
host. **These switches cover the ops server only.** For every client, the owner's
[tuning policy](../SECURITY.md#what-an-agent-can-do) can forbid DSP changes and measurements.

## When it does not work

| You see | Try |
|---|---|
| The client shows no server | Full paths, then a complete restart of the client. Run the `--check-config` command by hand |
| `write_disabled` | Working as configured: that switch is off |
| `calibration_required` | Install the microphone's calibration; `measure_calibration_status` names the next step |
| `verification_only_measurement` | The sweep included the correction, or was imported. Measure again with `bypass_correction: true` |
| `not_available_worker_mode` | A legacy tool on the Docker stack. The message names the replacement |
| `host_rejected`, `origin_rejected`, `csrf_rejected` | The REST address or headers: [what each one means](guides/home-assistant-and-webhooks.md#install-the-package) |
| No sound | Ask the agent to run `diagnostics_analyze`, then `diagnostics_remediate` with `{"dry_run": true}` |

## Your turn

1. **Try the [quickstart](#quickstart-connect-read-only).** A laptop is enough; you risk nothing and need no speakers. For the whole system, take the
   [project quickstart](guides/quickstart.md).
2. **Connect your first MCP client** and ask it one real question about your room, your amplifier or your ears.
3. **Share your agent workflow in [GitHub Discussions](https://github.com/blankenshipz/garage-audio/discussions).** Post the prompt, the
   client, the tools it called, and what surprised you. Leave out tokens, addresses and serial numbers.

Failed attempts are welcome too. "Cursor could not find the tool" or "the Home Assistant package needed this change" is exactly what the
next person needs. If this guide saved you an evening, star the repository so that they can find it.

**Keep going:** [prompt library](guides/agent-prompt-library.md) · [more agent workflows](guides/agent-workflows.md) ·
[every MCP tool](guides/mcp.md) · [scenes and automation recipes](guides/scenes-and-automation-recipes.md)
