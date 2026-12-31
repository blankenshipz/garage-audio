# Let an AI agent run your shop audio

"Quiet music while I set up, and stop by itself at ten." An agent that is connected to Garage Audio can do that: choose the filters, check
the limiter, set the volume, start the music and tell you how to undo it. This page has four such jobs as files that you can check on any
computer in a minute.

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/agent-workflows/validate_examples.py --dry-run
```

That prints every tool call of all four workflows. It needs Python 3 and nothing else: no hardware, no token, no installation.

**Contents:** [Why an agent](#why-let-an-ai-agent-run-your-shop-audio) · [Use cases](#where-it-helps) ·
[Safety model](#direct-control-inside-hard-limits) · [Client setup](#connect-your-client) · [The four workflows](#the-four-workflows) ·
[Take part](#take-part)

## Why let an AI agent run your shop audio?

- **Your hands are busy.** Say what you want in a sentence, with gloves on or from the driveway.
- **It does the tedious part.** Reading back the limiter before every session is a good habit that people skip. An agent does not mind.
- **It explains itself.** Every call has typed arguments and a structured answer, so the agent can show what changed and how to undo it.
- **You keep your tools.** Garage Audio speaks [MCP](https://modelcontextprotocol.io/), so you bring the assistant you already use.
- **It cannot talk its way past the limits.** They are in the code, not in a prompt.

**How mature is this?** The limits and tools are tested in software. Limiter, bi-amp, subs and measuring have not been confirmed on real
speakers yet ([status](../README.md#status)). The four workflows were checked against the tool schemas, not run on a live system. If you
run one, [tell us how it went](#take-part).

## Where it helps

| Place | What you say | Start with |
|---|---|---|
| **Woodshop** | "Something quiet until the saw starts." | [Morning warm-up](#1-morning-workshop-warm-up) |
| **Two-car garage** | "I built new speakers. Help me not to blow the tweeters." | [Commissioning](#2-safe-commissioning-of-new-speakers) |
| **Driveway** | "Friends are here, the door is open, and the neighbors have a baby." | [Driveway mode](#3-driveway-hangout-mode) |
| **Home gym** | "Workout music for an hour, not louder than last time." | [Driveway mode](#3-driveway-hangout-mode), with your own scene, level and timer |
| **Any of them** | "Tell me in the morning if something is off." | [Nightly audit](#4-nightly-drift-and-health-audit) |

## Direct control, inside hard limits

There is no `sudo`, no approval record and no "are you sure?" between the agent and an ordinary change. It applies the change and reports the
readback. That is a deliberate choice: confirmation prompts that appear all day get clicked away. The protection is a set of bounds that no
tool can raise. A value outside is refused, not clamped.

| Bound | Value | Who enforces it |
|---|---|---|
| Protection limiter | Always on, -12 to -0.1 dBFS, default -1.0 | Device worker. Only the owner policy sets the level |
| EQ and trims | Cut-only | Device worker |
| Measurement signals | Peak at -12 dBFS or lower | Device worker |
| Speaker-identify tones | -20 dBFS or lower | Device worker |
| Bi-amp tweeter high-pass | Required, at least 800 Hz | Device worker. Without it, the DAC is not opened |
| Speaker and sub delay | 0 to 20 ms | Device worker |
| Playback | Stops 4 hours after the start | Device worker |
| Ported box needs a subsonic high-pass | At least 0.75 times the port tuning | **Planner only.** The worker does not know that a box is ported |

Four things to know before you rely on it:

- **These workflows are for worker mode**, the supported Docker stack. In
  [legacy mode](ops-mcp.md#two-modes-worker-docker-stack-and-legacy) there is no device worker, so no 4-hour cap, and the scenes cannot be
  applied.
- **No tool sets the limiter.** The workflows read it back and stop if it is wrong. The owner sets it in the
  [tuning policy](ops-mcp.md#human-approval).
- **The limits bound the digital signal, not the loudness.** The system has no level meter and does not know your amplifier. Sound levels in
  the plans are calculated from what you enter.
- **A DSP change stops playback** and takes effect at the next Play. So the workflows stop the music first, and start it last.

You can tighten it: the owner policy can switch off changes and measurements for every client, and the ops server can be
[read-only](guides/mcp-client-setup.md#2-write-a-read-only-configuration). All bounds with the code behind them:
[safety invariants](guides/safety-invariants.md).

## Connect your client

There are two servers. Three of the four workflows use both.

| Server | For | Used by |
|---|---|---|
| `garage-audio` | Playback, volume, scenes, DSP, tones and sweeps on the running system | Workflows 1, 2 and 3 |
| `garage-audio-ops` | Planners and host checks. Can be read-only | All four |

Replace `<user>`, `<YOUR_HOST>` and the paths. `<YOUR_HOST>` is the name of the audio host in your SSH configuration. **Never commit your
values.** Over SSH there is no token in the file: your SSH key is the credential. Key-based login has to work without a prompt.

**For the workflows here, the ops configuration needs `worker.url` and `worker.token_file`**
([configuration](ops-mcp.md#configuration)). `allow_write`, `allow_playback` and `allow_measure` can all be `false`, because these
workflows only read and plan on that server.

### Claude Desktop

Open **Settings, Developer, Edit Config**, add this, and restart the application:

```json
{
  "mcpServers": {
    "garage-audio": {
      "command": "sh",
      "args": ["/absolute/path/to/garage-audio/scripts/dashboard-mcp"],
      "env": {"GARAGE_HOST": "<user>@<YOUR_HOST>"}
    },
    "garage-audio-ops": {
      "command": "ssh",
      "args": ["-T", "-o", "BatchMode=yes", "<user>@<YOUR_HOST>",
               "exec /opt/garage-audio/.venv/bin/python -m garage_audio.ops_mcp --config /absolute/path/to/ops-config.json"]
    }
  }
}
```

`scripts/dashboard-mcp` runs `docker exec` on the audio host. The SSH user therefore needs access to Docker, which is
[equivalent to root there](guides/mcp.md#over-stdio-default).

### Cursor

The same entries work in `.cursor/mcp.json` or `~/.cursor/mcp.json`. With the
[HTTP transport](guides/mcp.md#over-http) and an SSH tunnel, the tokens can come from environment variables:

```json
{
  "mcpServers": {
    "garage-audio": {
      "url": "http://localhost:8770/mcp",
      "headers": {"Authorization": "Bearer ${env:GARAGE_MCP_TOKEN}"}
    },
    "garage-audio-ops": {
      "url": "http://localhost:8766/mcp",
      "headers": {"Authorization": "Bearer ${env:GARAGE_OPS_MCP_TOKEN}"}
    }
  }
}
```

```sh
ssh -N -L 8770:localhost:8770 -L 8766:localhost:8766 '<user>@<YOUR_HOST>'
```

Expanding `${env:...}` is a feature of Cursor. Check its documentation if the server answers `401`.

### Any other MCP client

| Setting | `garage-audio` | `garage-audio-ops` |
|---|---|---|
| Command over stdio | `sh /absolute/path/to/garage-audio/scripts/dashboard-mcp`, with `GARAGE_HOST` set to `<user>@<YOUR_HOST>` | `ssh -T -o BatchMode=yes <user>@<YOUR_HOST> "exec ... -m garage_audio.ops_mcp --config ..."`, as above |
| HTTP through the tunnel | `http://localhost:8770/mcp` | `http://localhost:8766/mcp` |
| HTTP header | `Authorization: Bearer <token>`, from a private file or variable | The same, with its own token |

