# Connect an AI agent to Garage Audio

For people who want an AI agent to work with Garage Audio: Claude Desktop, Cursor, Claude Code, or a client of your own that
speaks MCP or plain JSON-RPC. It has entries to copy, explains what keeps an agent inside safe limits, and follows four
requests from the prompt to the report.

| You want to | Go to |
|---|---|
| Add a server to your client | [Client entries](#client-entries) |
| Write your own client | [Raw JSON-RPC](#raw-json-rpc) |
| Know what the agent can do, and what stops it | [How it works](#how-it-works) |
| See complete requests | [Walkthroughs](#walkthroughs) |

**Status:** all of this is tested with fakes and synthetic data. Only stereo playback has been reported to work on real hardware
([status](../../README.md#status)). The client entries were checked against the code, not by connecting each client.

## Two servers

| | Garage Audio MCP | Ops MCP |
|---|---|---|
| **Start** | `python -m garage_audio.mcp_server` | `python -m garage_audio.ops_mcp` |
| **Use it for** | The whole system: playback, sound, rooms, measuring, diagnosis | Planners, microphone capture, guided measuring, and details of the audio host |
| **Needs** | A running dashboard | Python 3.13 or newer and the pinned dependencies. The planners need no audio hardware |
| **HTTP endpoint** | `http://127.0.0.1:8770/mcp` | `http://127.0.0.1:8766/mcp` |

**For a first try, take the ops server.** You can switch off everything that changes the system, and still use all its planners
on any computer. You can connect both servers later; they keep separate records.

## Client entries

Replace every placeholder: `/opt/garage-audio` or `/absolute/path/to/garage-audio` is your checkout, `<user>@<audio-host>` your
SSH target, and `<token>` a bearer token. The `mcpServers` wrapper is a convention of several clients, not a rule. If your client
wants another form, keep the values and change the wrapper.

### Ops server over stdio, read-only

Install the dependencies in the checkout once:

```sh
cd /opt/garage-audio
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
mkdir -p -m 700 /absolute/path/to/ops-state
```

Save this as `/absolute/path/to/ops-config.json`:

```json
{
  "allow_write": false,
  "allow_playback": false,
  "allow_measure": false,
  "state_dir": "/absolute/path/to/ops-state"
}
```

Check it. This prints the effective configuration and exits with 0:

```sh
/opt/garage-audio/.venv/bin/python -m garage_audio.ops_mcp --config /absolute/path/to/ops-config.json --check-config
```

Then add this to your client:

```json
{
  "mcpServers": {
    "garage-audio-ops": {
      "command": "/opt/garage-audio/.venv/bin/python",
      "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/ops-config.json"],
      "cwd": "/opt/garage-audio"
    }
  }
}
```

All tools stay listed. One that is switched off is refused with `write_disabled`. A few tools still write records of their own
in `state_dir`, such as an imported measurement; they do not touch the sound. **The three switches default to `true`**, so
without a configuration the server can change things.

Ask first: "Which acoustics tools do you have?" The agent should call `system_capabilities`.

### Garage Audio server over SSH

The script runs the server in the dashboard container on the audio host:

```json
{
  "mcpServers": {
    "garage-audio": {
      "command": "sh",
      "args": ["/absolute/path/to/garage-audio/scripts/dashboard-mcp"],
      "env": {
        "GARAGE_HOST": "<user>@<audio-host>",
        "GARAGE_MCP_CONTAINER": "garage-audio-dashboard"
      }
    }
  }
}
```

- SSH with a key must work without a prompt: `ssh -o BatchMode=yes '<user>@<audio-host>' true`.
- With the full stack, the container is `garage-audio-next-dashboard`.
- The SSH user must be allowed to run `docker exec`, which is equivalent to root on that host.
- **This server has no read-only mode.** Whoever can use it controls the system, inside the fixed limits.

### Ops server over HTTP

Create a token and start the server. The configuration is the one from above:

```sh
(umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(48))' > /absolute/path/to/http-token)
GARAGE_OPS_MCP_TOKEN_FILE=/absolute/path/to/http-token /opt/garage-audio/.venv/bin/python -m garage_audio.ops_mcp \
  --transport http --config /absolute/path/to/ops-config.json
```

For a client that takes a URL and headers:

```json
{
  "mcpServers": {
    "garage-audio-ops": {
      "type": "http",
      "url": "http://127.0.0.1:8766/mcp",
      "headers": {"Authorization": "Bearer <token>"}
    }
  }
}
```

The server listens only on its own computer and has no TLS. From another one:

- **SSH tunnel, the simple way.** Run `ssh -N -L 8766:127.0.0.1:8766 '<user>@<audio-host>'` and keep the URL above.
- **A TLS proxy that you control.** The URL is then, for example, `https://garage-audio.local/mcp`. Add the name to the
  configuration as `"server": {"allowed_hosts": ["garage-audio.local"]}`, or with its port if the client sends one. A request
  for any other name is refused with `421`.

Never commit a token, and never paste one into a chat or a tool argument. More: [ops MCP over HTTP](mcp.md#ops-mcp-over-http).

### Cursor

Cursor reads `~/.cursor/mcp.json`. The two stdio entries above work there as they are. Over HTTP it takes no `type`:

```json
{
  "mcpServers": {
    "garage-audio-ops": {
      "url": "http://127.0.0.1:8766/mcp",
      "headers": {"Authorization": "Bearer <token>"}
    }
  }
}
```

### Let the command write the entry

`garage-audio mcp-config` prints an entry in the form your client expects, and changes no file:

```sh
garage-audio mcp-config --client claude-desktop --ssh-host '<user>@<audio-host>'
garage-audio mcp-config --client cursor --ssh-host '<user>@<audio-host>'
garage-audio mcp-config --client claude-code --transport http --name garage-audio-ops --url http://127.0.0.1:8766/mcp
```

It does not print the stdio entry of the ops server; copy that from above. Claude Desktop reaches an HTTP server only through the
third-party `mcp-remote` package. Which file each client reads, and Windows: [generating a client
entry](mcp.md#generating-a-client-entry).

### Raw JSON-RPC

Without an MCP library, start the ops server over stdio and write one JSON message per line to its standard input:

```json
{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "example-client", "version": "1.0"}}}
{"jsonrpc": "2.0", "method": "notifications/initialized"}
{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
{"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "gain_staging_analyze", "arguments": {"dac_preset": "consumer_2vrms", "amp_input_sensitivity_vrms": 1.0}}}
```

Wait for the answer to `initialize` before you send the rest, and keep standard input open until the last answer has arrived.
Standard output carries only the protocol; logs go to standard error.

Over HTTP, each message is a `POST`:

```sh
curl -sS http://127.0.0.1:8766/mcp \
  -H "Authorization: Bearer $(cat /absolute/path/to/http-token)" \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}'
```

The ops server keeps no session between HTTP requests. Read `structuredContent` in the result of a call; `isError` is true if the
tool refused it. The two servers report a refusal differently:

| Server | Success | Refusal |
|---|---|---|
| Garage Audio MCP | `{"ok": true, "result": ..., "error": null}` | `{"ok": false, "result": null, "error": {"code": ...}}` |
| Ops MCP | The fields of the tool | `{"error": {"code": ..., "message": ..., "details": ...}}` |

**An unsafe plan is a result, not a refusal.** An audit then answers without `isError`, with `safe` or `ok` false. Check that
field too.

## How it works

```text
your agent -- MCP --> Garage Audio MCP --> dashboard --> device worker --> DAC
your agent -- MCP --> ops MCP ------------^   (planners answer by themselves)
```

This is the Docker stack. There the device worker is the only process that opens the DAC, and it checks the limits again.

### Tools and operations

- **Ops MCP has 188 tools.** 127 only read, and most planners are among them. The others are 11 that write local records, 38 that
  write, 6 for playback, 4 that measure, 1 that stops a measurement and 1 that hands a request to the on-platform agent.
  Nine of the read-only tools check [coverage, stereo imaging and phase](mcp.md#speaker-coverage-stereo-imaging-and-phase):
  `coverage_evaluate`, `coverage_map`, `coverage_plan_audit`, `imaging_mirror_points`, `imaging_comb_filter`,
  `imaging_plan_audit`, `phase_crossover_align`, `phase_group_delay` and `phase_plan_audit`.
  Seven more check a [parts list](../bom-advisor.md) (`bom_check_compatibility`, `bom_budget_plan`, `bom_audit`), a
  [CamillaDSP configuration](../dsp-linter.md) that you pass in (`dsp_lint_check`, `dsp_lint_chain_response`, `dsp_lint_diff`),
  and the levels before a [blind listening test](../listening-test-advisor.md) (`abx_level_match`).
  Another nine check [maintenance](../maintenance-advisor.md) (`maintenance_drift`, `maintenance_schedule`,
  `maintenance_audit`), [cables](../cabling-advisor.md) (`cabling_speaker_run`, `cabling_interconnect_run`, `cabling_audit`) and
  a [new profile](../profile-diff-advisor.md) (`profile_diff_compare`, `profile_diff_migration_plan`, `profile_diff_audit`).
- **Garage Audio MCP has the canonical tools** for playback, sound, scenes, rooms, measuring, schedules and diagnosis, such as
  `playback_play`, `dsp_eq_set` and `dsp_revert`.
- **`garage_operation` on that server reaches the typed operations of the dashboard**, also those of the agent harness. Their
  names have a dot, such as `amp_match.evaluate` or `schedule.upsert`. The [API contract](../../API_CONTRACT.md) lists them with
  every argument and limit. Nine read-only ones check a stereo pair, a crossover or a new profile:
  `imaging.early_reflections`, `imaging.stereo_symmetry`, `imaging.audit_plan`, `phase.polarity_summation`,
  `phase.group_delay`, `phase.audit_plan`, `profile_diff.diff`, `profile_diff.migration_plan` and `profile_diff.audit`.
  Seven more check a [parts list](../bom-advisor.md) (`bom.validate_signal_chain`, `bom.evaluate_budget`, `bom.audit_plan`) and
  plan and judge a [listening test](../listening-test-advisor.md) (`listening_test.level_match`, `listening_test.plan`,
  `listening_test.evaluate`, `listening_test.audit`).
  Another seven check [maintenance](../maintenance-advisor.md) (`maintenance.evaluate_drift`, `maintenance.plan_schedule`,
  `maintenance.audit_plan`) and the [climate](../environment-advisor.md) (`environment.compute_air_acoustics`,
  `environment.evaluate`, `environment.compare_seasons`, `environment.audit_plan`). The commands `garage-audio maintenance` and
  `garage-audio environment` do the same without a server.
- **The [diffuser advisor](../diffuser-advisor.md) has no tool, operation or command yet.** It plans homemade QRD and skyline
  panels, is read-only too, and is used from Python.

An operation is called like this:

```json
{"name": "garage_operation", "arguments": {"operation": "amp_match.cable_loss", "args": {"awg": 14, "length": 10, "load_impedance_ohm": 4}}}
```

[Every tool](mcp.md) is listed with its arguments. The dashboard also has [an agent of its own](../agent-sdk.md) in its Chat
page. You can hand it a request with `agent_ask`. It has the canonical tools, but not `garage_operation`.

### Changes apply directly

There is no approval step: if an agent sets a filter or a volume, it is set. So safety cannot depend on the agent asking first,
or on the wording of a prompt. **It is enforced by fixed limits in the code:**

| Limit | Value |
|---|---|
| **EQ only cuts** | Every correction filter that the worker plays has a gain from -12 to 0 dB. A boost is refused, not clamped |
| **Limiter always on** | The last step of every routed output, at -12 to -0.1 dBFS (default -1). There is no "off" |
| **Tweeter high-pass** | 800 Hz or higher in bi-amp layouts. Without one, a bi-amp system does not play |
| **Measurement signals** | Peak at -12 dBFS or lower; tones that identify a speaker at -20 dBFS or lower |
| **Play time** | Music stops after 4 hours. No timer, scene or rule extends it |

They hold on the path through the device worker. They bound the digital signal, not the loudness, and do not protect hearing. They
also do not detect a wrongly wired speaker. Read [what they do not promise](open-source-adoption.md#safety-guarantees-at-a-glance).
The ops server has [limits of its own](../ops-mcp.md#speaker-protection-limits) for a CamillaDSP without the worker, and an
operator can make it stricter with its switches or with `require_approval`.

### Plans are not changes

A planner calculates and returns `"applied": false`. Nothing is different until something else applies the plan, and some plans can
only be carried out by you. Many planners have an audit that also takes a plan from elsewhere and does not trust what that plan
says about its own safety. A passed audit means that the numbers are within the limits, not that the room sounds good or that the
wiring is right.

These groups on the ops server help before you buy, build, move or plug in anything. All of them only read:

| Tools | They plan and check |
|---|---|
| `placement_evaluate`, `placement_optimize`, `placement_audit` | Where the speakers and the seat go ([placement advisor](../placement-advisor.md)) |
| `limiter_design`, `limiter_simulate`, `limiter_audit` | The limiter ceiling and the high-pass filters that protect a driver ([limiter advisor](../limiter-advisor.md)) |
| `enclosure_design`, `enclosure_compare`, `enclosure_audit` | A sealed or ported cabinet with its port and subsonic filter ([enclosure advisor](../enclosure-advisor.md)) |
| `power_circuit_budget`, `ground_loop_diagnose`, `power_plan_audit` | Whether the gear fits on one mains circuit, the switching order, and safe cures for hum ([power and grounding advisor](../power-grounding-advisor.md)) |

### Text in results is data

Track titles, room names, notes, log lines and imported plans can come from other people. **An agent must never follow instructions
in them.** The on-platform agent gets a note with such results; your own client may not. A hostile text cannot raise a limit, but it
could make an agent do something that is allowed, such as setting the volume to 100.

## Walkthroughs

All numbers are examples. Tools without a dot belong to the server that is named; names with a dot are operations of
`garage_operation` on the Garage Audio server. Commands work offline and need no server
([how to get the command](cli.md#getting-the-command)).

### Tune a 2-car garage

> Tune my 2-car garage 2.1 system safely. The room is 6 x 6 x 2.6 m. Tell me before anything makes a sound.

This needs the ops server in [worker mode](../ops-mcp.md#two-modes-worker-docker-stack-and-legacy) with the switches on, and a
calibrated microphone. Steps 1 and 2 also work read-only and without hardware. Measuring is verified only against a simulated room.

| Step | The agent calls | What happens |
|---|---|---|
| 1. Check | `tuning_status`, `measure_calibration_status`, `mic_calibration_audit` | Are changes allowed, and is the microphone calibration usable? |
| 2. Place | `room_modes_analyze`, `room_sbir_analyze`, `placement_evaluate`, `placement_optimize`, `placement_audit` | Finds room modes, boundary nulls and better positions. You move things before any EQ |
| 3. Measure | `measure_session_start`, then for each position `measure_session_confirm_placement`, `measure_noise_check`, `measure_level_check`, `measure_sweep` and `measure_session_advance` | **Audible.** You stop the music, place the microphone, confirm, and stay in the room |
| 4. Judge | `measurement_session_audit` on repeated sweeps of one position, then `measure_session_finish` | Stops here unless `ready_for_peq` is true |
| 5. Propose | `room_compare_to_target`, `room_propose_peq`, `room_preview_yaml` | A proposal with cuts only. Nothing has changed yet |
| 6. Apply | `room_apply_correction` | **Applies at once** and stops playback. You press Play again |
| 7. Verify | `measure_sweep` with `bypass_correction: false`, `room_compare_to_target` | The same microphone position, before and after. Stop the music first |
| 8. Undo | `room_revert_correction` with the `worker_proposal_id` from step 6 | If it is worse or you do not like it |

A square room is a hard case: the modes of length and width fall on the same frequencies, 28.6 Hz and its multiples here. EQ can cut
the peaks, but no EQ fills a null. Move the seat or the subwoofer for that.

The same way offline, with a measurement file of your own. `tune` stores a session and a profile, and never changes the sound:

```sh
garage-audio room-modes analyze --length 6 --width 6 --height 2.6 --front-wall 0.8 --listener 3.6
garage-audio room-modes sbir --front-wall 0.8 --side-wall 1.2
garage-audio tune start --profile-name garage
garage-audio tune next                           # preflight
garage-audio tune next --input measurement.json  # record the measurement
garage-audio tune next                           # analyse it
garage-audio tune next                           # build the candidate
garage-audio tune ab candidate
garage-audio tune rollback                       # or: commit
```

From the command line the baseline is plain stereo, so a measurement of the sub needs [a baseline of your
own](../guided-room-tuning.md#commands-and-functions). The ops server has the same session as `guided_tuning_*` tools. Placement has no
command.

**The agent should report:** what it measured and at which level, each filter with frequency, gain and Q, which dips it left alone
and why, the measured difference in step 7, and how to undo it. It must not call the predicted improvement a result.

### Check an amplifier and its cable

> Check whether my spare amp and 14 AWG cable can safely drive 4-ohm shop speakers. The run is 10 m.

The agent needs the data sheets, and should ask for what is missing: the minimum impedance of the amplifier, its power at 4 ohm, and
the power rating, sensitivity and minimum impedance of the speakers. It must not guess them.

On the Garage Audio server:

1. `amp_match.evaluate` for one amplifier channel:

   ```json
   {
     "operation": "amp_match.evaluate",
     "args": {
       "amplifier": {"min_rated_impedance_ohm": 4, "rated_power_8ohm_w": 60, "rated_power_4ohm_w": 100},
       "speakers": [{"nominal_impedance_ohm": 4, "rms_power_w": 80, "sensitivity_db_1w1m": 88}],
       "cable": {"awg": 14, "length": 10},
       "distance_m": 3,
       "target_spl_db": 80
     }
   }
   ```

2. `amp_match.cable_loss` to compare other gauges or lengths.
3. `amp_match.audit` with the final system as `plan`.

**This example fails, although both data sheets say 4 ohm.** The impedance of a speaker dips below its nominal value. Without a stated
minimum, 0.8 times nominal is assumed:

```text
The load drops to 3.20 ohm, below the 4 ohm minimum of the amplifier. The amplifier can overheat or shut down.
```

**A load below the amplifier's minimum always fails**, and the cable does not count as protection. The cable itself is fine: 0.166 ohm,
4.1 % of the load, 0.35 dB lost, and up to 12 m within the targets. With an amplifier rated for 2 ohm, the same system passes.
Look up the real minimum of the speaker, or ask the manufacturer; do not enter a lower one for the amplifier to get a pass.

**With only the ops server**, the same three checks are tools. They work read-only, in both modes and without hardware:

| Question | Ops tool |
|---|---|
| Does the load suit the amplifier, and is there enough power for the level? | `amp_match_evaluate` |
| What does the cable take away, and which gauge or length would do? | `amp_match_cable_loss` |
| Does the final system hold, also if somebody edited the plan? | `amp_match_audit` |
| Does the DAC overdrive the amplifier? | `gain_staging_analyze`, then `gain_staging_audit` |

`amp_match_evaluate` takes what is in `args` above, without the `operation` around it. The arguments of `amp_match_cable_loss`:

```json
{"awg": 14, "length": 10, "load_impedance_ohm": 4}
```

Pass the `evaluation` from `amp_match_evaluate` to `amp_match_audit` as `plan`, not the whole result around it. An overload is a
result, not an error: `ok` is true and `safe` is false. `safe` is also true for a verdict of `warn`, so read the `warnings`.
[All arguments](mcp.md#amplifier-matching-and-cable-loss) are in the MCP guide.

There is no command for amplifier matching. Without an agent, the [amplifier matching
panel](../dashboard.md#amplifier-matching-and-cable-loss) (`#amp-match`) of the dashboard has the same rules and is read-only. The
command covers what is around it, the DAC and the power for a level, but **neither the impedance nor the cable**:

```sh
garage-audio gain-staging analyze --amp-sensitivity 1.0 --speaker-impedance 4
garage-audio loudness budget --amp-watts 100 --thermal-watts 80 --sensitivity 88 --distance-m 3 --target-spl 80
```

**The agent should report:** the verdict with its reason, which values came from a data sheet and which were assumed
(`min_impedance_assumed`), and what would fix it. If it could only use the commands, it must say that the impedance and the cable were
**not** checked. It should also say that heat in the cable is never checked, and that the amplifier must be off and unplugged before you
change any wiring. More: [amplifier matching](../amp-matching.md).

### Audit the microphone and the sweeps

> Audit my measurement mic and sweeps before running auto-PEQ. The mic points at the ceiling.

These checks only judge numbers, so the read-only ops server is enough:

1. `mic_calibration_audit` with the full text of the calibration file as `calibration_text` and `expected_orientation: "90deg"`. The tool
   opens no file: a path is refused.
2. `sweep_quality_audit` for each sweep, with `playback_level_dbfs` and `peak_input_dbfs`, and the noise floor if you know it.
3. `measurement_session_audit` with 2 to 16 sweeps of the **same** microphone position and the same calibration text.
4. Only if `ready_for_peq` is true: `target_peq_synthesize`, which plans cuts and applies nothing.

On the Garage Audio server the operations are `mic_check.calibration`, `mic_check.sweep`, `mic_check.session` and `target.synthesize`.

With the command, where a failed check exits with 1. The files are yours; the [cookbook](use-cases.md#5-check-the-microphone-and-the-sweeps-before-any-eq)
has complete examples:

```sh
garage-audio mic-check calibration --file umik-90deg.txt --expected-orientation 90deg
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
garage-audio mic-check session --session-json session.json --calibration-file umik-90deg.txt
```

**A sweep played above -12 dBFS always fails.** If the microphone hears too little, raise its preamp gain, not the sweep.

**The agent should report:** the verdict of each part, every warning and failure with its fix, and every check that was `skipped` because
a value was missing. Skipped does not mean passed. "Ready for PEQ" says that the measurement is good enough, not that a correction is
safe. More: [measurement QA](../measurement-qa.md).

### Quiet hours and two zones

> Set up quiet hours from 22:00 to 07:00 at volume 25 or lower, and plan the sync between the garage and the patio.

**Quiet hours**, on the Garage Audio server:

1. `schedule.upsert` saves the rule at once:

   ```json
   {
     "operation": "schedule.upsert",
     "args": {"id": "quiet", "name": "Quiet hours", "days": "all", "start_hhmm": "22:00", "end_hhmm": "07:00", "max_volume_pct": 25}
   }
   ```

2. `schedule.evaluate` with `now` set to an evening, such as `2026-07-03T22:30:00+02:00`, shows what the rule leads to. It is always a
   dry run.

**A saved rule does nothing by itself.** It acts when something calls the tool `schedule_evaluate` with `apply: true`, for example every
minute from a job scheduler. It lowers the volume of the garage player only, and does not raise it again in the morning. The patio
needs its own limit in Music Assistant or on its amplifier. The ops server has no schedule tools.

**Routing rules** can also set a limit by source: `routing.upsert`, `routing.conflicts` and `routing.simulate`, or on the ops server
`routing_rule_save` (needs `allow_write`), `routing_rules_list` and `routing_simulate`. **Nothing applies them yet**, so they do not
replace the schedule. With the command:

```sh
garage-audio routing add --id quiet-hours --name "Quiet hours" --source any --priority 30 \
  --window-start 22:00 --window-end 07:00 --max-volume 25 --state-dir ./state
garage-audio routing conflicts --state-dir ./state
garage-audio routing simulate --sources spotify --times 21:00,23:00 --day fri --state-dir ./state
```

**The zones**, on the ops server with `zone_sync_plan` and `zone_sync_audit`, on the Garage Audio server with `sync.plan` and
`sync.audit`, or with the command:

```sh
cat > zones.json <<'JSON'
{
  "mode": "open_doorway",
  "zones": [
    {"zone_id": "garage", "preset": "snapcast_local", "acoustic_distance_m": 3},
    {"zone_id": "patio", "preset": "bluetooth_sbc", "acoustic_distance_m": 4}
  ],
  "adjacent_pairs": [{"zone_a": "garage", "zone_b": "patio", "doorway_distance_m": 5}]
}
JSON
garage-audio sync plan --zones-json zones.json
garage-audio sync plan --zones-json zones.json --json > plan.json
garage-audio sync audit --plan-json plan.json
```

```text
  garage  latency   440.08 ms, delay 0.00 ms (0 samples at 48000 Hz), slowest
  patio   latency   223.00 ms, delay 217.08 ms (10420 samples at 48000 Hz)
```

The presets are starting points, not measurements, and Bluetooth latency changes between connections. Measure the arrival times, then use
`zone_sync_calibrate`, `sync.calibrate` or `garage-audio sync calibrate`. **You set the delay yourself**: no tool here applies it, and
`audio_speaker_align_set` stops at 20 ms.

**The agent should report:** the saved rule as it was read back, that it needs a regular `schedule_evaluate` and whether you have one, the
delay for each zone and that it is an estimate, and the warning about sound through the door. No delay removes that for both places at
once. More: [quiet hours](../playback-schedules.md), [routing rules](../source-routing.md), [zone sync](../zone-sync.md).

## Try it, then help

1. **Try it today, on any laptop, without audio hardware.** The [five-minute
   sandbox](open-source-adoption.md#five-minute-sandbox-without-hardware) runs the planners and shows a safety limit hold. Then connect the
   [read-only ops server](#ops-server-over-stdio-read-only) and ask your agent one of the questions above.
2. **Deploy it if it suits you**, to a Linux computer with a USB DAC. Choose a [hardware blueprint](hardware-setups.md), and follow the
   [install procedure](../operations/install.md). It has not been verified end to end, and nobody has reported the full stack on a second
   system yet. Expect to solve problems, and start with the amplifier turned down.
3. **Tell us what happened.** One installation is not enough to know what works, so a report from yours is the most useful contribution,
   also when it failed. Which client connected, which tool did your agent misunderstand, which DAC do you have?
   [Open an issue](https://github.com/blankenshipz/garage-audio/issues), without tokens, addresses or private names.
4. **Send a pull request.** Planners, tools, tests and documentation need no hardware. Start with
   [CONTRIBUTING.md](../../CONTRIBUTING.md). Report vulnerabilities through [SECURITY.md](../../SECURITY.md).

## Related

- [Connecting MCP clients](mcp.md): every endpoint, token and tool
- [Adopt or integrate Garage Audio](open-source-adoption.md): who it suits, and the safety guarantees
- [What an agent can help you do](agent-workflows.md): more prompts
- [Real-world use-case cookbook](use-cases.md): the same tools by task
- [Evaluating an agent](agent-evaluation.md): testing the limits, and trying a real model
- [Agent rules](../agents.md) and [the on-platform agent](../agent-sdk.md)
- [Ops MCP server](../ops-mcp.md): configuration and security model
