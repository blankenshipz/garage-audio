# Connecting MCP clients

Garage Audio contains **three separate MCP servers**. They share no transport, have
different authority, and are documented in different places. This page says which one you
want, how to connect a client to it, where credentials live, and which tools each exposes.

Every tool name below was checked against the source with the script at the
[end of this page](#checking-this-page-against-the-code). Nothing here was run against a
live installation while writing it: connecting the dashboard MCP server needs a running
dashboard container, and serving the ops MCP server needs the pinned MCP SDK, which was not
installed. What was actually run is listed in each section.

Placeholders: `<user>@<audio-host>` (an SSH target), `/absolute/path/to/garage-audio`
(your checkout), `192.0.2.10` (a LAN address).

| | Dashboard MCP | Ops MCP | Remote MCP |
|---|---|---|---|
| Use it for | Rooms, listening profiles, measurement records, calibration sessions and proposals in the dashboard application | Operating the stack: health, recovery, Music Assistant, CamillaDSP, room correction, measurement | Read-only status for a hosted assistant |
| Code | `garage_audio/mcp_server.py` | `garage_audio/ops_mcp/` | `garage_audio/remote_mcp.py`, `remote_oauth.py` |
| Start | `sh scripts/dashboard-mcp` | `python -m garage_audio.ops_mcp` | Not deployed |
| Transport | stdio, carried over SSH and `docker exec` | stdio, or Streamable HTTP on `127.0.0.1:8766` at `/mcp` | Streamable HTTP |
| Client credential | Your SSH key | stdio: none. HTTP: a bearer token | OAuth 2.1 access token |
| Surface | 40 tools, 5 resources, 1 prompt | 64 tools | 3 tools, 1 resource |
| Default | Cannot start sound | Read-only | Read-only |
| Needs the full stack | Yes: a running dashboard container | No | Not applicable |
| Reference | [agents.md](../agents.md) | [ops-mcp.md](../ops-mcp.md) | [remote-mcp.md](../remote-mcp.md), [remote-oauth.md](../remote-oauth.md) |

If you have no Garage Audio installation and only want to try something, the **ops MCP**
server is the one to start with: see
[quickstart, path 2](quickstart.md#path-2-the-ops-mcp-server-against-your-own-music-assistant-or-camilladsp).

A ready-to-edit client file with both stdio entries is
[`config/mcp-client.example.json`](../../config/mcp-client.example.json). Its outer
`mcpServers` object is the convention several MCP clients use, not something this
repository defines; adapt it to your client.

## Dashboard MCP

### What it is

A FastMCP server named `garage-audio` (`garage_audio/mcp_server.py`) that runs **inside the
dashboard container** and forwards every call to the dashboard application's typed
operations, the same ones the web UI uses ([API_CONTRACT.md](../../API_CONTRACT.md),
[API_CONTRACT_ROOM.md](../../API_CONTRACT_ROOM.md)). It ends with
`server.run(transport='stdio')`; there is no network listener.

### How a client reaches it

`scripts/dashboard-mcp` is an eight-line shell wrapper. Its last line is the whole
mechanism:

```sh
exec ssh -T -o BatchMode=yes "$host" docker exec -i "$container" python -m garage_audio.mcp_server
```

| Variable | Required | Meaning |
|---|---|---|
| `GARAGE_HOST` | Yes. The script exits with `set GARAGE_HOST=<user>@<audio-host>` if unset | SSH target of the audio host |
| `GARAGE_MCP_CONTAINER` | No. Default `garage-audio-dashboard` | Container to `docker exec` into. Under the boot overlay the dashboard container is named `garage-audio-next-dashboard` (`compose.audio-boot.yaml`). Only letters, digits, `_`, `.` and `-` are accepted |

Client entry:

```json
{"mcpServers": {"garage-audio": {
  "command": "sh",
  "args": ["/absolute/path/to/garage-audio/scripts/dashboard-mcp"],
  "env": {"GARAGE_HOST": "<user>@<audio-host>",
          "GARAGE_MCP_CONTAINER": "garage-audio-dashboard"}}}}
```

Requirements on your side:

* Key-based SSH to the audio host must already work without a prompt. `BatchMode=yes`
  makes SSH fail rather than ask. Test with `ssh -o BatchMode=yes <user>@<audio-host> true`.
* That SSH user must be able to run `docker exec` on the audio host. Membership of the
  `docker` group is equivalent to root on that host; decide whether you accept that.
* Do not allocate a TTY (`-T` is deliberate): stdout carries the protocol. SSH and
  container errors appear on stderr.

The dashboard web UI shows a "copy configuration" snippet for this entry
(`web/workflow.js`). It contains the placeholder `<user>@<audio-host>`; replace it.

### Authentication and tokens

* **The client holds no application token.** SSH authenticates you.
* Inside the container, the MCP server reads the dashboard token from the file named by
  `GARAGE_APP_TOKEN_FILE` (`/auth/dashboard-token` in `compose.dashboard.yaml`) and uses it
  to talk to the application at `GARAGE_APP_URL`. The file must be a private regular file
  holding 24 to 4096 ASCII characters (`application.private_token`).
* Never copy that token into a client configuration, an MCP argument, a prompt or an
  issue. If the token file is missing or the application is down, tools return
  `application_unavailable`.
* How the token file is first created: `scripts/dashboard-stage --deploy` writes it with
  `secrets.token_urlsafe(32)` if it does not exist. There is no standalone generator
  script. For a manual installation you would create it yourself, for example
  `python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > dashboard-token` in the
  directory you mount at `/auth`, owned by uid 1000 with mode 0600. (This manual route was
  not tested.)

### Tools (40)

| Group | Tools |
|---|---|
| Discovery and generic access | `garage_status`, `garage_capabilities`, `garage_operation` |
| Playback (locked, see below) | `playback_play`, `playback_play_url` |
| DSP profile proposal | `profile_edit` |
| Calibration sessions (offline REW import and analysis) | `calibration_create_plan`, `calibration_import_response`, `calibration_import_capture`, `calibration_analyze`, `calibration_propose`, `calibration_readback`, `calibration_cancel` |
| Correction lifecycle | `calibration_correction_prepare`, `calibration_correction_get`, `calibration_correction_apply`, `calibration_correction_rollback`, `calibration_correction_verify` |
| Measurement jobs | `measurement_request`, `measurement_read`, `measurement_execute`, `measurement_cancel`, `measurement_history` |
| Rooms | `room_list`, `room_create`, `room_read`, `room_update`, `room_archive`, `room_annotate`, `room_confirm`, `room_photo_upload`, `room_photo_read` |
| Listening profiles | `listening_profile_list`, `listening_profile_create`, `listening_profile_read`, `listening_profile_update`, `listening_profile_clone`, `listening_profile_archive`, `listening_profile_bind`, `listening_profile_guide` |

Resources (5): `garage://status`, `garage://capabilities`, `garage://measurement-jobs`,
`garage://rooms`, `garage://listening-profiles`. Prompt (1): `measurement_next_action`.

`garage_operation` calls any operation the application advertises; ask
`garage_capabilities` for the exact operation names, schemas and readiness instead of
guessing. Operations such as `audio.status`, `audio.pause` and `audio.stop` are reached
this way.

### Safety posture

* **It cannot start sound.** The two playback tools exist but are locked: their own
  descriptions say "Currently locked: independent trusted human attended authority is not
  implemented" and "emits no sound" (`mcp_server.py`). Do not try to supply consent
  strings; extra fields are rejected.
* Proposals (`profile_edit`, `calibration_propose`, correction prepare) are not permission
  to apply. A hardware apply is decided by the device worker alone: it needs the
  root-owned tuning policy switch and a root-written approval record for the exact
  proposal, and it starts a trial that reverts by itself
  ([audio configuration](../audio-configuration.md#hardware-apply)). No tool argument or
  chat reply is approval. None of this has been proven on real speakers
  ([agents.md](../agents.md), [publication.md](../publication.md)).
* There is deliberately no shell tool.
* Software state is not evidence about the room: `physical_verified: false` means exactly
  that (`skills/garage-audio/SKILL.md`).

Agent instructions for this server are in
[`skills/garage-audio/SKILL.md`](../../skills/garage-audio/SKILL.md);
`sh scripts/install-agent-skill` symlinks them into `~/.claude/skills` and
`~/.config/opencode/skills`. What to ask an agent: [agent-workflows.md](agent-workflows.md).

Note on older documents: [agents.md](../agents.md) opens by describing a baseline "exercised
with 34 tools". The code now has 40. It also writes one tool name as
`calibration_capture_import`; the name in the code is `calibration_import_capture` (the
*operation* it calls is `calibration.capture.import`).

## Ops MCP

### What it is

An operator-side server (`garage_audio/ops_mcp/`) that runs on the audio host as an
ordinary account, outside the containers. It reads the owner's recovery state, inspects
containers and logs, talks to Music Assistant, and does room-correction and measurement
work. On the Docker stack it runs in **worker mode** (`worker.url` set): DSP changes and
measurement signals go through the dashboard on loopback to the device worker, the only
DSP writer and the only sound source. On a legacy native install it talks to CamillaDSP's
websocket instead ([two modes](../ops-mcp.md#two-modes-worker-docker-stack-and-legacy)). It is the one component that is configured rather than edited: every
host value is a key in a JSON file or a `GARAGE_OPS_MCP_*` variable.

Its tools are tested against fakes for the device worker, CamillaDSP, Music Assistant, `systemctl`, `docker`
and `journalctl`; measurement is verified only against a simulated room
([ops-mcp.md](../ops-mcp.md#known-limits-and-open-risks)).

### Start and validate

```sh
python -m garage_audio.ops_mcp [--transport stdio|http] [--config PATH] [--check-config]
```

These are all the flags (`garage_audio/ops_mcp/__main__.py`). Without `--config` the path
comes from `GARAGE_OPS_MCP_CONFIG`, else built-in defaults apply.

Validate a configuration with nothing installed (run for this page; exit status 0 and a
JSON document on success, exit status 2 and one line on error):

```sh
PYTHONPATH=. python3 -B -m garage_audio.ops_mcp --config config/ops-mcp.example.json --check-config
```

Serving needs the pinned dependencies (not installed while writing this page):

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
```

### stdio client entry

```json
{"mcpServers": {"garage-audio-ops": {
  "command": "/absolute/path/to/garage-audio/.venv/bin/python",
  "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/config.json"],
  "cwd": "/absolute/path/to/garage-audio"}}}
```

With stdio there is no token: whoever can start the process has its authority. To use it
from another machine, wrap it in SSH yourself, for example `"command": "ssh"` with
`"args": ["-T", "-o", "BatchMode=yes", "<user>@<audio-host>", "/absolute/path/to/garage-audio/.venv/bin/python", "-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/config.json"]`.
The repository ships no wrapper for that; this form is a suggestion and was not tested.

### Ops MCP over HTTP

```sh
.venv/bin/python -m garage_audio.ops_mcp --transport http --config /absolute/path/to/config.json
```

* Endpoint: `http://127.0.0.1:8766/mcp` (`server.host`, `server.port`). MCP Streamable
  HTTP, stateless, JSON responses.
* **A bearer token is mandatory.** HTTP refuses to start without one.
* Put the token in the file named by `server.token_file` (or `GARAGE_OPS_MCP_TOKEN_FILE`):
  a regular file, not a symlink, owned by the server's user, with no group or other
  permission bits. The token must be 32 to 4096 printable ASCII characters without
  whitespace.

  ```sh
  umask 077
  python3 -c 'import secrets; print(secrets.token_urlsafe(48))' > /absolute/path/to/http-token
  ```

* `GARAGE_OPS_MCP_TOKEN` can carry the token itself, and is used only when no token file
  is configured. Prefer the file: environment variables leak into process listings and
  unit files.
* The client sends `Authorization: Bearer <token>`. How a client stores that header is the
  client's business; keep it out of files you commit. A missing or wrong token gets `401`.
* The server binds to loopback and accepts only loopback `Host` and `Origin` values plus
  `server.allowed_hosts`. It has no TLS. For access from another machine, use an SSH
  tunnel or a TLS proxy you control.
* An example systemd unit is `config/system/garage-audio-ops-mcp.service.example`. No
  script installs it; read its header.

### Safety modes

All 64 tools are always listed. Each description starts with its tier, and a disabled tool
is refused server-side with `write_disabled` before its arguments are parsed.

| Tier (description prefix) | Enabled when | Effect |
|---|---|---|
| `[read-only]` | Always | Reads state. No changes |
| `[local state only]` | Always | Writes only under `state_dir` |
| `[WRITE]` | `allow_write: true` | Restart the owner unit, pause or stop players, apply, confirm or revert a correction, legacy CamillaDSP edits within limits, download a calibration file. Applying a correction and legacy DSP writes also need a human approval record |
| `[PLAYBACK]` | `allow_write` **and** `allow_playback` | Start or resume playback, player volume, mute and grouping |
| `[MEASURE]` | `allow_write` **and** `allow_measure` | Play measurement signals. Audible steps also need a human `measure` approval record |
| `[STOP]` | Always | Abort a running measurement |

The example configuration ships with all three flags `false`. The flags can also be set
with `GARAGE_OPS_MCP_ALLOW_WRITE`, `GARAGE_OPS_MCP_ALLOW_PLAYBACK` and
`GARAGE_OPS_MCP_ALLOW_MEASURE`.

**The flags are not consent.** Two things need a record that a human writes as root on
the audio host with `sudo scripts/approve-audio-change` (run from the root-owned release
copy):

| Action | Command | Checked by |
|---|---|---|
| Apply one correction on the Docker stack | `approve-audio-change apply <64-hex proposal id>` | The device worker |
| Audible measurement (level check, sweeps) | `approve-audio-change measure` | The device worker (legacy: the ops server) |
| Legacy websocket DSP writes, unmute, volume increase | `approve-audio-change dsp` | The ops server |

No tool argument is consent (the earlier agent-supplied confirmation flag was removed). The
agent cannot write an approval record, and there is no approve button in the web UI. The
dashboard's **Tuning** panel shows the pending proposal id, its diff and the command, so
the human compares the id there and not with what the agent says. On the Docker stack
the owner must also switch `hardware_apply` and `measurement` on in the root-owned
tuning policy. An applied correction is a trial that reverts by itself unless
`room_confirm_correction` is called; **confirm is not an approval**. Details:
[human approval](../ops-mcp.md#human-approval).

**Player actions have no per-action approval.** With `allow_write` and `allow_playback`
on, the connected agent can start music unattended. Read the
[security model](../ops-mcp.md#security-model) and the
[speaker-protection limits](../ops-mcp.md#speaker-protection-limits) before enabling
anything. Limits in the configuration can only be tightened below the constants in
`garage_audio/ops_mcp/safety.py`.

What the server account needs on the host, each granted separately
([ops-mcp.md](../ops-mcp.md#privileges-the-server-account-needs)): permission to
`systemctl start|restart` the owner unit (for `recover_audio_stack`), Docker socket access
(for `get_containers`; root-equivalent, and it defeats the approval model, so do not grant
it on a host where the agent tunes), and journal access (for `get_recent_logs`).
Without a privilege the matching tool reports "unavailable" and the rest keeps working.
The account must not be root or have passwordless sudo.

### Tools (64)

**Read-only (30)**

| Area | Tools |
|---|---|
| Health and supervisor | `get_status`, `diagnose`, `get_supervisor_state`, `get_heartbeat`, `get_containers`, `get_recent_logs`, `plan_recovery`, `get_ops_config` |
| Music Assistant | `check_music_assistant`, `ma_list_players`, `ma_get_queue`, `ma_search` |
| CamillaDSP | `dsp_get_config`, `dsp_get_filters`, `dsp_get_levels`, `dsp_list_backups` |
| Room correction | `room_list_measurements`, `room_compare_to_target`, `room_preview_yaml`, `room_profile_get`, `room_modes`, `tuning_status` |
| Measurement | `measure_plan`, `measure_status`, `measure_list_devices`, `measure_list_calibrations`, `measure_calibration_status`, `measure_mic_detect`, `measure_get`, `measure_session_status` |

**Local state only (11)**: `room_import_measurement`, `room_propose_peq`,
`room_propose_alignment`, `room_profile_update`, `measure_import_calibration`,
`measure_average`, `measure_session_start`, `measure_session_confirm_placement`,
`measure_session_advance`, `measure_session_finish`, `measure_session_cancel`.

**Write, needs `allow_write` (13)**: `recover_audio_stack`, `ma_stop_playback`,
`dsp_set_main_volume`, `dsp_set_mute`, `dsp_confirm_change`, `dsp_update_peq`,
`dsp_set_channel_delay`, `dsp_set_channel_gain`, `dsp_restore_backup`,
`room_apply_correction`, `room_confirm_correction`, `room_revert_correction`,
`measure_calibration_fetch`.

**Playback, needs `allow_write` and `allow_playback` (6)**: `ma_play_media`,
`ma_player_command`, `ma_set_volume`, `ma_set_mute`, `ma_group_players`,
`ma_ungroup_player`.

**Measure, needs `allow_write` and `allow_measure` (3)**: `measure_noise_check`,
`measure_level_check`, `measure_sweep`.

**Stop, always available (1)**: `measure_abort`.

30 + 11 + 13 + 6 + 3 + 1 = 64.

Which correction tools apply depends on the mode:

| | Worker mode (Docker stack) | Legacy mode |
|---|---|---|
| Apply | `room_apply_correction` (returns `awaiting_human_approval` until a human approved that proposal id) | `room_apply_correction`, `dsp_update_peq`, `dsp_set_channel_delay`, `dsp_set_channel_gain` (each needs a `dsp` record) |
| Keep | `room_confirm_correction` | `dsp_confirm_change` |
| Undo | `room_revert_correction` | `dsp_restore_backup` |
| Refused | The `dsp_*` write tools (`not_available_worker_mode`) | `room_confirm_correction`, `room_revert_correction` |

Things worth knowing before you rely on a tool:

* `measure_calibration_fetch` is the only tool that contacts the internet. It is in the
  write tier. The example configuration notes that the miniDSP download is unverified
  against a real serial number and that the site's `robots.txt` disallows `/`.
* In the Docker topology CamillaDSP's websocket is inside a container with no network.
  That is intended. Set `worker.url` (worker mode): corrections and measurement then go
  through the device worker, the `dsp_get_*` tools answer `private_by_design`, and the
  `dsp_*` write tools are refused with `not_available_worker_mode`. Without `worker.url`
  on such a host the `dsp_*` tools and `room_apply_correction` return
  `camilladsp_unreachable` and the measure tools return `stack_not_ready`. See
  [troubleshooting](troubleshooting.md#camilladsp-websocket-not-reachable-by-design).
* On the worker path a correction is cut-only: at most 6 filters per channel, −12 to
  0 dB, no boost. Apply, revert and trial expiry stop playback; press Play again.
* `recover_audio_stack` starts or restarts the owner unit. That can make sound.

Workflows: [ops-mcp.md](../ops-mcp.md) (running, configuration, security, every tool),
[ops-mcp-room-correction.md](../ops-mcp-room-correction.md) (from a measurement to a
bounded correction), [ops-mcp-measurement.md](../ops-mcp-measurement.md) (built-in sweeps,
guided microphone placement, calibration files).

## Remote MCP

**Not deployed.** Its documentation is headed "source only, unactivated". Do not expect an
endpoint to exist.

What the source contains (`garage_audio/remote_mcp.py`, `garage_audio/remote_oauth.py`):

* Three tools, each taking exactly `{}`: `garage_status`, `garage_capabilities`,
  `garage_diagnostics`. One resource: `garage://remote/status`.
* No mutation, playback, stop, volume, logs, shell or file access.
* Streamable HTTP with an `Authorization: Bearer` access token carrying the single scope
  `garage:read`, validated as an OAuth 2.1 resource server against an issuer and a JWKS
  file.
* Configuration only through environment variables, all required:
  `GARAGE_REMOTE_RESOURCE`, `GARAGE_REMOTE_ISSUER`, `GARAGE_REMOTE_JWKS_FILE`,
  `GARAGE_REMOTE_POLICY_FILE`, `GARAGE_REMOTE_SOURCE_REVISION`.

The design, the activation steps that were never executed, and the security review are in
[remote-mcp.md](../remote-mcp.md) and [remote-oauth.md](../remote-oauth.md). The
authentication sections of the first are superseded by the second. This page does not give
a client entry for it, because there is no verified way to run it.

## Token handling, in one place

| Secret | Lives in | Who reads it | Goes into a client config? |
|---|---|---|---|
| Your SSH private key | Your workstation | `ssh` | No. The client only runs `ssh` |
| Dashboard token | A private file on the audio host, mounted at `/auth/dashboard-token` | The dashboard and its MCP server, inside the container | **Never** |
| Music Assistant token for the ops server | The file named by `music_assistant.token_file`, mode 0600 | The ops MCP server | No |
| Dashboard automation token for the ops server (worker mode) | The file named by `worker.token_file`, owned by the ops user, mode 0600 | The ops MCP server, to call the dashboard on loopback | No |
| Ops MCP HTTP bearer token | The file named by `server.token_file`, mode 0600 | The ops MCP server; your client sends it as a header | Only as the client's `Authorization` header, stored however your client stores secrets |
| Remote MCP access token | Issued by an OAuth provider | Not deployed | Not applicable |

General rules that the code enforces or the documentation states: tokens are read from
files that only their owner can read; they are never logged or returned by tools
(`get_ops_config` shows only whether one is configured); and they do not belong in `.env`,
Git, chat messages or MCP tool arguments.

## Checking this page against the code

Run from the repository root. For each server's section of this page it collects every
backticked, tool-shaped name and compares the set with the tools defined in the source:
a tool missing from the page, or a name on the page that is not a tool, fails the check.

```sh
python3 - <<'EOF'
import re, sys
doc = open('docs/guides/mcp.md').read()
real = {
    'Dashboard MCP': set(re.findall(r'@server\.tool\(\)\s*\n(?:async )?def (\w+)', open('garage_audio/mcp_server.py').read())),
    'Ops MCP': set(re.findall(r"Tool\('(\w+)'", open('garage_audio/ops_mcp/tools.py').read())),
    'Remote MCP': set(re.findall(r"'(\w+)'", re.search(r'^TOOLS = \((.*)\)', open('garage_audio/remote_mcp.py').read(), re.M).group(1))),
}
PREFIXES = ('garage_', 'playback_', 'profile_', 'calibration_', 'measurement_', 'room_', 'listening_',
            'get_', 'diagnose', 'plan_', 'check_', 'recover_', 'ma_', 'dsp_', 'measure_', 'tuning_')
# Tool-shaped names this page mentions on purpose that are not tools.
NOT_TOOLS = {'measurement_next_action', 'calibration_capture_import', 'ma_volume_max'}
ok = True
for title, tools in real.items():
    body = doc.split('\n## ' + title + '\n', 1)[1].split('\n## ', 1)[0]
    named = {n for n in re.findall(r'`([a-z][a-z0-9_]*)`', body) if n.startswith(PREFIXES)} - NOT_TOOLS
    missing, unknown = sorted(tools - named), sorted(named - tools)
    print(f'{title}: {len(tools)} in code, {len(tools & named)} documented, missing {missing}, unknown {unknown}')
    ok = ok and not missing and not unknown
sys.exit(0 if ok else 1)
EOF
```

Expected output:

```text
Dashboard MCP: 40 in code, 40 documented, missing [], unknown []
Ops MCP: 64 in code, 64 documented, missing [], unknown []
Remote MCP: 3 in code, 3 documented, missing [], unknown []
```