Claude Code, a server on the same computer, and fixes for connection problems: [MCP client setup](guides/mcp-client-setup.md).

**First test:** ask *"Call `system_status` on garage-audio and `get_ops_config` on garage-audio-ops. Change nothing."*

## The four workflows

Give your agent the file and this instruction:

> Follow the steps of this file in order. After each call, check `verify` against the result. If a check fails, do what `on_fail` says and
> tell me. Ask me before you use example values for my speakers.

Both servers list many tools. If your client limits their number, allow the ones that the file uses.

### 1. Morning workshop warm-up

[`01-morning-workshop-warmup.json`](../examples/agent-workflows/01-morning-workshop-warmup.json): quiet music that does not sound thin.

> Start quiet workshop music. Use cuts only, keep the volume at 15, check the limiter before you play, and stop by yourself after two hours.

1. **Look.** `system_status`, then `dsp_status`: the limiter has to be at -1.0 dBFS or lower.
2. **Plan.** `loudness_contour_plan` calculates what the ear loses at 62 dB compared with 78 dB, and restores the balance by cutting the
   midrange. The bass is not boosted.
3. **Prepare in silence.** `playback_stop`, `audio_volume_set` to 15, then `scene_save`, `scene_preview` and `scene_apply`.
4. **Check again and play.** `dsp_status`, `playback_sleep_timer_set` with 120 minutes, `playback_play`, `playback_status`.

**The plan is not copied one to one.** It uses high shelves below 1000 Hz, which the worker refuses. The filters in the scene are fitted to
the planned curve, within about 0.4 dB RMS from 63 Hz up. For other levels, repeat the fit.

**Go back** with `scene_revert`. That also restores a measured room correction, which the scene replaces.

### 2. Safe commissioning of new speakers

[`02-safe-new-speaker-commissioning.json`](../examples/agent-workflows/02-safe-new-speaker-commissioning.json): the evening on which most
tweeters die, with a gate before the first sound.

> Commission my new bi-amped speakers. Ask me for the data sheet values first. Do not make a sound until the tweeter high-pass, the subsonic
> filter and the limiter are read back.

1. **Plan.** `hardware_inspect`, `crossover_plan_generate`, and `limiter_design` for the ported woofer and for the tweeter.
2. **Protect.** `audio_layout_apply` with the tweeter high-pass at 2500 Hz, then `audio_speaker_align_set` to bring the tweeters down 12 dB.
3. **The gate.** `dsp_status` has to show the limiter, the tweeter high-pass and a subsonic filter of at least 36 Hz. If one is missing, the
   agent stops here.
4. **Identify.** `speaker_identify` on each driver at -40 dBFS. The ceiling is -20. You say which speaker you heard.
5. **Measure.** `measurement_start` for each side at -30 dBFS. The ceiling is -12. It plays the sweep and does not record it: use REW, or the
   [guided measurement](ops-mcp-measurement.md) of the ops server.
6. **Save.** `dsp_snapshot_save` keeps the result.

**You do two things yourself**, because no tool can: name the bi-amp layout and outputs in the owner device policy, and set
`protection.mains_highpass_hz` for the ported woofers in the tuning policy. The limiter is one setting for all outputs. If the plan
recommends a lower ceiling than the live one, as it does for the example tweeter, the agent tells you and you decide.

**The numbers are an example.** 800 Hz is the lowest corner that the code accepts, not a recommendation. Use your data sheets, and read the
[bi-amp guide](guides/active-biamp-crossover-guide.md) first. The bi-amp layout has no subwoofer output; for a ported sub in a 2.1 system,
check `protection.sub_highpass_hz` in the same way.

### 3. Driveway hangout mode

[`03-driveway-hangout-mode.json`](../examples/agent-workflows/03-driveway-hangout-mode.json): the door is open, and the bass should not
cross the street.

> We are opening the garage door. Switch to a driveway scene with less deep bass for the neighbors, check that the speakers can do 82 dB at
> 5 m without clipping, start at volume 40, and stop after four hours at the latest.

1. **Budget.** `spl_headroom_budget` says whether amplifier and speakers reach the level cleanly, and `noise_exposure_plan` whether four
   hours of it fit into the daily noise dose.
2. **Switch.** After `playback_stop`, a custom scene takes 4 dB off the mains below about 100 Hz and 6 dB off the sub below about 60 Hz, sets
   the sub trim to -6 dB or lower, and has a volume ceiling of 55.
3. **Check and play.** The limiter is read back, the timer is set to 240 minutes, and the music starts at volume 40.

**What is a hard limit here, and what is not?** The limiter and the 4-hour cap hold whatever anybody does. The volume ceiling works once, when
the scene is applied; a guest can still turn it up. The sound level is a calculation, so check it with a meter at the property line. More:
[neighbor noise and open doors](guides/neighbor-noise-and-open-door.md).

### 4. Nightly drift and health audit

[`04-nightly-drift-health-audit.json`](../examples/agent-workflows/04-nightly-drift-health-audit.json): seven read-only calls and a short
report in the morning.

> Run the nightly audio audit. Only read. Report each failed check with its value, and say what could not be checked. Repair nothing.

1. **Rights.** `get_ops_config` shows whether the server itself is read-only.
2. **DAC and stack.** `get_status` and `diagnose` report the device worker, which owns the DAC, and the recovery state.
3. **Protection.** `tuning_status` has to show a limiter between -12 and -0.1 dBFS. `dsp_get_config` gives the accepted configuration.
4. **Lint.** `dsp_lint_check` looks for boosts, missing limiters, and missing tweeter and subsonic filters.
5. **Drift.** `acoustic_history_drift` compares the newest stored measurement with the reference.

**The lint judges the configuration in the file, not the live one.** In worker mode the raw live graph is private. Replace the example with
the reference of your own system. **The drift check needs stored measurements**, and does not take a new one.

**To run it every night**, let a scheduler start an MCP client; Garage Audio does not run the file by itself. This is a sketch for Claude Code
that we have not tested. The connection should be [read-only on the server](guides/mcp-client-setup.md#2-write-a-read-only-configuration):

```sh
# crontab: 30 3 * * *  /absolute/path/to/nightly-audit.sh
cd /absolute/path/to/garage-audio || exit 1
claude -p "Follow examples/agent-workflows/04-nightly-drift-health-audit.json step by step. Only read. Report failed checks." \
  --mcp-config /absolute/path/to/mcp.json --allowedTools "Read,mcp__garage-audio-ops" > /absolute/path/to/audit-report.txt
```

The answers go to your AI provider, and can contain log lines and device names.

## Change one, and see what is refused

Set a `gain` to `3`, or a sweep to `-11`, and run the validator again: it fails and names the step. It judges the arguments of each call, so a
friendly description does not help an unsafe value. `--self-test` tries 28 such edits. The rules are in the
[README of the examples](../examples/agent-workflows/README.md#what-every-workflow-must-respect).

## Take part

- **You ran a workflow?** Say what worked and what did not in an [issue](https://github.com/blankenshipz/garage-audio/issues), with your DAC,
  amplifier and layout. Reports from real speakers are what this project needs most. Leave out addresses, host names and tokens.
- **You have your own?** Gym, band practice, paint booth: [add it](../examples/agent-workflows/README.md#add-your-own) and open a
  [pull request](https://github.com/blankenshipz/garage-audio/pulls). [How to contribute](../CONTRIBUTING.md).
- **A limit can be passed?** Report that [in private](../SECURITY.md#reporting-a-vulnerability), not in an issue.

## Related

- [What an agent can help you do](guides/agent-workflows.md) and the [agent prompt library](guides/agent-prompt-library.md)
- [Every tool of both servers](guides/mcp.md), and [agent tools](agent-tools.md)
- [Listening scenes](listening-scenes.md) and [playback schedules](playback-schedules.md)
- [Commissioning runbook](guides/commissioning-runbook.md)
