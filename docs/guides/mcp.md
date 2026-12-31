# Connecting MCP clients

**Garage Audio has one MCP server: `python -m garage_audio.mcp_server`.** It controls the
whole system: playback, volume, EQ and crossover, rooms, measurement, room correction,
health, recovery, setup, and the on-platform agent (`agent_ask`).

| | Canonical endpoint |
|---|---|
| stdio (default) | `sh scripts/dashboard-mcp`, which runs `python -m garage_audio.mcp_server` in the dashboard container over SSH |
| Streamable HTTP | `http://127.0.0.1:8770/mcp` with `Authorization: Bearer <token>`, started with `--transport http` |

Its tools are generated from `garage_audio/capability_registry.py` ([agent tools](../agent-tools.md)).
**Changes apply directly.** There is no approval or confirmation step. These speaker-safety
limits are fixed, and no tool can raise them:

* correction EQ is cut-only;
* the protection limiter is always on;
* measurement signals peak at −12 dBFS or lower;
* playback stops after 4 hours.

Two other entrypoints remain for special cases:

| | Garage Audio MCP | Ops MCP | Remote MCP |
|---|---|---|---|
| Use it for | Everything | Host-side detail: microphone capture and guided measurement on the audio host, a legacy native CamillaDSP, supervisor and container inspection | The same tools for a hosted assistant, over OAuth |
| Code | `garage_audio/mcp_server.py` | `garage_audio/ops_mcp/` | `garage_audio/remote_mcp.py`, `remote_oauth.py` |
| Start | `sh scripts/dashboard-mcp` | `python -m garage_audio.ops_mcp` | Not deployed |
| Transport | stdio, or Streamable HTTP on `127.0.0.1:8770` at `/mcp` | stdio, or Streamable HTTP on `127.0.0.1:8766` at `/mcp` | Streamable HTTP |
| Client credential | stdio: your SSH key. HTTP: a bearer token | stdio: none. HTTP: a bearer token | OAuth 2.1 access token |
| Surface | Every registry tool, then the legacy names; 5 resources, 1 prompt | Its own detailed tools, plus `agent_ask` | Registry tools the token allows, plus 3 status tools; 1 resource |
| Default | Direct control | Direct control; can be tightened | Reads with `garage:read`; everything with `garage:control` too |
| Needs the full stack | Yes: a running dashboard | No | Yes |
| Reference | This page, [agents.md](../agents.md) | [ops-mcp.md](../ops-mcp.md) | [remote-mcp.md](../remote-mcp.md), [remote-oauth.md](../remote-oauth.md) |

All of it is tested with fakes and synthetic services only, not on real hardware.

Placeholders: `<user>@<audio-host>` (an SSH target), `/absolute/path/to/garage-audio`
(your checkout), `192.0.2.10` (a LAN address).

If you have no Garage Audio installation and only want to try something, start with the
ops server: see
[quickstart, path 2](quickstart.md#path-2-the-ops-mcp-server-against-your-own-music-assistant-or-camilladsp).

A ready-to-edit client file with both stdio entries is
[`config/mcp-client.example.json`](../../config/mcp-client.example.json). Its outer
`mcpServers` object is the convention several MCP clients use, not something this
repository defines; adapt it to your client. `garage-audio mcp-config` prints the Garage Audio
entry in the form your client expects.

## Generating a client entry

```sh
garage-audio mcp-config [--client claude-code|claude-desktop|cursor] [--transport stdio|http]
```

Without arguments it prints the stdio entry for Claude Code. `garage-audio mcp config` is the
same command. All options are in [the command's reference](cli.md#mcp-config). It prints JSON
and changes no file: merge the entry into the client's file yourself.

| Client | File | stdio entry | HTTP entry |
|---|---|---|---|
| `claude-code` | `.mcp.json` in your project | `"type": "stdio"`, `command`, `args`, `env` | `"type": "http"`, `url`, `headers` |
| `claude-desktop` | `claude_desktop_config.json` (Settings, Developer, Edit Config) | `command`, `args`, `env` | Runs the third-party `mcp-remote` package through `npx`, which needs Node.js |
| `cursor` | `~/.cursor/mcp.json` | `command`, `args`, `env` | `url`, `headers` |

The entries were checked against the code, not by connecting each client. On Windows,
`"command": "sh"` and a bare `npx` do not work as they are for Claude Desktop.

**stdio.** `garage-audio mcp-config --script /absolute/path/to/garage-audio/scripts/dashboard-mcp`
prints:

```json
{
  "mcpServers": {
    "garage-audio": {
      "type": "stdio",
      "command": "sh",
      "args": [
        "/absolute/path/to/garage-audio/scripts/dashboard-mcp"
      ],
      "env": {
        "GARAGE_HOST": "<user>@<audio-host>",
        "GARAGE_MCP_CONTAINER": "garage-audio-dashboard"
      }
    }
  }
}
```

The `claude-desktop` and `cursor` entries are the same without `type`. Fill in the SSH target
with `--ssh-host`, and pass `--container garage-audio-next-dashboard` for the full stack.

**HTTP.** `garage-audio mcp-config --transport http` prints:

```json
{
  "mcpServers": {
    "garage-audio": {
      "type": "http",
      "url": "https://<garage-audio-host>:<port>/mcp",
      "headers": {
        "Authorization": "Bearer ${GARAGE_AUDIO_MCP_TOKEN}"
      }
    }
  }
}
```

Leave `${GARAGE_AUDIO_MCP_TOKEN}` as it is. A project's `.mcp.json` is normally committed, so the
token does not belong in it: Claude Code fills the variable in from its own environment. Export
it in the shell that starts Claude Code, from a private file on that machine:

```sh
export GARAGE_AUDIO_MCP_TOKEN="$(cat /absolute/path/to/mcp-http-token)"
```

`cursor` gets the same without `type` and with `Bearer <YOUR_BEARER_TOKEN>` as the value: its
file is in your home directory, not in a project, so the token goes there. Claude Desktop's file
is per user too, but only starts local programs, so its entry is a bridge:

```json
{
  "mcpServers": {
    "garage-audio": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://<garage-audio-host>:<port>/mcp",
        "--header",
        "Authorization:${AUTH_HEADER}"
      ],
      "env": {
        "AUTH_HEADER": "Bearer <YOUR_BEARER_TOKEN>"
      }
    }
  }
}
```

Leave `${AUTH_HEADER}` as it is: the bridge fills it in from `env`. For a plain `http://`
address that is not loopback, the command adds `--allow-http` to the bridge; the token then
crosses the network unencrypted, so prefer an SSH tunnel or a TLS proxy.

| Placeholder | Replace with |
|---|---|
| `<user>@<audio-host>` | The SSH target, or pass `--ssh-host` |
| `/absolute/path/to/garage-audio/scripts/dashboard-mcp` | The script in a checkout on the client's machine, or pass `--script`. Run from a checkout, the command fills in its own |
| `https://<garage-audio-host>:<port>/mcp` | The server's address, or pass `--url`. Through an SSH tunnel: `http://127.0.0.1:8770/mcp` |
| `<YOUR_BEARER_TOKEN>` | The [HTTP bearer token](#over-http), only in the client's own private file (`claude-desktop`, `cursor`). The command has no option for it |

For the [ops server over HTTP](#ops-mcp-over-http), use
`--transport http --name garage-audio-ops --url http://127.0.0.1:8766/mcp` and that server's
token. For Claude Code, if you use both servers over HTTP, give the variable another name in
one of the entries, because their tokens differ. The command does not print the ops server's
stdio entry; it is [below](#stdio-client-entry).

## Garage Audio MCP

### What it is

A server named `garage-audio` (`garage_audio/mcp_server.py`). It forwards every call to the
dashboard application over loopback HTTP, where the shared control bridge runs it. The web
UI and the on-platform agent use the same tools.

### Over stdio (default)

`scripts/dashboard-mcp` is a small shell wrapper. Its last line is the whole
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

### Over HTTP

```sh
umask 077
python3 -c 'import secrets; print(secrets.token_urlsafe(48))' > /absolute/path/to/mcp-http-token
GARAGE_APP_URL=http://127.0.0.1:8098 GARAGE_APP_TOKEN_FILE=/absolute/path/to/dashboard-token \
  python -m garage_audio.mcp_server --transport http --token-file /absolute/path/to/mcp-http-token
```

* Endpoint: `http://127.0.0.1:8770/mcp`. Change it with `--host` and `--port`.
* **The bearer token is mandatory**; the server refuses to start without one. Give it as
  `--token-file`, `GARAGE_MCP_TOKEN_FILE`, or (less private) the value itself in
  `GARAGE_MCP_TOKEN`. It must be 32 to 4096 printable characters in a file only its owner can
  read. Use a different token from the dashboard's.
* Anyone with this token controls the system. A missing or wrong token gets `401`.
* Run it on the audio host next to the dashboard: it reaches the dashboard on loopback only.
* It has no TLS. From another machine use an SSH tunnel
  (`ssh -L 8770:127.0.0.1:8770 <user>@<audio-host>`) or a TLS proxy you control; add the
  proxy's name with `--allowed-host HOST:PORT`.
* `--host-config PATH` (or `GARAGE_MCP_HOST_CONFIG`) names an
  [ops configuration](../ops-mcp.md#configuration). Set it only on the audio host. Then
  `logs_read`, `recovery_status` and `recovery_run` use that host's service manager and logs,
  which the dashboard container cannot reach.
* `--no-legacy-tools` lists the registry tools only.

### Authentication and tokens

* **Over stdio the client holds no token.** SSH authenticates you.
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

### Tools

Use these. The list, the descriptions and the schemas come from the registry.

| Group | Tools |
|---|---|
| playback | `playback_status`, `playback_play`, `playback_pause`, `playback_stop`, `playback_next`, `playback_previous`, `playback_queue_get`, `playback_queue_add`, `playback_queue_clear`, `playback_search`, `playback_browse`, `playback_source_switch`, `playback_players_list`, `playback_group_set`, `playback_sleep_timer_set`, `playback_sleep_timer_get`, `schedule_list`, `schedule_save`, `schedule_delete`, `schedule_evaluate`, `sleep_timer_set`, `sleep_timer_cancel` |
| live_audio | `audio_volume_get`, `audio_volume_set`, `audio_mute_set`, `audio_sub_trim_set`, `audio_speaker_align_set`, `audio_crossover_set`, `audio_layout_apply`, `audio_biamp_crossover_set`, `audio_preset_list`, `audio_preset_apply`, `audio_ab_compare`, `dsp_status`, `dsp_eq_set`, `dsp_filters_apply`, `dsp_revert`, `dsp_snapshot_save`, `dsp_snapshot_list`, `dsp_snapshot_restore`, `dsp_snapshot_delete`, `scene_list`, `scene_preview`, `scene_save`, `scene_delete`, `scene_apply`, `scene_revert` |
| rooms | `room_list`, `room_get`, `room_create`, `room_update`, `room_archive`, `room_annotate`, `room_confirm`, `listening_profile_list`, `listening_profile_get`, `listening_profile_create`, `listening_profile_update`, `listening_profile_guide`, `listening_profile_activate` |
| measurement | `measurement_status`, `measurement_start`, `speaker_identify`, `measurement_abort`, `measurement_read`, `measurement_import`, `calibration_status`, `calibration_start`, `calibration_apply`, `room_correction_propose`, `room_correction_apply` |
| system | `system_status`, `system_capabilities`, `hardware_inspect`, `pipewire_status`, `alsa_status`, `health_check`, `activity_list`, `logs_read`, `recovery_status`, `recovery_run`, `setup_status`, `setup_configure`, `spotify_setup_status`, `ma_enrollment_status`, `diagnostics_analyze`, `diagnostics_remediate` |
| agent | `agent_ask` |

Start with `system_status` or `health_check`. For "no sound", call `diagnostics_analyze`: it names the
failing layer and what to do. `diagnostics_remediate` applies only the known-safe fixes. The Ops MCP
server has both tools too ([details](#diagnostics-and-discovery)). Every answer is
`{"ok", "result", "error"}`; a failed call also sets the MCP `isError` flag.
`dsp_revert` undoes the last DSP change. A DSP change stops playback and takes effect at the
next Play.

Tools for the speaker layout, EQ, presets, alignment, snapshots, listening scenes, other rooms, the sleep timers, quiet hours and the activity log. None of
them starts playback; only `speaker_identify` makes a sound of its own:

| Tool | Key arguments | What it does | Changes |
|---|---|---|---|
| `audio_preset_list` | none | Lists the built-in listening presets with their filters, and the saved profiles | Nothing |
| `audio_preset_apply` | `preset`: an id from the list | A built-in preset replaces only the correction EQ, also a measured one. A saved profile also sets levels, delays and crossover. What the device cannot reproduce is refused | DSP |
| `dsp_eq_set` | `channel`: `left`, `right`, `sub` or `mains`; `filters`: up to 6, each with `freq`, `q`, `gain` (−12 to 0) and optional `type`: `Peaking` (default; 20 to 1000 Hz, Q 0.5 to 10), `Lowshelf` (20 to 500 Hz) or `Highshelf` (1000 to 16000 Hz), shelves with Q 0.4 to 0.7071 | Replaces the correction EQ of one channel; an empty list removes it. At most one of each shelf per speaker. A sub takes no `Highshelf`, and nothing above 300 Hz | DSP |
| `dsp_filters_apply` | one or more of `left`, `right`, `sub`: a list of filters as for `dsp_eq_set` | Replaces the correction EQ of several channels in one change; the others keep theirs | DSP |
| `audio_ab_compare` | `action`: `status` or `swap` | Shows the active and the previous configuration, or makes the previous one active. Levels are not loudness-matched | DSP with `swap`; nothing with `status` |
| `audio_speaker_align_set` | `speakers`: per speaker `delay_ms` (0 to 20) and/or `trim_db` (−24 to 0) | Sets the delay and cut-only trim of single speakers. Never changes polarity, outputs, layout or a bi-amp tweeter high-pass | DSP |
| `audio_layout_apply` | bi-amp: `tweeter_highpass_hz` (800 to 8000, required), `woofer_lowpass_hz` (400 to 8000), `crossover_type: LR4, BW2 or BW4`. 2.1 and 2.2: `crossover_hz: 40 to 160` (default 80); 2.2 also `sub_feed`: `mono` or `stereo`. All: `headroom_db` (−60 to −6) | Applies the speaker layout and outputs of the owner device policy, which cannot be given as arguments. Refused without such a policy, and for bi-amp without a tweeter high-pass or with one below the protection floor. Keeps alignment, EQ and, when not given, the subwoofer crossover and `sub_feed` only when layout and outputs stay the same | DSP |
| `audio_biamp_crossover_set` | one or more of `tweeter_highpass_hz` (800 to 8000), `woofer_lowpass_hz` (400 to 8000), `crossover_type: LR4, BW2 or BW4` | Changes the crossover of an active bi-amp layout; the rest stays. Refused below the protection floor. Reports `floor_hz` and whether the tweeter high-pass was lowered | DSP |
| `speaker_identify` | `speaker`: one role, such as `main_left`, `sub_2` or `high_left`; optional `level_dbfs` (−60 to −20, default −30) | **Audible:** three short tones on one driver, to check the wiring. The worker picks the frequency: 60 Hz for a sub, 440 Hz for a main, and on every bi-amp driver at least 800 Hz and the tweeter floor of the owner policy. Refused while music plays | Nothing |
| `dsp_snapshot_save` | `name` (up to 60 characters), optional `note` (up to 200) | Saves the active DSP configuration under a name. A name that exists is refused, and so is a 33rd snapshot | The snapshot file |
| `dsp_snapshot_list` | none | Lists the snapshots, which one matches the active configuration, and which fit the present speaker setup | Nothing |
| `dsp_snapshot_restore` | `id` | Makes a snapshot active again. Refused if it would change the layout, outputs, polarity or a bi-amp tweeter high-pass | DSP |
| `dsp_snapshot_delete` | `id` | Deletes one snapshot for good | The snapshot file |
| `scene_list` | none | Lists the built-in and custom listening scenes, the active one, and whether `scene_revert` can go back | Nothing |
| `scene_preview` | `id` | Shows what `scene_apply` would change, limit or refuse | Nothing |
| `scene_save` | `id`, `name`; optional `description`, `filters` (`mains` and `sub`, cut-only as for `dsp_eq_set`), `sub_trim_db` (−12 to 0), `max_volume_pct` (1 to 100), `duration_minutes` (1 to 240) | Creates a custom scene or replaces it as a whole. The id of a built-in scene is refused | The scene file |
| `scene_delete` | `id` | Deletes a custom scene for good | The scene file |
| `scene_apply` | `id` | Replaces the correction EQ, sets the subwoofer trim and lowers a volume above the ceiling of the scene. Never raises the volume or your own trim | DSP, and the volume if it is above the ceiling. Undo with `scene_revert` |
| `scene_revert` | none | Returns to the configuration from before the last `scene_apply`, once. Does not raise the volume again | DSP |
| `playback_players_list` | none | Lists up to 50 Music Assistant players with state, volume and group, the garage player first | Nothing |
| `playback_group_set` | `member_player_ids`: up to 8 ids | Joins other players to the garage player, which always leads. An empty list takes them all out | The Music Assistant group: while the garage plays, the joined rooms play too, at their own volume |
| `playback_sleep_timer_set` | `minutes`: 0 to 240, whole | Stops playback after that time. 0 cancels. A dashboard restart drops the timer | The timer. It cannot extend the 4-hour cap |
| `playback_sleep_timer_get` | none | Reports the time left and how the last timer ended | Nothing |
| `schedule_list` | none | Lists the [quiet-hours rules](../playback-schedules.md) and the stored sleep timer | Nothing |
| `schedule_save` | `id`, `name`, `days` (`all` or a list of `mon` to `sun`), `start_hhmm`, `end_hhmm`; optional `enabled`, `max_volume_pct` (1 to 100), the scene id, `action` (`cap_and_scene` or `stop_playback`) | Creates a rule or replaces it as a whole. At most 32 rules. A rule acts only through `schedule_evaluate` | The schedule file |
| `schedule_delete` | `id` | Deletes a rule for good | The schedule file |
| `schedule_evaluate` | optional `apply` (default false), `now` (ISO 8601 with a UTC offset), `timezone` | Shows which rules apply now and whether the stored timer has expired; with `apply` it carries that out. Never raises the volume | Nothing without `apply`. With it: playback stops or pauses, a volume above the ceiling is lowered, a scene is applied |
| `sleep_timer_set` | `duration_minutes`: 1 to 240, whole; optional `action` (`pause` or `stop`), `reason` | Stores a one-time timer that survives a restart. It acts only through `schedule_evaluate`; `playback_sleep_timer_set` stops playback by itself | The schedule file. It cannot extend the 4-hour cap |
| `sleep_timer_cancel` | none | Removes the stored timer; the one of `playback_sleep_timer_set` stays | The schedule file |
| `activity_list` | optional `limit` (1 to 200, default 50) and `since_seconds` (60 to 604800) | Lists what these tools changed, newest first: tool, result, numbers and flags. No names, notes or ids | Nothing |

"DSP" means what is said above: playback stops, the change is heard at the next Play, and
`dsp_revert` undoes it. More: [agent tools](../agent-tools.md).

Resources (5): `garage://status`, `garage://capabilities`, `garage://measurement-jobs`,
`garage://rooms`, `garage://listening-profiles`. Prompt (1): `measurement_next_action`.

#### Legacy names

Tool names of the earlier dashboard server still work. They are listed after the registry
tools, and their descriptions start with "Legacy".

| Legacy name | Use instead |
|---|---|
| `garage_operation` | (none) |
| `garage_capabilities` | `system_capabilities` |
| `garage_status` | `system_status` |
| `playback_play_url` | `playback_play` |
| `profile_edit` | (none) |
| `calibration_create_plan` | `calibration_start` |
| `calibration_import_response` | `measurement_import` |
| `calibration_readback` | `calibration_status` |
| `calibration_analyze` | `room_correction_propose` |
| `calibration_propose` | `room_correction_propose` |
| `calibration_cancel` | (none) |
| `calibration_import_capture` | (none) |
| `calibration_correction_prepare` | `room_correction_apply` |
| `calibration_correction_get` | `calibration_status` |
| `calibration_correction_apply` | `room_correction_apply` |
| `calibration_correction_rollback` | `dsp_revert` |
| `calibration_correction_verify` | (none) |
| `measurement_request` | `measurement_start` |
| `measurement_execute` | `measurement_start` |
| `measurement_cancel` | `measurement_abort` |
| `measurement_history` | (none) |
| `room_read` | `room_get` |
| `room_photo_upload` | (none) |
| `room_photo_read` | (none) |
| `listening_profile_read` | `listening_profile_get` |
| `listening_profile_clone` | (none) |
| `listening_profile_archive` | (none) |
| `listening_profile_bind` | (none) |

Registry aliases such as `diagnose` or `ma_search` also work when called, but are not listed.
Two names changed meaning, and old calls are recognized: `playback_play` with a `player_id`
still reaches the old locked operation, and `measurement_read` with the id of a synthetic
job still returns that job.

### What still says no

* Values outside the limits are refused, not clamped. Nothing is changed.
* The owner can switch direct DSP changes or measurements off in the root-owned tuning policy
  (`hardware_apply: false`, `measurement: false`). An unusable policy file blocks them too. With
  no policy file they are allowed.
* There is no shell tool, and no tool accepts a path or a raw command.
* `physical_verified: false` means exactly that: software state is not evidence about the room.

Agent instructions for this server are in
[`skills/garage-audio/SKILL.md`](../../skills/garage-audio/SKILL.md);
`sh scripts/install-agent-skill` symlinks them into `~/.claude/skills` and
`~/.config/opencode/skills`. What to ask an agent: [agent-workflows.md](agent-workflows.md).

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

Validate a configuration with nothing installed (exit status 0 and a
JSON document on success, exit status 2 and one line on error):

```sh
PYTHONPATH=. python3 -B -m garage_audio.ops_mcp --config config/ops-mcp.example.json --check-config
```

Serving needs the pinned dependencies:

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

**Direct by default.** The three switches are on, and no human record is needed. All tools are
always listed. Each description starts with its tier, and a switched-off tool is refused
server-side with `write_disabled` before its arguments are parsed.

| Tier (description prefix) | Enabled when | Effect |
|---|---|---|
| `[read-only]` | Always | Reads state. No changes |
| `[local state only]` | Always | Writes only under `state_dir` |
| `[WRITE]` | `allow_write` | Restart the owner unit, pause or stop players, apply or revert a correction, DSP changes within limits, save or delete DSP snapshots, save, delete, apply or revert listening scenes, guided room tuning, import or roll back a profile bundle, save or delete routing rules, register fleet targets, save or delete custom target curves, record acoustic measurement snapshots, download a calibration file |
| `[PLAYBACK]` | `allow_write` **and** `allow_playback` | Start or resume playback, player volume, mute and grouping |
| `[MEASURE]` | `allow_write` **and** `allow_measure` | Play measurement signals and speaker-identify tones |
| `[DELEGATE]` | All three, and not `require_approval`; needs `worker.url` | Hand a request to the on-platform agent, which can do all of the above |
| `[STOP]` | Always | Abort a running measurement |

To tighten the server, set a switch to `false` (also `GARAGE_OPS_MCP_ALLOW_WRITE`,
`GARAGE_OPS_MCP_ALLOW_PLAYBACK`, `GARAGE_OPS_MCP_ALLOW_MEASURE`), or set
`require_approval: true` (`GARAGE_OPS_MCP_REQUIRE_APPROVAL`). Then DSP changes and audible
measurements also need a record that a human writes as root on the audio host:

| Action | Command | Checked by |
|---|---|---|
| Apply one correction or other DSP change on the Docker stack | `approve-audio-change apply <64-hex proposal id>` | The device worker |
| Audible measurement (level check, sweeps) | `approve-audio-change measure` | The device worker (legacy: the ops server) |
| Legacy websocket DSP writes, unmute, volume increase | `approve-audio-change dsp` | The ops server |

Details: [optional human approval](../ops-mcp.md#human-approval). The
[speaker-protection limits](../ops-mcp.md#speaker-protection-limits) apply in every mode and
can only be tightened.

What the server account needs on the host, each granted separately
([ops-mcp.md](../ops-mcp.md#privileges-the-server-account-needs)): permission to
`systemctl start|restart` the owner unit (for `recover_audio_stack`), Docker socket access
(for `get_containers`; root-equivalent, and it defeats `require_approval`), and journal access (for `get_recent_logs`).
Without a privilege the matching tool reports "unavailable" and the rest keeps working.
Do not run it as root.

### Ops tools

**Read-only (136)**

| Area | Tools |
|---|---|
| Health and supervisor | `get_status`, `diagnose`, `get_supervisor_state`, `get_heartbeat`, `get_containers`, `get_recent_logs`, `plan_recovery`, `get_ops_config` |
| Diagnostics and discovery | `diagnostics_analyze`, `system_capabilities` |
| Music Assistant | `check_music_assistant`, `ma_list_players`, `ma_get_queue`, `ma_search` |
| CamillaDSP | `dsp_get_config`, `dsp_get_filters`, `dsp_get_levels`, `dsp_list_backups` |
| Snapshots, presets and scenes | `dsp_snapshot_list`, `dsp_preset_list`, `scene_list`, `scene_preview` |
| Guided room tuning | `guided_tuning_status` |
| Profile bundles | `bundle_export`, `bundle_validate`, `bundle_diff` |
| Routing, fleet and audit | `routing_rules_list`, `routing_simulate`, `fleet_targets_list`, `fleet_sync_plan`, `audit_report_generate` |
| Acoustics | `target_curves_list`, `target_peq_synthesize`, `crossover_plan_generate`, `crossover_plan_audit`, `room_modes_analyze`, `room_sbir_analyze`, `room_response_classify`, `room_decay_analyze`, `room_decay_compare`, `room_decay_treatment`, `multisub_optimize`, `multisub_simulate`, `multisub_audit`, `loudness_contour_plan`, `spl_headroom_budget`, `safe_listening_plan`, `loudness_plan_audit`, `zone_sync_plan`, `zone_sync_calibrate`, `zone_sync_audit`, `gain_staging_analyze`, `dac_channel_matrix`, `gain_staging_audit`, `mic_calibration_audit`, `sweep_quality_audit`, `measurement_session_audit`, `placement_evaluate`, `placement_optimize`, `placement_audit`, `limiter_design`, `limiter_simulate`, `limiter_audit`, `amp_match_evaluate`, `amp_match_cable_loss`, `amp_match_audit`, `enclosure_design`, `enclosure_compare`, `enclosure_audit`, `treatment_porous`, `treatment_plan`, `treatment_audit`, `power_circuit_budget`, `ground_loop_diagnose`, `power_plan_audit`, `abx_test_plan`, `abx_test_score`, `abx_test_audit`, `environment_drift_analyze`, `environment_endurance_assess`, `environment_plan_audit`, `noise_floor_assess`, `noise_exposure_plan`, `noise_plan_audit`, `coverage_evaluate`, `coverage_map`, `coverage_plan_audit`, `imaging_mirror_points`, `imaging_comb_filter`, `imaging_plan_audit`, `phase_crossover_align`, `phase_group_delay`, `phase_plan_audit`, `bom_check_compatibility`, `bom_budget_plan`, `bom_audit`, `dsp_lint_check`, `dsp_lint_chain_response`, `dsp_lint_diff`, `abx_level_match`, `maintenance_drift`, `maintenance_schedule`, `maintenance_audit`, `cabling_speaker_run`, `cabling_interconnect_run`, `cabling_audit`, `profile_diff_compare`, `profile_diff_migration_plan`, `profile_diff_audit`, `rack_thermal_heat_load`, `rack_thermal_ventilation`, `rack_thermal_audit`, `passive_crossover_tweeter_cap`, `passive_crossover_network`, `passive_crossover_audit`, `diffuser_qrd_design`, `diffuser_skyline_design`, `diffuser_audit` |
| Measurement history | `acoustic_history_list`, `acoustic_history_get`, `acoustic_history_compare`, `acoustic_history_drift` |
| Room correction | `room_list_measurements`, `room_compare_to_target`, `room_preview_yaml`, `room_profile_get`, `room_modes`, `tuning_status` |
| Measurement | `measure_plan`, `measure_status`, `measure_list_devices`, `measure_list_calibrations`, `measure_calibration_status`, `measure_mic_detect`, `measure_get`, `measure_session_status` |

**All other tiers (61)**

| Tier | Needs | Tools |
|---|---|---|
| Local state only (11) | Nothing | `room_import_measurement`, `room_propose_peq`, `room_propose_alignment`, `room_profile_update`, `measure_import_calibration`, `measure_average`, `measure_session_start`, `measure_session_confirm_placement`, `measure_session_advance`, `measure_session_finish`, `measure_session_cancel` |
| Write (38) | `allow_write` | `recover_audio_stack`, `diagnostics_remediate`, `ma_stop_playback`, `dsp_set_main_volume`, `dsp_set_mute`, `dsp_confirm_change`, `dsp_update_peq`, `dsp_set_channel_delay`, `dsp_set_channel_gain`, `dsp_set_crossover`, `dsp_snapshot_save`, `dsp_snapshot_restore`, `dsp_snapshot_delete`, `dsp_preset_apply`, `dsp_ab_compare`, `dsp_restore_backup`, `room_apply_correction`, `room_confirm_correction`, `room_revert_correction`, `measure_calibration_fetch`, `scene_save`, `scene_delete`, `scene_apply`, `scene_revert`, `guided_tuning_start`, `guided_tuning_next`, `guided_tuning_ab`, `guided_tuning_commit`, `guided_tuning_rollback`, `guided_tuning_cancel`, `bundle_import`, `bundle_rollback`, `routing_rule_save`, `routing_rule_delete`, `fleet_target_upsert`, `target_curve_save`, `target_curve_delete`, `acoustic_history_record` |
| Playback (6) | `allow_write` and `allow_playback` | `ma_play_media`, `ma_player_command`, `ma_set_volume`, `ma_set_mute`, `ma_group_players`, `ma_ungroup_player` |
| Measure (4) | `allow_write` and `allow_measure` | `measure_noise_check`, `measure_level_check`, `measure_sweep`, `dsp_identify_speaker` |
| Agent (1) | All three switches, not `require_approval`, and `worker.url` | `agent_ask` |
| Stop (1) | Nothing | `measure_abort` |

#### Diagnostics and discovery

`system_capabilities` calls legacy mode `local`.

| Tools | Key arguments | Worker mode | Legacy (local) mode |
|---|---|---|---|
| `diagnostics_analyze` | optional `include_logs` (default true) | The dashboard makes the diagnosis. If it does not answer, the report has only this server's own readings: `source` is `ops_server` and `dashboard_error` says why | Uses this server's readings: CamillaDSP, Music Assistant, recovery, its own measurement and the owner log |
| `diagnostics_remediate` | optional `dry_run` (default false) | The dashboard applies the safe fixes. If it does not answer, the call fails with `worker_unavailable` and nothing is tried here | Can unmute the player, abort a measurement and request one recovery. Other fixes are listed in `actions_skipped` with the reason |
| `system_capabilities` | optional `domain`: `playback`, `dsp`, `snapshots_presets`, `automation`, `acoustics`, `history`, `measurement`, `calibration`, `rooms`, `diagnostics`, `system` or `agent` | Lists every tool by domain with access, parameters, `enabled` and `available_in_current_mode`, plus the safety limits in force. Contacts nothing | The same |

`diagnostics_remediate` never sets a volume, starts playback, edits EQ, or changes a limit, the
protection or the play cap. It needs `allow_write`. Unmuting also needs `allow_playback`: without it,
worker mode accepts only `dry_run`, and legacy mode skips that fix. In legacy mode the player is the only
one in `music_assistant.players`, or the only one Music Assistant has; with several, mute and volume
are not checked. In the replies, `tool` is the name on the Garage Audio MCP server and `ops_tool` the
name here, or null if this server has none.

#### Tools by mode

Which DSP tools apply depends on the mode:

| | Worker mode (Docker stack) | Legacy mode |
|---|---|---|
| Apply a correction | `room_apply_correction` | `room_apply_correction` |
| Change EQ, delay or level | `dsp_update_peq`, `dsp_set_channel_delay`, `dsp_set_channel_gain` | The same three tools, on CamillaDSP's websocket |
| Crossover, snapshots, presets, A/B, speaker identify | The nine tools under [DSP tools in worker mode](#dsp-tools-in-worker-mode) | Refused (`worker_not_configured`) |
| Listening scenes | All six [scene tools](#listening-scenes) | `scene_list`, `scene_save` and `scene_delete`; the other three are refused (`worker_not_configured`) |
| Guided room tuning | The seven [guided tools](#guided-room-tuning), offline | The same |
| Profile bundles | The five [bundle tools](#profile-bundles), on this server's own records | The same |
| Routing, fleet and audit | The eight [automation tools](#source-routing-fleet-sync-and-audit-reports), on this server's own records | The same, and routing rules are also checked for unknown scenes |
| Acoustics | The nine [acoustics tools](#target-curves-crossover-plans-and-room-acoustics), on their arguments and this server's own curves | The same |
| Room decay and multiple subwoofers | The six [room decay and multi-sub tools](#room-decay-treatment-and-multiple-subwoofers), on their arguments only | The same |
| Loudness and SPL budget | The four [loudness tools](#loudness-compensation-and-spl-headroom-budget), on their arguments only | The same |
| Multi-zone sync and gain staging | The six [sync and gain staging tools](#multi-zone-sync-and-gain-staging), on their arguments only | The same |
| Speaker and seat placement | The three [placement tools](#speaker-and-seat-placement), on their arguments only | The same |
| Speaker protection and limiter calibration | The three [limiter tools](#speaker-protection-and-limiter-calibration), on their arguments only | The same |
| Amplifier matching and cable loss | The three [amplifier tools](#amplifier-matching-and-cable-loss), on their arguments only | The same |
| Room treatment and acoustic panels | The three [treatment tools](#room-treatment-and-acoustic-panels), on their arguments only | The same |
| Power circuit budget and ground-loop safety | The three [power tools](#power-circuit-budget-and-ground-loop-safety), on their arguments only | The same |
| Blind tests, garage climate and shop noise | The nine [field advisor tools](#blind-listening-tests-garage-climate-and-shop-noise), on their arguments only | The same |
| Speaker coverage, stereo imaging and phase | The nine [spatial advisor tools](#speaker-coverage-stereo-imaging-and-phase), on their arguments only | The same |
| Measurement history | The five [history tools](#acoustic-measurement-history-comparison-and-drift), on this server's own snapshots | The same |
| Keep (only with `require_approval`; otherwise a change just stays) | `room_confirm_correction` | `dsp_confirm_change` |
| Undo | `room_revert_correction` | `dsp_restore_backup` |
| Refused in this mode | `dsp_set_main_volume`, `dsp_set_mute`, `dsp_confirm_change`, `dsp_restore_backup` (`not_available_worker_mode`) | `room_confirm_correction`, `room_revert_correction` |

#### DSP tools in worker mode

With `worker.url` set, these tools change the configuration of the device worker through the
dashboard. The websocket is not used. A change is proposed, validated and applied in one call.
It stays, stops playback, and takes effect at the next Play. The reply has a
`worker_proposal_id`: pass it as `proposal_id` to `room_revert_correction` to undo the change.
The worker keeps one earlier configuration, so only the last change can be undone.

Three tools work in both modes, with different behavior:

| Tools | Worker mode | Legacy mode |
|---|---|---|
| `dsp_update_peq` | Edits the correction EQ in one of three ways. `filter` (named `<speaker>_correction_<number>`, for example `left_correction_0`) with any of `type`, `freq`, `q`, `gain` changes only those values. `channel` with `freq`, `q`, `gain` and optional `type` adds a filter. `channel` with `filters` replaces the whole list; an empty list removes it. `type` is `Peaking` (default), `Lowshelf` or `Highshelf` | `filter` is required. Changes `freq`, `q` or `gain` of one Peaking filter, or creates one on `channel`. `type` and `filters` are refused |
| `dsp_set_channel_delay` | Sets `delay_ms` of `channel`: 0 to 20 ms, absolute. The other speakers keep theirs | Sets the filter `ops_<channel>_delay` |
| `dsp_set_channel_gain` | Sets gain_db of `channel`: −24 to 0 dB, absolute. The other speakers keep theirs | Sets the filter `ops_<channel>_gain` |

In worker mode `channel` is `left`, `right`, `sub` or one speaker role of the active layout,
such as `main_left`. In legacy mode it is `left`, `right` or `sub`, and each change saves a
backup first; the worker path keeps no backup files.

Nine tools need worker mode:

| Tools | Key arguments | Effect |
|---|---|---|
| `dsp_set_crossover` | Subwoofer layouts: `frequency_hz` (40 to 160) for one shared corner, or `mains_highpass_hz` (40 to 160) and/or `sub_lowpass_hz` (40 to 200). Bi-amp: `tweeter_highpass_hz` (800 to 8000), `woofer_lowpass_hz` (400 to 8000) and/or `crossover_type: LR4, BW4 or BW2` | Sets the crossover of the active layout. Corners that are not given stay; `frequency_hz` replaces a split crossover. The two groups cannot be mixed. The tweeter high-pass is never below the floor in the owner protection policy |
| `dsp_snapshot_list` | none | Lists the snapshots, which one matches the active configuration, and which fit the present speaker setup |
| `dsp_snapshot_save` | `name` (up to 60 characters), optional `note` (up to 200) | Saves the active DSP configuration on the dashboard. Changes no sound. A name that exists is refused, and so is a 33rd snapshot |
| `dsp_snapshot_restore` | `id` | Makes a snapshot active again. Refused if it would change the layout, outputs, polarity or a bi-amp tweeter high-pass |
| `dsp_snapshot_delete` | `id` | Deletes one snapshot for good. Changes no sound |
| `dsp_preset_list` | none | Lists the built-in listening presets and the saved profiles |
| `dsp_preset_apply` | `preset`: an id from the list | A built-in preset replaces only the correction EQ, also a measured one; `flat` removes it. A saved profile also sets levels, delays and the subwoofer crossover. Refused if the device cannot reproduce it exactly |
| `dsp_ab_compare` | `action`: `start`, `toggle`, `keep` or `revert` | Compares the configuration before the last change (A) with the changed one (B). `start` changes no sound, `toggle` switches, `keep` ends with the active one, `revert` ends with A. Levels are not matched. Any other DSP change ends the comparison |
| `dsp_identify_speaker` | `speaker`: a role of the active layout; optional `level_dbfs` (−60 to −20, default −30) | **Audible**: three short tones on one speaker, to check the wiring. The worker picks the frequency. Refused while music plays. Changes no configuration |

The ranges above are the widest ones. The operator's `limits` and `measurement.limits`, and the
owner policy on the device, can only tighten them. A value outside a limit is refused with
`safety_limit`, and nothing is applied.

With `require_approval`, a DSP change first returns `awaiting_human_approval` with the command
for the human; call the tool again with the same arguments after they ran it. The change is then
a trial: `room_confirm_correction` keeps it, otherwise the worker reverts it. Every A/B switch
needs its own approval. `dsp_snapshot_restore`, `dsp_identify_speaker`, `scene_apply` and
`scene_revert` have no reviewed form and are refused with `not_available_with_approval`.

#### Listening scenes

A scene is a named, cut-only setting: correction EQ, subwoofer trim, volume ceiling and duration. The
arguments are those of the [Garage Audio MCP tools](#tools) with the same names.

| Tools | Needs | Worker mode | Legacy mode |
|---|---|---|---|
| `scene_list` | Nothing | Scenes kept by the dashboard, the active one, and whether a revert is possible | Built-in scenes and those saved on this server. None can be active. Creates no file |
| `scene_save`, `scene_delete` | `allow_write` | Change the dashboard's scenes. No sound changes | Change this server's own scenes in `state_dir`. No sound changes |
| `scene_preview` | Nothing | Dry run of `scene_apply` | Refused |
| `scene_apply`, `scene_revert` | `allow_write`, and not `require_approval` | Applied at once by the dashboard. A configuration change stops playback and takes effect at the next Play | Refused |

Legacy mode refuses three of them because a scene is planned on a device worker configuration. A native
CamillaDSP configuration is not one, and translating it would mean guessing at its crossover and limiter.
The two modes keep separate scenes; nothing is copied when you switch.

No scene can boost, raise the volume, change the limiter or start playback, and its duration stays within the
4-hour play cap. As with presets, the fixed device limits apply to a scene, not the operator's tighter `limits`. If the
reply to a change is lost, the error says `outcome: unknown`: read `scene_list` and `dsp_get_config` before
trying again.

#### Guided room tuning

These tools run the [guided room-tuning workflow](../guided-room-tuning.md), the same in both modes. They
are **offline**: they play nothing, contact nothing and do not change the live sound. The session and its
profiles are in `guided-tuning` below `state_dir`, apart from the sessions of `garage-audio tune`.

| Tools | Needs | Key arguments | Effect |
|---|---|---|---|
| `guided_tuning_start` | `allow_write` | All optional: `target_curve: {low_hz, high_hz, tilt_db}`, profile_name, the levels `measurement_level_dbfs, identify_level_dbfs`, and `baseline`, a worker configuration | Records the baseline and opens the session. Without `baseline` it is a neutral stereo stand-in, not your configuration |
| `guided_tuning_status` | Nothing | none | Shows the phase, findings, candidate, active slot and next step. Writes nothing |
| `guided_tuning_next` | `allow_write` | `input` with `measurement` (required in the measuring phase), `analysis` or `candidate` | Runs the current step and moves on. A refused step leaves the session where it was |
| `guided_tuning_ab` | `allow_write` | `slot`: `baseline` or `candidate` | Selects a slot in the session |
| `guided_tuning_commit` | `allow_write` | optional profile_name | Saves the candidate as a profile and ends the session |
| `guided_tuning_rollback`, `guided_tuning_cancel` | `allow_write` | none | End the session with the baseline selected. Rollback and cancel save no profile |

A measurement level above −12 dBFS, an identify level above −20 dBFS, a boost, a tweeter high-pass below
the floor, or a candidate without the limiter is refused, and nothing is recorded. The Garage Audio MCP
server and the on-platform agent do not have these tools.

#### Profile bundles

A [profile bundle](../profile-bundles.md) is one portable JSON document with listening scenes, DSP snapshots,
room profiles and guided-tuning profiles. These tools read and write **stored records only**: they play
nothing, contact nothing and do not change the live sound.

| Tools | Needs | Key arguments | Effect |
|---|---|---|---|
| `bundle_export` | Nothing | optional name for the bundle | Returns the bundle, without host-specific values. Writes nothing |
| `bundle_validate` | Nothing | `bundle` | Checks format, checksum and limits. An invalid bundle is a normal result: `valid` is false and `errors` says why |
| `bundle_diff` | Nothing | `bundle`, optional `mode`: `merge` (default) or `replace` | Dry run of `bundle_import`. Writes nothing |
| `bundle_import` | `allow_write` | `bundle`, optional `mode` | Saves the previous files, then stores the records. `replace` also deletes the records the bundle does not have. Returns a backup id |
| `bundle_rollback` | `allow_write` | The backup id | Puts the previous files back. Can itself be undone with the undo id it returns |

The records are those in this server's `state_dir`, in both modes. That has limits:

* In worker mode the dashboard keeps its own scenes, snapshots and room profiles, which these tools do not
  reach. Use `garage-audio bundle` with the dashboard's state directory for them.
* Of the other ops tools, only the scene tools in legacy mode use these records. `guided_tuning_commit`
  saves its profiles in another directory, so they are not exported.

A bundle with a boost, a weakened limiter or protection, a value outside a limit, or a host-specific value is
refused as a whole. Over HTTP a request has at most 1 MiB, so import a larger bundle with the command line.
The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Source routing, fleet sync and audit reports

These tools use [source routing rules](../source-routing.md), the [fleet registry](../fleet-profiles.md) and the
[audit report](../audit-report.md). Like the bundle tools they work on **stored records only**, in this server's
`state_dir` in both modes. They play nothing, set no volume, apply no scene and contact no other system.

| Tools | Needs | Key arguments | Effect |
|---|---|---|---|
| `routing_rules_list` | Nothing | none | Stored rules in order of priority, built-in templates, conflicts, and rules that name an unknown scene |
| `routing_rule_save` | `allow_write` | `rule`, or `template` with optional `overrides` | Creates a rule, or replaces the one with the same id as a whole. Returns the replaced rule as `previous` |
| `routing_rule_delete` | `allow_write` | `rule_id` | Deletes one rule and returns it |
| `routing_simulate` | Nothing | `source`; optional `now` with `timezone`, or `time` and `day`. With `matrix`: optional `sources`, `times` and `day` | Dry run: which rule wins, with what limits. Never starts playback |
| `fleet_targets_list` | Nothing | optional `tag`, `include_history`, `history_limit` | Registered systems with topology, current bundle, drift status and last recorded sync |
| `fleet_target_upsert` | `allow_write` | `target: {target_id, ...}`; a new one also needs `name` and `topology` | Adds a system, or changes only the given fields |
| `fleet_sync_plan` | Nothing | `bundle`, optional `target_ids: [...]` | Dry run: `compatible`, `needs_review` or `incompatible` for each system, with reasons. Imports nothing |
| `audit_report_generate` | Nothing | optional `domains`, or `include_markdown` | Returns the report with private values masked, and `share_safe`. Writes no file |

* **Time.** `now` is an ISO 8601 date and time. With a UTC offset it is converted to `timezone`, an IANA name, or
  to the time zone of this server. Without an offset it is wall-clock time there. Rules use wall-clock time.
* **Limits.** A rule can only limit: trim 0 dB or less, volume 1 to 100%, play time 1 to 240 minutes. A target's tweeter
  floor is 800 Hz or more. A value outside is refused with `safety_limit: true` in the details, and nothing is stored.
* **Worker mode.** The dashboard keeps its own scenes, snapshots and state, which the audit does not cover. Whether a
  rule's scene exists is not known there, so the scene warnings are null.
* **Not audited.** The sessions and profiles of the guided tuning tools of this server are in another directory.
* **After a sync.** No ops tool records the outcome or deletes a target; the agent harness has operations for both.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Target curves, crossover plans and room acoustics

These tools use the [target curves](../target-curves.md), the [crossover advisor](../crossover-advisor.md) and the
[room acoustics](../room-acoustics.md) calculations. They work the same in both modes, play nothing, contact no other
system and never change the live sound. Only custom target curves are stored, in this server's `state_dir`. Everything
else is a plan or a prediction: to use one, apply it with the DSP tools, which check their own limits again.

| Tools | Needs | Key arguments | Effect |
|---|---|---|---|
| `target_curves_list` | Nothing | optional `kind`: `all` (default), `builtin` or `custom` | Built-in and custom curves with their points |
| `target_curve_save` | `allow_write` | `curve` with `id`, `name`, `points` and optional `description` | Saves a custom curve at once, or replaces the one with the same id as a whole. Returns the replaced curve as `previous` |
| `target_curve_delete` | `allow_write` | `curve_id` | Deletes one custom curve at once and returns it |
| `target_peq_synthesize` | Nothing | `target_id: "..."` or `target_curve: {...}`, and a measurement; optional `max_bands`, `min_freq_hz`, `max_freq_hz`, `max_cut_db`, `min_peak_db`, `q_range`, `sample_rate_hz`, `reference_level_db`, `tweeter_floor_hz` | Plans cut-only peaking filters, with a CamillaDSP preview and the predicted response |
| `crossover_plan_generate` | Nothing | `topology`; optional `main_driver`, `tweeter_driver`, `sub_driver` (preset name or specs), `requested_main_sub_hz`, `requested_tweeter_hz`, `slope`, `sample_rate_hz`. `main_distance_m` with `sub_distance_m` adds the subwoofer alignment, with optional `speed_of_sound_mps` and `measured_phase_diff_deg` | Plans crossovers, trims, polarity and delay, with a CamillaDSP preview and the result of the audit |
| `crossover_plan_audit` | Nothing | `plan` | Checks any plan. An unsafe one is a normal result: `safe` is false and `violations` says why |
| `room_modes_analyze` | Nothing | `length_m`, `width_m`, `height_m`; optional `max_freq_hz`, `rt60_s`, `speed_of_sound_mps`. `front_wall_m`, `side_wall_m`, `listener_from_front_m` or `sub_count` adds placement advice | Axial, tangential and oblique modes, Schroeder frequency, Bonello check and proportions |
| `room_sbir_analyze` | Nothing | `front_wall_m`; optional `side_wall_m`, `floor_m`, `ceiling_m`, `speed_of_sound_mps` | Nulls caused by nearby boundaries, and distances that should differ |
| `room_response_classify` | Nothing | A measurement; optional room dimensions or `room_analysis: {...}`, boundary distances or `sbir_analysis: {...}`, `peak_threshold_db`, `dip_threshold_db` | Sorts peaks and dips into candidates for a cut and nulls that need repositioning |

* **Measurement.** Give either `freqs_hz` and `db`, two lists of equal length, or `measurement`: an object with these
  two lists, or with `bands`, a list of `freq_hz` and `db` pairs. Frequencies must strictly increase.
* **Curves.** A curve has 2 to 256 points from 20 Hz to 20 kHz with strictly increasing frequencies, −18 to +12 dB. At
  most 32 custom curves are kept, in one private file (mode 0600) that is replaced as a whole. Built-in curves cannot be
  replaced or deleted (`builtin_protected`). Addresses, local paths and secrets are refused. There is no confirmation step.
* **Cut only.** A planned filter has a gain of −12 to 0 dB, and a trim is 0 dB or less. A `max_cut_db` outside that range is
  refused with `safety_limit: true` in the details. A target above 0 dB never becomes a boost.
* **Tweeter floor.** A `tweeter_floor_hz` below 800 Hz is refused with `safety_limit: true`. Give it whenever the filters are
  for the tweeter of a bi-amp system: without it the tool does not know that and may place filters lower.
  `crossover_plan_generate` always adds a tweeter high-pass to a bi-amp plan, at 800 Hz or twice the resonance of the
  tweeter, whichever is higher. It raises a lower request to that floor and says so in `safety_enforced`. A resonance
  above 4000 Hz is refused, because no allowed high-pass would protect that tweeter.
* **Delays.** The subwoofer alignment delays the source that arrives first. A delay is never negative.
* **Nulls are never boosted.** `room_sbir_analyze` returns `null_action` `reposition_only` and `do_not_boost` true.
  `room_response_classify` marks every dip with `do_not_boost`; only a peak that fits a room mode is a
  `cut_only_peq_candidate`. Without room dimensions and boundary distances nothing can be matched.
* **Similar tools.** `room_modes` uses the stored room profile and axial modes only. `room_propose_peq` makes a proposal
  from a stored measurement that `room_apply_correction` can apply; `target_peq_synthesize` only returns a plan.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Room decay, treatment and multiple subwoofers

These tools use the [room decay](../room-decay.md) and [multi-subwoofer](../multisub-optimizer.md) calculations. All six
are read-only and work the same in both modes. They use only their arguments: they store nothing, play nothing, contact
no other system and never change the live sound. `system_capabilities` lists them in the domain `acoustics`.

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `room_decay_analyze` | Nothing | One kind of input: `samples` with `sample_rate_hz`; or `bands: {"125": 0.6, ...}` with optional `broadband`; or `length_m`, `width_m`, `height_m` with optional `surface`. Optional `room_type: "..."` | `input` (the kind) and `profile`: `broadband` and `bands` with `edt_s`, `t20_s`, `t30_s`, `rt60_s`, `c50_db`, `c80_db` and `d50_pct`, `echoes` (slap and flutter), and `target` with the limits, `compliance_score` and `compliant` |
| `room_decay_compare` | Nothing | `before: {...}`, `after: {...}`; optional `room_type: "..."` | `comparison`: `verdict`, RT60 change per band, clarity, bass and treble ratio, and target score |
| `room_decay_treatment` | Nothing | `profile: {...}`, or `length_m`, `width_m`, `height_m`, or both; optional `surface` (with the dimensions), `room_type: "..."` | `advice`: `diagnoses`, `treatments` in order of priority, `estimated_result` (Sabine and Eyring), narrow cuts that may ease a ringing bass peak, and `physical_treatment_required` |
| `multisub_optimize` | Nothing | `responses: {...}` or a room; optional `max_peq` (0 to 6, default 0), `ported_tuning_hz`, `sample_rate_hz` | `plan`: `subwoofers` with `delay_ms`, `polarity`, `trim_db` and `subsonic_hpf`, `shared_peq`, `before` and `after`, a `camilladsp` preview, and `safety`, the result of the audit |
| `multisub_simulate` | Nothing | `responses: {...}` or a room; optional `alignment`, `shared_peq: [...]`, `sample_rate_hz` | `aligned`, and `simulation`: the level at each seat, `seat_std_db`, `flatness_std_db`, `spread_db` and `headroom_delta_db` |
| `multisub_audit` | Nothing | `plan: {...}`; optional `ported_tuning_hz` | `safe`, `violations`, `warnings`, `checked_subwoofers` and `checked_peq_bands` |

* **Never a boost.** The first five results have `eq_policy` `cut_only` and `do_not_boost` true. The three decay results also
  have `max_recommended_eq_gain_db` 0. Decay, echoes and nulls are fixed in the room or by moving something.
* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. To use a plan, apply it with
  the DSP tools, which check their own limits again.
* **One kind of decay input.** `room_decay_analyze` refuses a mixture or an incomplete input with `invalid_argument`. Without
  an impulse response there are no measured echoes, so `echoes` is null. The values of the room dimensions are a rough estimate.
* **Decay objects.** `before`, `after` and `profile` take a `profile` from `room_decay_analyze`, or an object with `bands`, or
  with `samples` and `sample_rate_hz`. `before` and `after` also take an object with `length_m`, `width_m` and `height_m`. Both
  sides are judged for one room type: the given one, or else that of `before`.
* **Responses or a room.** `responses` has `freqs_hz`, `responses` (for each sub, for each seat, an object with `mag_db` and
  `phase_deg`, or `re` and `im`) and optional `sub_names` and `seat_names`. Phase must keep the arrival time. A room is a
  `preset` with optional `dimensions_m`, or `dimensions_m`, `subs_m` and `seats_m`; `rt60_s` and `freqs_hz` are optional. Give
  one or the other. 2 to 4 subs and 1 to 6 seats are supported.
* **Subwoofer limits.** Delays are 0 to 25 ms, trims and EQ gains −12 to 0 dB, and polarity is `normal` or `inverted`.
  `multisub_simulate` refuses an alignment outside them with `unsafe_parameter` and `safety_limit: true` in the details. For
  `multisub_audit` an unsafe plan is a normal result: `ok` is true and `safe` is false.
* **Ported subs.** Give `ported_tuning_hz` (10 to 80 Hz) for every ported sub: one value, a list with one value or null per
  sub, or an object by sub name. The plan then has a subsonic high-pass of 15 Hz or higher. Without it there is only a warning,
  because the tools cannot know that a sub is ported.
* **Time.** `multisub_optimize` can take several seconds, most with four subs.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Loudness compensation and SPL headroom budget

These tools use the calculations of the [loudness planner](../loudness-planner.md): loudness compensation for quiet
listening, and whether the amplifier and speakers reach a level at the seat. All four are read-only and work the same in
both modes. They use only their arguments: they store nothing, play nothing, contact no other system and never change the
live sound. The levels are calculated, not measured. `system_capabilities` lists them in the domain `acoustics`.

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `loudness_contour_plan` | Nothing | optional `listening_spl_db: 65` (45 to 85, default 65), `reference_spl_db` (70 to 85, default 80), `strength` (0 to 1, default 0.75), `max_cut_db` (−24 to 0, default −12), `sample_rate_hz` | `contour`: `curve_db` at the ISO 226 `frequencies_hz`, `filters`, `predicted_db`, `fit_rms_db`, `level_change_1khz_db`, a `camilladsp_preview` and `notes` |
| `spl_headroom_budget` | Nothing | optional `sensitivity_db_1w1m`, amp_power_watts, `distance_m`, `speaker_count: 2` (1 or 2), `boundary_gain_db` (0, 3 or 6), `crest_factor_db`, `target_avg_spl_db: 78`, `thermal_power_limit_watts`, `pre_attenuation_db` | `budget`: `max_continuous_spl_db`, `max_peak_spl_db`, `required_avg_watts`, `required_peak_watts`, `headroom_margin_db`, `clipping_risk`, `thermal_overload_risk`, limiter_threshold_dbfs, `safe_volume_trim_dbfs: -1` (the highest volume) and `guidance` |
| `safe_listening_plan` | Nothing | optional `preset: "late_night"`, `"garage_background"`, `"focused_listening"` or `"workshop_moderate"`; any argument of the two tools above | `safe`, and `plan`: `loudness` (a contour), `budget`, `headroom_with_loudness_db`, and `safety`, the result of the audit |
| `loudness_plan_audit` | Nothing | `plan: {...}` | `safe`, `violations`, `warnings`, and `checks`: for each group of limits, whether it passed |

* **Never a boost.** The first three results have `eq_policy` `cut_only` and `do_not_boost` true. The midrange gets quieter
  instead of the bass louder. Every gain is 0 dB or lower, Q is 0.5 to 10 and at most 0.707 for a shelf, and the limiter
  threshold and highest volume are never above 0 dBFS.
* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. To use a plan,
  apply it with the DSP tools, which check their own limits again.
* **Presets.** Your own arguments win over the preset. Without a preset, the target level is the listening
  level unless you give one.
* **A target out of reach.** This is a normal result, not a refusal: `ok` is true, the risk flags are set and `guidance` says
  what to lower. In `safe_listening_plan`, `safe` is then false. Thermal overload is checked only if you give
  `thermal_power_limit_watts`.
* **Refusals.** A value out of range or of the wrong type, an unknown field or preset, and a missing `plan` are refused with
  `invalid_argument`.
* **The audit is a result.** For `loudness_plan_audit` an unsafe or unreadable plan is a normal result: `ok` is true, `safe` is
  false and `violations` says why. Pass the `plan` from `safe_listening_plan`, not its whole result, or an object with
  `loudness` (a `contour`) and `budget`. The budget is calculated again from its `inputs`; without them the audit fails.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Multi-zone sync and gain staging

These tools use the calculations of the [zone sync planner](../zone-sync.md), the delays with which several zones play
together, and of the [gain staging planner](../gain-staging.md): whether a DAC overdrives the amplifier, how loud its hiss
is, and which DAC channel plays what. All six are read-only and work the same in both modes. They use only their arguments:
they store nothing, play nothing, contact no other system and never change the live sound. They measure nothing themselves.
`system_capabilities` lists them in the domain `acoustics`.

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `zone_sync_plan` | Nothing | exactly one of `zones: [{"zone_id": "garage", "preset": "snapcast_local", "acoustic_distance_m": 3}, ...]` (2 to 16 [zones](../zone-sync.md#zones-file)) and `preset_demo: true` (three example zones); optional `mode: "music"` (default), `"video_lipsync"` or `"open_doorway"`, `adjacent_pairs: [{"zone_a": "garage", "zone_b": "kitchen", "doorway_distance_m": 2.5}]`, `sample_rate_hz` (8000 to 384000, default 48000) | `plan`: `anchor_zone_id` (the slowest zone), `anchor_latency_ms`, `excessive_group_latency`, `zones`, each with `total_latency_ms`, `compensation_delay_ms`, `compensation_samples`, a `camilladsp_preview` and a `snapcast_preview`, `bleed_assessments` (sound through doorways), `warnings`, `notes` and `safety`, the result of the audit |
| `zone_sync_calibrate` | Offsets you measured | `reference_zone: "garage"`, `measurements: {"kitchen": [12.1, 11.9, 12.0]}` (1 to 15 other zones); optional `unit: "ms"` (default) or `"samples"`, `sample_rate_hz` | `calibration`: the same delays and previews for each zone, and `median_offset_ms`, `mad_ms`, `outlier_count`, `confidence` and `excessive_drift`; `warnings`, `notes` and `safety` |
| `zone_sync_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `errors`, `warnings`, and `checks`: for each check, whether it passed |
| `gain_staging_analyze` | Nothing | optional `dac_preset: "consumer_2vrms"` (default), `"usb_dongle_1vrms"`, `"balanced_pro_4dbu"` or `"studio_interface_16dbu"`; `dac_max_vrms: 2` or `dac_max_dbu: 8.24`, which win over the preset; `dac_dynamic_range_db: 112`; `digital_trim_db`, limiter_ceiling_db and `analog_pad_db` (−200 to 0, default 0, −1 and 0); amp_input_sensitivity_vrms (default 1.4), amp_gain_db (0 to 100, default 26), `speaker_sensitivity_db_1w1m: 88` (default), `speaker_impedance_ohm: 8` (default), `distance_m` (default 2.5) | `analysis`: `inputs`, dac_output (levels after trim, pad and limiter), amp_interface with `clips_amp_before_0dbfs`, `under_drives_amp`, `headroom_margin_db` and `digital_clip_point_dbfs`, noise_floor with `idle_spl_listening_db` and `hiss_risk`, `recommendations` and `warnings` |
| `dac_channel_matrix` | Nothing | optional `topology: "stereo"` (default), `"2.1"`, `"2.2"`, `"biamp_2way"`, `"biamp_2way_sub"` or `"multi_zone"`; `dac_channels: 4` (2 to 18, default 2), `channel_map: {"left": 0, "right": 1, "sub": 3}` (every role), `channel_trims_db: {"sub": -3}` (−200 to 0), `index_base` (0 or 1, default 0), `multi_zone_count` (2 to 9, default 2, only for `multi_zone`), `tweeter_hpf_hz` (800 to 20000) | `matrix`: `channels`, each with its role, DAC channel, trim, `sources`, `tweeter_protection_required` and `min_hpf_hz`; `tweeter_protection`, a `camilladsp_preview` of the mixer and `warnings` |
| `gain_staging_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `violations`, `warnings`, and `checks`: a list with `name`, `ok` and `applicable` |

* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. The previews
  are fragments, not complete configurations. The four planning tools also have `eq_policy` `cut_only` and `do_not_boost` true.
* **Sync only delays.** The slowest zone gets 0 ms and the others 0 to 1000 ms, never a boost. Zones that are further apart
  are refused. Use the CamillaDSP delay or the Snapcast change for a zone, never both, or it is delayed twice.
* **Plan, then calibrate.** `zone_sync_plan` adds up settings, and a latency that is not given counts as 0.
  `zone_sync_calibrate` uses measured offsets: how much later than the reference each zone is heard, negative for earlier.
  Give at least 3 per zone. Wrong trials are left out. Clock drift and too few trials are warnings, not refusals; with
  `excessive_drift` a fixed delay will not hold. The delays come on top of those active during the measurement.
* **Gain staging only cuts.** No trim, pad, limiter ceiling or mixer gain is above 0 dB. A subwoofer that plays both channels
  gets each of them 6.02 dB lower.
* **Protect the tweeters.** Every tweeter channel needs a high-pass of at least 800 Hz, and **the mixer preview does not
  contain it**. `tweeter_hpf_hz` only states the one you use. Set it up and check it before you play anything.
* **Clipping is a result.** If the DAC overdrives the amplifier, `gain_staging_analyze` still has `ok` true: `warnings` says by
  how much, and `recommendations` which pad, or which trim and limiter ceiling, cures it. The default values already clip.
* **The audits are results.** For `zone_sync_audit` and `gain_staging_audit` an unsafe or unreadable plan is a normal result:
  `ok` is true, `safe` is false, and `errors` or `violations` in `audit` say why. An analysis that clips is unsafe too. Pass
  the `plan`, `calibration`, `analysis` or `matrix` from the result, not the whole result. `gain_staging_audit` also takes an
  object with both `analysis` and `matrix`.
* **Refusals.** A value out of range or of the wrong type, an unknown field, preset or role, a DAC with too few channels, a
  channel used twice, and a missing required argument are refused with `invalid_argument`.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Measurement quality

These tools use the checks of [measurement QA](../measurement-qa.md): whether a microphone calibration is usable, whether a
sweep is clean enough, and whether repeated sweeps agree well enough to build a PEQ on them. All three are read-only and work
the same in both modes. They use only their arguments: they store nothing, play nothing, contact no other system and never
change the live sound. They measure nothing themselves. `system_capabilities` lists them in the domain `acoustics`.

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `mic_calibration_audit` | A calibration | exactly one of `calibration_text: "..."` (the full text of a REW, UMIK-1 or generic file) and `points: [[20, 0.5], ...]` (or objects with `freq_hz`, `offset_db` and optional `phase_deg`); optional `expected_orientation: "0deg"` or `"90deg"`, `source_name` (a label of up to 64 characters, only repeated in the result) | `safe`, and `report`: `verdict` (`pass`, `warn` or `fail`), `summary` with `row_count`, `freq_min_hz`, `freq_max_hz`, `sens_factor_db` and `detected_orientation`, `checks`, `violations`, `warnings` and `recommendations` |
| `sweep_quality_audit` | Levels you measured | either `sweep: {...}` or the same values as single arguments: `playback_level_dbfs: -18` and `peak_input_dbfs: -14` (both required), optional noise_floor_dbfs, `loopback_drift_ms`, `timing_jitter_ms`, `thd_pct`, `label`, `bands: {"bass": {"signal_db": 74, "noise_db": 38}}` ([bands](../measurement-qa.md#bands)) | `safe`, and `report`: `verdict`, `safety_violation`, `metrics`, `band_snr_db`, `checks`, `violations`, `warnings` and `recommendations` |
| `measurement_session_audit` | Levels you measured | `sweeps: [{...}, {...}]` (2 to 16 [sweep objects](../measurement-qa.md#sweep-object) of one setup); optional `calibration_report: {...}` or `calibration_text: "..."`, not both; `expected_orientation`, only with the text | `safe`, `limits`, and `report`: `verdict`, `ready_for_peq`, `safety_violation`, `repeatability` with `std_dev_db` for each band, `outlier_sweeps`, sweep_reports, calibration_verdict, `violations`, `warnings` and `recommendations` |

* **Only a check.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. `ready_for_peq`
  says that the measurement is good enough, not that a correction is safe.
* **Inline data only.** The tools open no file. Pass the text of the calibration file with its line breaks. A path or a file
  name such as `umik-90deg.txt` in its place is refused.
* **The −12 dBFS ceiling is a result.** A sweep played above it is not refused: `ok` is true, `safe` is false and
  `safety_violation` is true, and in a session `ready_for_peq` is false. Exactly −12 dBFS passes. No argument raises the
  ceiling. The tools see a sweep only afterwards, so they cannot stop one that is too loud.
* **Failed audits are results.** Damaged calibration rows, the wrong orientation, clipping, noise, drift, distortion and
  outliers also give `ok` true and `safe` false, and `violations` says why. A warning leaves `safe` true. A check without a
  value is `skipped`, not passed.
* **Fixed session limits.** The standard deviation of a band and the distance of a sweep from the median give a warning above
  1.5 dB and fail above 3 dB. `limits` repeats these values. `max_std_db` and `outlier_db` accept only 3.
* **Calibration in a session.** calibration_report takes the whole result of `mic_calibration_audit` or the `report` in it. A
  failed calibration fails the session. Without a calibration, calibration_verdict is null and does not count.
* **Refusals.** A value of the wrong type, a number that is not finite, an unknown argument or band, a missing required value,
  fewer than 2 or more than 16 sweeps, and a report of another tool as calibration_report are refused with
  `invalid_argument`. Other unknown fields inside a sweep object are ignored, so check their spelling.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Speaker and seat placement

These tools use the calculations of the [placement advisor](../placement-advisor.md): how good a placement of two speakers and
the seat is, which placements would be better, and whether a finished plan is sound. All three are read-only and work the
same in both modes. They use only their arguments: they store nothing, play nothing, contact no other system and never change
the live sound. They measure nothing themselves. `system_capabilities` lists them in the domain `acoustics`.

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `placement_evaluate` | Room dimensions and positions | `room: {"length_m": 6, "width_m": 4, "height_m": 2.5}`, `speakers: {"left": {"x_m": 0.8, "y_m": 0.8, "z_m": 1.1}, "right": {...}}` (optional in it: `toe_in_deg`, speaker_depth_m, `subwoofer: {...}` or `subwoofers: [{...}]`, at most 4), `listener: {"x_m": 2, "y_m": 3, "z_m": 1.1}`; optional `rt60_s` (0.05 to 10), `preferred_angle_deg` (45 to 75, default 60) | `evaluation`: `score` (0 to 100), `rating` (`good`, `fair` or `poor`), `score_components`, `stereo` with the distances, the angle and the toe-in, `sbir` with the boundary nulls and `stacked_nulls`, `modal`, `reverberation` (null without `rt60_s`), `warnings`, `recommendations` and `notes` |
| `placement_optimize` | Room dimensions | `room: {...}`; optional `min_wall_clearance_m` (default 0.4), `max_front_wall_m` (default 1.5), `ear_height_m` and speaker_height_m (default 1.1), `preferred_angle_deg`, `rt60_s`, `max_candidates` (1 to 1000, default 500), `top_n` (1 to 20, default 5) | `optimization`: `constraints`, `search`, and `candidates`, best first, each with `rank`, the positions, everything in `evaluation` and setup_notes |
| `placement_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `violations`, `warnings`, and `checks`: a list with `name`, `ok` and `message` |

* **Only advice.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. Somebody has to
  move the speakers, and then measure.
* **Coordinates.** `x_m` counts from the left wall, `y_m` from the front wall, which is the one behind the speakers, and `z_m`
  from the floor, seen from the seat facing the speakers.
* **A poor placement is a result.** `ok` is true, and `score`, `warnings` and `recommendations` say what to move where. A null is
  never boosted.
* **The search is repeatable.** The same arguments always give the same candidates. All are symmetric and pass the audit.
* **The audit is a result.** An unsafe or unreadable plan has `ok` true and `safe` false. It fails, for example, if a position is
  outside the room or too close to a wall, the plan is not marked `applied: false`, or it has a boost or a field that plays or
  applies something. Pass the whole result of the other two tools, the `evaluation` or `optimization` in it, or a plan of your
  own with `room`, `speakers`, `listener` and `applied: false`.
* **Refusals.** A value out of range or of the wrong type, an unknown field, a missing required argument, a position outside the
  room given to `placement_evaluate`, and a room in which nothing fits the constraints are refused with `invalid_argument`. In
  the last case, `reason` is `infeasible`.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Speaker protection and limiter calibration

These tools use the calculations of the [limiter advisor](../limiter-advisor.md): the ceiling of a protection limiter and the
high-pass filters that keep a speaker driver alive, what one level does to the driver behind them, and whether a finished plan
is safe. All three are read-only and work the same in both modes. They use only their arguments: they store nothing, play
nothing, contact no other system and never change the live sound. They measure nothing themselves. `system_capabilities` lists
them in the domain `acoustics`.

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `limiter_design` | Ratings of the driver and the amplifier | `driver_preset: "garage_pa_10"` ([presets](../limiter-advisor.md#driver-presets)), or `driver_type`, `rms_power_w` and `impedance_ohms`; at least one of `amp_gain_db: 32`, `amp_power_w: 400` and amp_max_vrms; optional `enclosure`, `ported_tuning_hz`, `sensitivity_db`, dac_preset (default `consumer_2vrms`) or dac_max_vrms, `crest_factor_db`, `safety_margin_db` (default 2), `tweeter_hpf_hz` (at least 800), `subsonic_hpf_hz`. `list_presets: true` alone only lists the driver presets | `plan`: `limiter` with `clip_limit`, the ceilings and `timing`, `voltages`, `filters` (the high-pass filters), a `camilladsp_preview`, `warnings` and `recommendations`; and `audit`, the check of this plan |
| `limiter_simulate` | A plan or the same ratings | either `plan: {...}` or the arguments of `limiter_design`; either `digital_drive_dbfs: -6` (−200 to 0) or `target_spl_db: 105` with `distance_m: 3`; optional `test_frequencies_hz: [30, 100]` (1 to 256) | `safe`, `safety_checks`, and `simulation`: `limiter` with gain_reduction_db, `thermal` with power_pct_of_rating, `peak`, `amplifier`, `spl`, `excursion` with `frequency_bands`, plan_audit and `warnings` |
| `limiter_audit` | Nothing | `plan: {...}`; optional `digital_drive_dbfs` | `safe`, and `audit`: `violations`, `warnings`, and `checks`: a list with `name`, `ok` and `applicable` |

* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. The preview is a
  fragment, not a complete configuration, and its channel 0 is a placeholder.
* **Only cuts.** The limiter is always on, with a ceiling of at most 0 dBFS. A ported box always gets a subsonic high-pass, a
  tweeter always one of at least 800 Hz.
* **State the amplifier gain.** Without amp_gain_db, at least 32 dB is assumed, with a warning. If the real gain is higher, the
  ceiling does not protect the driver.
* **An overload is a result.** For `limiter_simulate`, `ok` is true and `safe` is false if the driver gets more than its rating,
  the peaks are too high, the amplifier clips, a required high-pass is missing or the plan fails its audit. `safety_checks` says
  which. With the default margin, full scale can slightly overheat the driver, because
  [clamped peaks heat more](../limiter-advisor.md#a-clamping-limiter-and-heat).
* **The audit is a result.** An unsafe or unreadable plan has `ok` true and `safe` false, and `violations` in `audit` say why.
  Pass the whole result of `limiter_design`, the `plan` in it, or a plan of your own.
* **Refusals.** A value out of range or of the wrong type, an unknown argument or preset, a missing required value, and a high-pass
  that is too low are refused with `invalid_argument`. So is a plan for `limiter_simulate` with an unknown field or a number that
  is not finite; there, `reason` is `invalid_plan`.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Amplifier matching and cable loss

These tools use the calculations of [amplifier matching](../amp-matching.md): whether one amplifier channel can drive its
speakers safely, what the speaker cable takes away, and whether a finished plan is sound. All three are read-only and work the
same in both modes. They use only their arguments: they store nothing, play nothing, contact no other system and never change
the live sound. They measure nothing themselves. `system_capabilities` lists them in the domain `acoustics`.

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `amp_match_evaluate` | Ratings of the amplifier and the speakers | `amplifier: {"min_rated_impedance_ohm": 2, "rated_power_8ohm_w": 100, "rated_power_4ohm_w": 180}` (optional in it: `name`, and `damping_factor` with `damping_reference_ohm`, or `output_impedance_ohm`), `speakers: [{"nominal_impedance_ohm": 8, "rms_power_w": 80, "sensitivity_db_1w1m": 88, "count": 2}]` (or `sensitivity_db_2v83_1m`; optional `name`, `min_impedance_ohm`, `max_impedance_ohm`, `peak_power_w`); optional `wiring: "parallel"` (default), `"series"` or `"series_parallel"` with `speakers_per_string: 2`, `cable: {"awg": 14, "length": 10}`, `distance_m: 2.5` (default), `target_spl_db: 85`, `crest_factor_db: 12` (default), `room_gain_db: 0` (default) | `safe`, and `evaluation`: `verdict` (`pass`, `warn` or `fail`), `inputs`, `load` with `min_impedance_ohm` and `overload_severity`, `power`, `spl` with `headroom_db`, `cable` (null without one), `checks`, `violations`, `warnings` and `recommendations` |
| `amp_match_cable_loss` | Gauge and length of the cable | `awg: 18` (10 to 22), `length: 50` (one way); optional `length_unit: "ft"` (default `"m"`), `conductor_material: "cca"` (default `"copper"`), `load_impedance_ohm: 4` (default 8), `load_min_impedance_ohm`, `load_max_impedance_ohm`, amp_damping_factor (default 100) with `damping_reference_ohm`, or amp_output_impedance_ohm; `target_loss_db: 0.5` (default), `target_resistance_pct: 5` (default) | `safe`, and `cable_loss`: `verdict`, `checks`, `warnings`, `recommendations`, and `cable` with `resistance_ohm`, power_loss_db, `effective_damping_factor`, `response_tilt_db`, `meets_target`, `recommended_awg` (null if even 10 AWG is too thin) and `max_length_m` |
| `amp_match_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `verdict`, `violations`, `warnings`, `recommendations`, and `checks`: a list with `name`, `status` and `message` |

* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. Somebody has to
  do the wiring: switch the amplifier off and disconnect it from the mains first.
* **A mismatch is a result.** `ok` is true and `safe` is false if the verdict is `fail`: the load drops below the minimum of the
  amplifier, a speaker can get far too much power, the target level needs more than there is, or the cable loses too much.
  `overload_severity` is `short_circuit` below half of that minimum. `safe` is true for `warn`, so read the `warnings` too.
* **State the minimum impedance.** Without `min_impedance_ohm`, 0.8 times the nominal impedance is assumed. A single 4 ohm speaker
  therefore fails on an amplifier with a minimum of 4 ohm. See [minimum impedance](../amp-matching.md#minimum-impedance).
* **One channel, one cable.** The cable carries the whole load of the channel. Whether it gets hot is not checked.
* **The audit is a result.** It never refuses the contents of a plan: an unsafe, changed or unreadable one has `ok` true and
  `safe` false, and `violations` in `audit` say why. Everything is worked out again, and a verdict in the plan does not count.
  Pass the `evaluation` from `amp_match_evaluate`, not the whole result around it, or a plan of your own with the arguments of
  that tool.
* **Refusals.** For the other two tools, a value out of range or of the wrong type, true or false instead of a number, a missing
  required value, and values that contradict each other are refused with `invalid_argument`. So is an unknown field; inside
  `amplifier`, a speaker or `cable`, the message names it and `reason` is `unknown_field`.

The Garage Audio MCP server and the on-platform agent do not have these tools. The agent harness has the same calculations as
[operations](../amp-matching.md#operations).

#### Speaker enclosures and port tuning

These tools calculate speaker cabinets from the data sheet of the driver: size, tuning, port, and what the cone and the air in
the port do at a given power. They design one cabinet, compare several, or check a finished plan. All three are read-only and
work the same in both modes. They use only their arguments: they store nothing, play nothing, contact no other system and never
change the live sound. They measure nothing themselves. `system_capabilities` lists them in the domain `acoustics`.

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `enclosure_design` | A preset or the data sheet of the driver | `preset: "ported_sub_15in"`, or `driver: {"fs_hz": 28, "qts": 0.45, "vas_liters": 60, "sd_cm2": 480, "xmax_mm": 14, "pe_watts": 300, "re_ohm": 3.4, "sensitivity_db_1w1m": 86}` (optional in it: `name`, `qes`, `qms`, `le_mh`), or both; optional `alignment: "ported"` or `"sealed"`, `vb_liters: 150`, `target_qtc: 0.707` (sealed, instead of the volume), `fb_hz: 24`, `port: {"port_diameter_mm": 125}` or `{"port_width_mm": 300, "port_height_mm": 40}` (optional in it: `port_count`, `flared`, `port_length_mm`), `input_power_watts: 100` (default a quarter of `pe_watts`), `subsonic_hpf_hz: 19` (default 0.8 times the tuning), `subsonic_hpf_type: "butterworth_24"` (default) or `"linkwitz_riley_24"` | `safe`, and `design`: `verdict` (`pass`, `warn` or `fail`), `inputs`, `defaults_used`, `f3_hz`, `fc_hz` and `qtc` (sealed), `port` with `length_mm` and `peak_velocity_mps`, `subsonic_filter`, `excursion`, `power`, `max_spl_db`, `cabinet` with the inside dimensions, `frequency_response`, `checks`, `violations`, `warnings` and `recommendations` |
| `enclosure_compare` | 2 to 6 designs | `candidates: [{"name": "small", "preset": "sealed_sub_12in"}, {"name": "deep", "preset": "ported_sub_15in"}]`, each with the arguments of `enclosure_design`; optional `goal`: `"deepest_bass"`, `"compact"`, `"max_spl"` or `"balanced"` (default) | `safe`, and `comparison`: `best` (null if no candidate is safe), `ranking`, and `candidates` with `rank`, `f3_hz`, `vb_liters`, `max_spl_db`, `port_velocity_mps`, `subsonic_hpf_hz` and `verdict` |
| `enclosure_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `verdict`, `violations`, `warnings`, `recommendations`, `recalculated`, and `checks`: a list with `name`, `status` and `message` |

* **Presets.** `mini_workshop_5in`, `compact_bookshelf_6in`, garage_two_way_8in, `pa_midbass_10in`, `sealed_sub_12in` and
  `ported_sub_15in` are generic drivers for a first idea. Use the values of the real driver before cutting wood.
* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. Somebody has to
  build the cabinet and set the filter.
* **A ported cabinet needs a subsonic filter.** Below its tuning nothing holds the cone. The recommended filter is a 24 dB per
  octave high-pass at 0.8 times the tuning; 0.75 to 0.85 is good. Below 0.65 times the tuning the verdict is `fail`. Compare
  `max_power_watts` with `max_power_without_hpf_watts` in `frequency_response` to see why.
* **Limits.** The verdict is `fail` if the input power is above `pe_watts`, the cone goes beyond `xmax_mm` above f3 (sealed) or
  above the tuning (ported), the air in the port is faster than 25 m/s, or the port is longer than the cabinet is deep or shorter
  than 20 mm. Above 17 m/s it is a warning. `safe` is true for `warn`, so read the `warnings` too.
* **A small-signal model.** The port air velocity follows from the volume velocity in the port at a constant voltage, without
  compression. The room, heat in the voice coil and filling are left out. Measure the impedance to confirm the tuning.
* **The cabinet is a proposal.** The inside dimensions are not cubic, and leave room for the driver and the port. The port is
  checked against this depth, not against that of a cabinet you already have.
* **An unsafe design is a result.** `ok` is true and `safe` is false. For `enclosure_compare`, `safe` is false only if no
  candidate is safe; an unsafe one is always ranked last.
* **The audit is a result.** It never refuses the contents of a plan: an unsafe, changed, incomplete or unreadable one has `ok`
  true and `safe` false, and `violations` in `audit` say why. Everything is worked out again from the inputs, and a stated result
  that differs is a violation. Pass the result of `enclosure_design`, the `design` or its `inputs`, or a plan of your own. It
  must state a preset or driver, `alignment`, `vb_liters` and `input_power_watts`, and for a ported cabinet also `fb_hz`, `port`
  and `subsonic_hpf_hz`.
* **Refusals.** For the other two tools, a value out of range or of the wrong type, true or false instead of a number, a missing
  driver value, and values that contradict each other are refused with `invalid_argument`. For an unknown field inside `driver`,
  `port` or a candidate, `reason` is `unknown_field`; for a Qtc that the driver cannot reach, it is `infeasible`.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Room treatment and acoustic panels

These tools use the calculations of the [treatment planner](../treatment-planner.md): how much a porous panel absorbs, how the
reverberation time (RT60) of a room changes with panels and bass traps, and whether a finished plan is safe. All three are
read-only and work the same in both modes. They use only their arguments: they store nothing, play nothing, contact no other
system and never change the live sound. They measure nothing themselves. `system_capabilities` lists them in the domain
`acoustics`.

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `treatment_porous` | Thickness and material of the panel | `thickness_mm: 100` (5 to 600), and either `preset: "mineral_wool_45kg"` or `flow_resistivity_pa_s_m2: 14000`; optional `air_gap_mm: 50` (default 0), `frequencies_hz: [63, 125, 250]` (up to 64; default third octaves from 50 to 5000 Hz) | `safe`, and `porous`: `verdict`, `nrc`, `quarter_wave_hz`, `octave_bands` and `absorption` with `alpha_normal` and `alpha_random` at each frequency, `material` (null without a preset), `checks`, `warnings` and `recommendations` |
| `treatment_plan` | Size of the room | `room_dimensions_m: [6, 5, 2.6]` or `{"length_m": 6, "width_m": 5, "height_m": 2.6}`; optional `surface_preset: "garage_concrete"` (default), `"drywall_workshop"` or `"treated_studio"`, `baseline_rt60_s: 1.4` (measured), `target_rt60_s: 0.5`, `target_mode_hz: 57`, `panels: [{"preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 100, "width_m": 0.6, "height_m": 1.2, "count": 8}]`, `bass_traps: [{"trap_type": "membrane", "target_hz": 57, "depth_mm": 150, "area_m2": 1, "count": 4}]` | `safe`, and `plan`: `verdict` (`pass`, `warn` or `fail`), `inputs`, `rt60` with the Sabine and Eyring values per octave band before and after, `treatment` with `coverage_pct` and the finished sizes, `target` with `met` and `needed_extra_absorption_m2`, `checks`, `violations`, `warnings` and `recommendations` |
| `treatment_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `verdict`, `violations`, `warnings`, `recommendations`, and `checks`: a list with `name`, `status` and `message` |

* **Presets.** The materials are `mineral_wool_45kg`, `mineral_wool_60kg`, `rigid_fiberglass_48kg`, `rigid_fiberglass_96kg`,
  `recycled_cotton_40kg` (not fire-rated) and `melamine_foam_10kg`. They are typical values, not those of one product: see
  [material presets](../treatment-planner.md#material-presets).
* **Panels and traps.** Each entry needs `area_m2`, or `width_m` and `height_m`, of one piece. A trap without a target frequency
  takes the room mode of the plan, and a missing size is worked out for that frequency. All fields are in the
  [plan format](../treatment-planner.md#plan-format).
* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. Somebody has to
  build and hang the treatment.
* **State the clearance.** Give `blocks_egress`, `blocks_ventilation` and `blocks_electrical` for every panel and trap, true or
  false. If one is missing, the check `clearance` is `skipped`, which does not make `safe` false; the audit warns about it.
* **An unsafe treatment is a result.** `ok` is true and `safe` is false if the verdict is `fail`: something blocks an exit, a vent
  or electrical equipment, material without a known fire rating is near a heat source, or the treatment does not fit the room.
  `safe` is true for `warn`, so read the `warnings` too. A missed target RT60 and too much damping are only warnings. One panel
  alone can only give warnings, so `safe` in the result of `treatment_porous` says nothing about the place or the fire safety.
* **An estimate.** The RT60 formulas assume an even sound field, which a small room does not have in the bass. Measure the room
  before and after.
* **The audit is a result.** It never refuses the contents of a plan: an unsafe, changed or unreadable one has `ok` true and
  `safe` false, and `violations` in `audit` say why. Everything is worked out again, and a verdict in the plan does not count.
  Pass the `plan` from `treatment_plan`, not the whole result around it, its `inputs`, or a plan of your own with the arguments of
  that tool and at least one panel or trap.
* **Refusals.** For the other two tools, a value out of range or of the wrong type, true or false instead of a number, a missing
  required value, an unknown field (also inside the room, a panel or a trap), and both or neither of `preset` and
  `flow_resistivity_pa_s_m2` are refused with `invalid_argument`. For a trap that cannot reach its frequency, `reason` is
  `no_solution`.

The Garage Audio MCP server and the on-platform agent do not have these tools. The agent harness has the same calculations as
[operations](../treatment-planner.md#agent-harness).

#### Power circuit budget and ground-loop safety

These tools check the AC side of a garage system: whether the audio gear and the workshop loads fit on one branch circuit, in
which order to switch them, and where hum comes from. All three are read-only and work the same in both modes. They use only their
arguments: they store nothing, play nothing, switch nothing, contact no other system and never change the live sound. They measure
nothing themselves. `system_capabilities` lists them in the domain `acoustics`.

**Never lift the safety earth and never bypass a GFCI or RCD.** Either can kill. No hum justifies it, and no tool here recommends it.

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `power_circuit_budget` | What is plugged in | `loads: [{"preset": "class_d_stereo_amp"}, {"preset": "powered_sub_12in", "quantity": 2}, {"name": "Vacuum", "category": "workshop_motor", "continuous_watts": 1100}]` (up to 32); optional `circuit: "us_15a_120v"` (default), `"us_20a_120v"`, `"eu_16a_230v"` or `"uk_13a_230v"`, or instead `voltage_v: 120` and `breaker_amps: 20` (5 to 20); `length_m: 15` (default, one way), `wire_awg: 14` or `12` (default 14 up to 15 A, otherwise 12), `gfci: true` (default) | `safe`, and `budget`: `verdict` (`pass`, `warn` or `fail`), `inputs`, `circuit`, `loads`, `totals`, `starting` with `worst_start_amps`, `voltage_drop`, `gfci_risks`, power_on_sequence and power_off_sequence, `critical_violations`, `checks`, `violations`, `warnings` and `recommendations` |
| `ground_loop_diagnose` | How the audio gear is connected, and what is heard | `interconnect: "unbalanced_rca_ts"`, `"balanced_xlr_trs"`, `"mixed"` or `"optical_spdif"`; `symptom: "mains_fundamental"`, `"second_harmonic"`, `"usb_whine_digital"`, `"rf_buzz"`, `"dimmer_buzz"` or `"turn_on_thump"`, or `observed_hz: 60`, or both; optional `mains_hz: 60` (default) or `50`, `ac_circuits: 2` (default 1), `usb_connection: "usb_direct"`, `"usb_isolated"` or `"none"` (default), `cable_tv_or_antenna_connected: true`, `parallel_power_cable_run_m: 3`, `proposed_fixes: ["Put a USB isolator in front of the DAC"]` (up to 16) | `safe`, and `diagnosis`: `verdict`, `inputs`, `assessment` with `most_likely`, `causes` with `rank`, `score` and `remedies`, `remediation` in order of priority, `screened_fixes`, `critical_violations`, safe_alternatives, `checks`, `violations`, `warnings` and `recommendations` |
| `power_plan_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `verdict`, `violations`, `warnings`, `recommendations`, `recalculated`, and `checks`: a list with `name`, `status` and `message` |

* **Loads.** The presets are `class_d_stereo_amp`, `class_ab_stereo_amp`, `powered_sub_12in`, `powered_sub_15in`,
  `usb_dac_interface`, `mini_pc_streamer`, garage_refrigerator, `air_compressor`, `table_saw`, `miter_saw`,
  `space_heater_1500w`, `mini_split_hvac` and `led_shop_lights`. They are typical values: take the nameplate if you can. Any value
  can be given on top of a preset. Without one, a load needs `name`, `continuous_watts` and `category`: audio_source, dac_dsp,
  power_amp, `subwoofer`, `workshop_motor`, `workshop_heater`, `appliance` or `lighting`. Also optional: `quantity`,
  `peak_watts`, `inrush_multiplier`, power_factor, `continuous_duty` and `gfci_sensitive`.
* **What fails a circuit.** More than the breaker rating in total, more than 80 % of it from loads that run for hours, a start above
  5 times the rating, wire that is too thin for the breaker, or a voltage drop above 10 %. Smaller excesses, a GFCI shared with a
  motor, heater or refrigerator, and a circuit without a GFCI are warnings.
* **Switching order.** On: workshop loads, then network and streamer, DAC and DSP, and amplifiers and powered subwoofers last. Off is
  the exact reverse, so no thump reaches the tweeters. `wait_after_s` is the pause after each step. Nothing is switched for you.
* **Proposed fixes.** A cheater plug, a 3-to-2 adapter, a lifted or cut ground and a bypassed GFCI are `rejected`: `safe` is false and
  `critical_violations` says why. A signal-only pin-1 lift on balanced gear and an isolation transformer are not. The screening
  knows English phrases only and refuses when in doubt, even "never use a cheater plug". `not_flagged` is not a proof of safety.
* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started.
* **An unsafe circuit or fix is a result.** `ok` is true and `safe` is false if the verdict is `fail`. `safe` is true for `warn`, so
  read the `warnings` too. The scores only put the causes in order; they are not probabilities.
* **The audit is a result.** It never refuses the contents of a plan. Pass the whole result of one of the other two tools, or the
  `budget` or `diagnosis` in it, optionally with `claimed_status`. Inputs alone fail, because results that are left out are a
  violation, as are changed ones, a wrong verdict, `applied` or `live_sound_changed` that is not false anywhere, and a ground lift
  or GFCI bypass in any text.
* **Refusals.** For the other two tools, a value out of range or of the wrong type, true or false instead of a number, a missing
  required value, and a preset together with `voltage_v` or `breaker_amps` are refused with `invalid_argument`. For an unknown field
  inside a load or a proposed fix, `reason` is `unknown_field`.
* **Not an inspection.** The figures are estimates. Leave fixed wiring to an electrician and follow the local code.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Blind listening tests, garage climate and shop noise

These tools plan and score blind listening tests, say what temperature, humidity and dust do to the sound and the equipment, and
estimate what shop noise masks and how much of the daily noise dose a session uses. All nine are read-only and work the same in both
modes. They use only their arguments: they store nothing, play nothing, contact no other system and never change the live sound. They
measure nothing themselves. `system_capabilities` lists them in the domain `acoustics`. The calculations are described under
[listening tests](../listening-test-advisor.md), [environment](../environment-advisor.md) and [noise floor](../noise-floor-advisor.md).

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `abx_test_plan` | Nothing; measured levels for a full check | optional `test_type: "abx"` (default), `"ab_preference"` or `"abc_hr"`, `trials: 16` (default, up to 500), `alpha: 0.05`, `target_power: 0.8`, `expected_accuracy: 0.85`, `seed: 4711`, `listening_spl_dba: 78`, `clip_seconds: 30`, `rest_seconds: 10`, `configs: [{"id": "a", "label": "Flat", "measured_spl_db": 78}, {"id": "b", "label": "New EQ", "measured_spl_db": 80}]` (2 to 6, all with `measured_spl_db` or all with `measured_lufs`) | `safe`, and `plan`: `status` (`pass`, `warn` or `fail`), `inputs`, `statistics` with `k_critical`, `power` and `recommended_trials`, `schedule`, `worksheet`, `session` with `niosh_dose`, `level_match` with a `trim_db` per configuration, `violations`, `warnings` and `recommendations` |
| `abx_test_score` | The answers of a finished test | `trials: 16`, and `correct: 13`, or for `ab_preference` instead `prefer_a: 11` and `prefer_b: 4`; optional `test_type`, `alpha` | `safe`, and `evaluation`: `verdict` (`statistically_significant`, `inconclusive` or `underpowered`), `p_value`, `proportion`, `wilson_ci_95`, `counted_trials`, `ties`, `recommended_trials`, `recommendation`, `violations` and `warnings` |
| `abx_test_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `status`, `violations`, `warnings`, `recommendations`, and `checks`: a list with `name`, `status` and `message` |
| `environment_drift_analyze` | Temperature and humidity, of one climate or of two | One climate: `ambient_temp_c: 5` and `relative_humidity_pct: 60`; optional `baseline_temp_c: 20`, `baseline_humidity_pct: 50`. Two climates: `winter: {"ambient_temp_c": 5, "relative_humidity_pct": 60}` and `summer: {...}`, or `baseline: {...}` and `current: {...}`. With either, optional `pressure_kpa: 101.325`, `distance_m: 3`, `room_modes_hz: [34, 57]` (up to 32), `port_tuning_hz: 32` | `safe`, `explanation`, and `drift`: `kind`, `status`, `speed_of_sound_shift_pct`, shifted room modes and `port_tuning`, `absorption` per band; for two climates also `seasons` and `seasonal_profile` |
| `environment_endurance_assess` | Temperature and humidity | `ambient_temp_c: 35`, `relative_humidity_pct: 60`; optional `equipment_surface_temp_c: 12`, `amp_max_ambient_c: 40`, `amp_min_operating_c: -10`, `amp_topology: "class_d"`, `enclosure_type: "ported"`, `surround_material: "rubber"`, `dust_class: "clean"` (default), `"woodshop"`, `"metalshop"` or `"auto_bay"`, `equipment_ip_rating: "IP20"`, `has_fan_or_filter: true`, `ventilation_clearance_cm: 10`, `duty_hours: 6`, and the baseline, pressure and distance as above | `safe`, and `environment`: `status`, power_on_allowed, `recommended_trim_db`, `dew_point_margin_c`, `warm_up_minutes`, `thermal_derating_factor`, `inspection_interval_days`, `checks`, `violations`, `warnings` and `recommendations` |
| `environment_plan_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: as for `abx_test_audit`, with `audited_kind`, `recomputed_status` and power_on_allowed |
| `noise_floor_assess` | The noise: a preset, octave bands or a level in dBA | Exactly one of `preset: "box_fan"`, `octave_bands_db: {"63": 52, "125": 45, "250": 40, "500": 37, "1000": 35, "2000": 32, "4000": 28, "8000": 24}` and `ambient_dba: 48`; optional `ambient_dbc: 60` (not with a preset), `target_listening_dba: 75`, `session_minutes: 60` (up to 240), `safe_ceiling_dba: 85` (can only be lowered) | `safe`, and `noise`: `status`, `nc`, `c_minus_a_db`, `masking_margins`, `dynamic_range_window_db`, `combined_leq_dba`, `dose_pct`, `remaining_playback_minutes`, `recommended_trim_db`, `pause_music_recommended`, `hearing_protection_recommended`, `checks`, `violations`, `warnings` and `recommendations` |
| `noise_exposure_plan` | The parts of the day | `segments: [{"label": "Sawing", "minutes": 20, "preset": "table_saw", "hearing_protection_nrr": 30}, {"minutes": 90, "level_dba": 50, "music_dba": 75}]` (up to 32); optional `target_spl_dba: 75`, `hearing_protection_nrr: 25` for segments without their own | `safe`, and `exposure`: `status`, `segments`, `dose_pct`, `protected_dose_pct`, `twa_dba`, `remaining_safe_minutes`, `remaining_limited_by`, `recommended_trim_db`, `pause_music_recommended`, `checks`, `violations`, `warnings` and `recommendations` |
| `noise_plan_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: as for `abx_test_audit`, with `audited_kind` and `recomputed_status` |

* **Keep the test blind.** `schedule`, `seed` and `inputs` in a plan reveal the answers: show the listener only the `worksheet`.
  Without a `seed` the schedule is always the same. Without `configs` the plan warns that the levels are not verified.
* **A score is not a preference.** `safe` in a score only means that no check failed; read the `verdict`. `inconclusive` does not
  prove that there is no difference, and no tool can tell from the answers whether the levels were matched.
* **One climate or two.** With one climate, `environment_drift_analyze` runs `compute_air_acoustics`: the air now against the
  baseline of the tuning, 20 °C and 50 % unless stated. The equipment is not assessed, so `safe` says nothing about switching it on.
  With `winter` and `summer`, or `baseline` and `current`, it runs `compare_seasons`: the drift from the first to the second, and
  whether the equipment may be switched on in each. `kind` and `explanation` say which was done. One climate beside two, half a pair
  and a mixed pair are refused.
* **Cuts only.** Every trim is 0 or negative. Noise is never a reason to play louder: from 80 dBA of tool noise the advice is to pause
  the music. Presets are typical estimates; measure with a sound level meter if you can.
* **An unsafe result is a result.** `ok` is true and `safe` is false if the status is `fail`: a session that is too loud, condensation,
  metal dust on open electronics, or a noise dose above 100 %. `safe` is true for `warn`, so read the `warnings` too.
* **The audits are results.** They never refuse the contents of a plan. Pass the whole result of one of the other two tools of the same
  group, or the object in it, unchanged and with its `inputs`. Everything is worked out again: missing, unknown or changed values, a
  boost, and `applied` or `live_sound_changed` that is not false all fail. For climate and noise, `audit.ok` alone only says that the
  result is genuine; `safe` is true only if the garage it describes has no failed check either.
* **Refusals.** For the other six tools, a value out of range or of the wrong type, true or false instead of a number, a missing value
  and an unknown field are refused with `invalid_argument`. Where the calculation names a more exact cause, it is in `reason`, such as
  `unknown_field`, `missing_field`, `conflicting_fields` or `too_long`.
* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. The figures are
  estimates: no medical advice, no workplace noise assessment and no substitute for the data sheet of the equipment.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Speaker coverage, stereo imaging and phase

These tools say where aimed speakers can be heard clearly, where the first reflections of a stereo pair hit the walls, how alike its
two channels are at the seat, and whether two channels add up or cancel around a crossover. All nine are read-only and work the same
in both modes. They use only their arguments: they store nothing, play nothing, contact no other system and never change the live
sound. They measure nothing themselves. `system_capabilities` lists them in the domain `acoustics`. The calculations and all input
fields are described under [coverage](../coverage-advisor.md), [imaging](../imaging-advisor.md) and [phase](../phase-advisor.md).

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `coverage_evaluate` | Room size, and the position and aim of each speaker | `room: {"length_m": 7, "width_m": 6, "height_m": 2.8, "surface_class": "drywall"}` (or a measured `rt60_s`), `speakers: [{"name": "Left", "type": "piston", "x_m": 0.3, "y_m": 1, "z_m": 2.2, "azimuth_deg": 0, "elevation_deg": -10, "woofer_diameter_mm": 165, "tweeter_diameter_mm": 25, "crossover_hz": 2500}]` (1 to 8; a `waveguide` or `horn` has `horizontal_deg`, `vertical_deg` and `di_db` or `q` instead; optional `level_db` of 0 or less and `delay_ms`), `zones: [{"name": "Workbench", "x_m": 2.5, "y_m": 2.6, "ear_height_m": 1.6, "primary": true}]` (1 to 12) | `safe`, and `coverage`: `verdict` (`pass`, `warn` or `fail`), `zones` with `hf_drop_4khz_db`, `direct_to_reverberant_db`, `intelligibility` and `interference`, `adjustments` per speaker, `projected`, `checks`, `violations`, `warnings` and `recommendations` |
| `coverage_map` | The same, without zones | `room` and `speakers` as above; optional `zones`, `grid_x: 10` and `grid_y: 10` (default, 2 to 20), `listener_height_m: 1.2` (default) | `safe`, and `map`: `verdict`, `grid`, `cells` with spl_db, `direct_db`, `hf_drop_4khz_db` and `spot` (`dead`, `hot` or null), `summary`, `checks`, `violations`, `warnings` and `recommendations` |
| `coverage_plan_audit` | Nothing | `plan: {...}`: a result of `coverage_evaluate`, or `room`, `speakers` and `zones` with optional `adjustments`, `eq: [{"freq_hz": 250, "gain_db": -3, "q": 2}]` and `claimed` | `safe`, and `audit`: `verdict`, `evaluation_verdict`, `violations`, `warnings`, `recommendations`, and `checks`: a list with `name`, `status` and `message` |
| `imaging_mirror_points` | Room size, and the positions of both speakers and the head | `room: {"length_m": 6, "width_m": 5, "height_m": 2.6}`, `speakers: {"left": {"x_m": 1.5, "y_m": 1, "z_m": 1.2}, "right": {"x_m": 3.5, "y_m": 1, "z_m": 1.2}}`, `listener: {"x_m": 2.5, "y_m": 2.7, "z_m": 1.2}`; optional `workbench_height_m: 0.9`, `absorption: {"left_wall": 0.6}` (0 to 1), `speed_of_sound_mps` | `safe`, and `reflections`: `verdict` (`well_controlled`, `early_reflections_present` or `comb_filtering_risk`), `reflections` with `mirror_point`, `delay_ms`, `relative_level_db`, `f_null_1_hz` and `haas_zone`, `prioritized` with what to do, `summary`, `warnings` and `notes` |
| `imaging_comb_filter` | The same | As for `imaging_mirror_points`, without `workbench_height_m` | `safe`, and `symmetry`: `verdict` (`symmetric`, `slightly_asymmetric` or `asymmetric`), `itd_ms`, `ild_db`, `stereo_angle_deg`, `delta_t_sidewall_diff_ms`, `phantom_center`, `seat_offset_cm`, `recommended_delay_ms`, `recommended_trim_db`, `warnings` and `recommendations` |
| `imaging_plan_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `violations`, `warnings`, and `checks`: for each check, `ok` and `message` |
| `phase_crossover_align` | The crossover, and how much later the second channel arrives | `pair: "sub_main"`, `"stereo"` or `"biamp"`; for the first and the last also `crossover_topology: "LR4"` (`LR2`, `LR4`, `BW2`, `BW4` or `none`) and `crossover_hz: 80`; optional `delay_ms: 3` (0 or more), `polarity_a`, `polarity_b: "inverted"`, `level_a_db` and `level_b_db` (0 or less), `tweeter_hpf_hz` (800 or more, only for `biamp`), `measured_phase_difference: [{"freq_hz": 80, "phase_deg": -90}]` | `safe`, and `summation`: `verdict` (`aligned`, `partial_loss` or `cancellation`), `null_depth_db`, `sum_at_crossover_db`, `summed_ripple_db`, `recommended` with the delay and polarity to set, `curve`, `warnings` and `recommendations` |
| `phase_group_delay` | A list of filters, a measurement, or both | `sections: [{"type": "highpass", "topology": "BW4", "freq_hz": 25}, {"type": "ported", "fb_hz": 35, "ql": 7}]` (also `lowpass`, `sealed` and `allpass`), `measured: [{"freq_hz": 50, "magnitude_db": 0, "phase_deg": 0}, ...]` (8 to 512); optional `freq_min_hz: 20`, `freq_max_hz: 20000`, `points: 121` | `safe`, and `group_delay`: `verdict` (`below_threshold`, `bass_overhang`, `transient_smear`, both, or `not_evaluated` without sections), `group_delay` with `peak`, `worst`, `audible_ranges` and `curve`, `measured_dips` with a `classification`, `warnings` and `recommendations` |
| `phase_plan_audit` | Nothing | `plan: {...}`: a result of one of the two, or `summation`, `group_delay` or both, with optional `eq` | `safe`, and `audit`: `violations` and `warnings` |

* **Two sets of coordinates.** For coverage, `x_m` runs along the length of the room and `y_m` along the width, from one corner. For
  imaging, `x_m` runs along the width from the left wall, and `y_m` along the length from the wall behind the speakers.
* **Cuts only, and never boost a comb null.** Every trim and gain is 0 or negative. A null grows with the direct sound, so a boost only
  costs headroom: move the speaker or the seat, treat the surface, or correct the delay or polarity.
* **An unsafe layout is a result.** `ok` is true and `safe` is false in these cases:
  * coverage: the `verdict` is `fail`, such as a speaker in the way of a head, or severe comb filtering in a primary zone. For a map only
    the mounting can fail; dead spots are warnings;
  * imaging: the `verdict` is `comb_filtering_risk`, as in most bare garages, or `asymmetric`;
  * phase: a `cancellation`, a tweeter without a high-pass, audible group delay, or a measured dip that is `non_minimum_phase`.

  `safe` is true for smaller problems, so read the `warnings` too. For `phase_crossover_align` it is about the values given, not about
  `recommended`.
* **The audits are results.** They never refuse the contents of a plan. Pass the whole result of one of the other tools of the same
  group, or the object in it, unchanged and with its `inputs`. Everything is worked out again: changed values, a boost, and `applied` or
  `live_sound_changed` that is not false all fail. A result of `coverage_map` cannot be audited.
* **What `safe` means in an audit.** For coverage, the plan is genuine and its layout does not fail. For imaging, only that the report is
  genuine: a true report of a room with comb filtering passes. For phase, the result is genuine, a tweeter has its high-pass, and no
  cancellation is left with the `recommended` change; audible group delay does not fail it.
* **Refusals.** For the other six tools, a value out of range or of the wrong type, a missing value and an unknown field are refused with
  `invalid_argument`. Where the calculation names a more exact cause, it is in `reason`, such as `missing_parameter`.
* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. The figures are estimates
  from simple models: change one thing at a time by hand, then measure and listen.

The Garage Audio MCP server and the on-platform agent do not have these tools.

#### Maintenance, cables and profile comparison

These tools say how far a checkup drifted from the baseline and which maintenance task is due, whether a cable suits its run, and
whether a new audio profile protects the speakers less than the old one. All nine are read-only and work the same in both modes. They
use only their arguments: they store nothing, play nothing, contact no other system and never change the live sound. They measure
nothing and do not read the active profile. `system_capabilities` lists them in the domain `acoustics`. The calculations and all input
fields are described under [maintenance](../maintenance-advisor.md), [cabling](../cabling-advisor.md) and
[profile comparison](../profile-diff-advisor.md).

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `maintenance_drift` | Two checkups, measured in the same way | `baseline: {"spl_db": 85, "thd_pct": 0.4}`, `current: {"spl_db": 83, "thd_pct": 0.5}`; also noise_floor_dbfs, `channel_balance_db`, crossover_phase_shift_deg and `usb_xruns_per_hour`, with at least one metric in both | `safe`, and `drift`: `severity` (`ok`, `warn` or `action_required`), `verdict` (`healthy`, `monitor` or `inspect_now`), `metrics`, `likely_causes`, `inspection_checklist`, `violations`, `warnings` and `recommendations` |
| `maintenance_schedule` | At least one value | `days_since_gfci_test: 12`, `days_since_config_backup: 40`, `days_since_terminal_check`, `days_since_amp_dust_clean`, `days_since_baseline_sweep`, `environment_class: "conditioned"` (default), `"unconditioned_mild"` or `"unconditioned_dusty_humid"` | `safe`, and `schedule`: `severity`, `verdict` (`safety_task_due`, maintenance_due, maintenance_due_soon or `up_to_date`), `due_now`, `due_soon`, `up_to_date`, `not_recorded`, `violations`, `warnings` and `recommendations` |
| `maintenance_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `violations`, `warnings`, `recomputed_severity`, `recomputed_verdict`, and `checks`: a list with `name`, `status` and `message` |
| `cabling_speaker_run` | Gauge, length one way, and impedance | `awg: 14` (10 to 22), `length_m: 8` or `length_ft: 26`, `nominal_impedance_ohm: 8`; optional `min_impedance_ohm`, `conductor: "copper"` (default) or `"cca"`, `amp_damping_factor: 200` (default), `continuous_power_w`, `routing: "exposed"` (default), `"in_wall"`, `"conduit"` or `"overhead_garage"`, `jacket_rating: "none"` (default), `"cl2"`, `"cl3"`, `"cmr"` or `"plenum"` | `safe`, and speaker_run: `severity`, `verdict` (`suitable`, `improve` or `do_not_use_as_is`), `flags`, `round_trip_resistance_ohm`, `loss_db_nominal`, `loss_db_min`, `damping_factor_speaker`, `cable_loss_w`, `recommended_copper_awg`, `violations`, `warnings` and `recommendations` |
| `cabling_interconnect_run` | The line, its length, the source, the cable data, and the AC wiring alongside | `topology: "balanced_xlr"`, `"balanced_trs"`, `"unbalanced_rca"` or `"unbalanced_ts"`, `length_m` or `length_ft`, `source_impedance_ohm: 100`, `capacitance_pf_per_m: 100`, `parallel_ac_exposure: "none"`, `"near_120v_branch"`, `"near_240v_compressor_or_welder"` or `"fluorescent_ballast"`; optional `load_impedance_ohm: 10000` (default) | `safe`, and `interconnect_run`: `severity`, `verdict` and `flags` as above, `attenuation_20khz_db`, `corner_hz`, `hum_risk` (`low`, `moderate` or `high`), `violations`, `warnings` and `recommendations` |
| `cabling_audit` | Nothing | `plan: {...}` | As for `maintenance_audit` |
| `profile_diff_compare` | Both profiles | `before: {"topology": "biamp", "tweeter_highpass_hz": 2000, "limiter_ceiling_dbfs": -6, "peq_bands": [{"freq_hz": 50, "gain_db": -4, "q": 4}]}`, `after: {...}` with the same fields; optional `max_safe_ceiling_dbfs: -3` and `notes` | `safe`, and `diff`: `migration_verdict` (safe_upgrade, `review_changes` or `safety_regression_blocked`), `changed_fields`, `deltas`, `blocking_regressions` with a `fix`, `checks`, `violations`, `warnings` and `recommendations` |
| `profile_diff_migration_plan` | The same | As for `profile_diff_compare` | `safe`, and `migration`: `verdict` (`pass`, `review` or `fail`), `blocked`, `steps` in order, `blocking_regressions`, `violations`, `warnings` and `recommendations` |
| `profile_diff_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: as for `maintenance_audit`, but with `recomputed_status` and `recomputed_migration_verdict` |

* **An unsafe result is a result.** `ok` is true and `safe` is false if the `status` inside is `fail`: a system to inspect now, a GFCI
  test or configuration backup that is due, a cable that must not be used as it is, or a profile that loses a protection. `safe` is
  true for `warn`, so read the `warnings` and `flags` too.
* **What is left out counts against you.** A task without a record is due now, and a protection that `after` does not state is lost.
  An unstated `jacket_rating` counts as unrated: never use a cable with the flag `unrated_concealed_cable`, whatever `safe` says.
  The local code has the last word on cables in walls and ceilings.
* **A plan is a checklist for a person.** A blocked migration has no `steps`. Otherwise they start with a snapshot to go back to.
* **The audits are results.** They never refuse the contents of a plan. Pass the whole result of one of the other two tools of the same
  group, or the object in it, unchanged and with its `inputs`; or an object with `inputs` and `result`. Everything is worked out again:
  missing, unknown or changed values, and `applied` or `live_sound_changed` that is not false all fail. For profiles, text that tells to
  weaken a protection fails as well. `audit.ok` alone only says that the result is genuine; `safe` also needs the result to be safe.
* **Refusals.** For the other six tools, a value out of range or of the wrong type, a missing value and an unknown field are refused with
  `invalid_argument`. Where the calculation names a more exact cause, it is in `reason`, such as `unknown_field` or `missing_field`.
* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. Switch the system off
  and unplug it before you touch any wiring.

#### Rack heat, passive crossovers and diffusers

These tools say whether an amplifier cabinet stays cool, which passive parts protect a tweeter or split a two-way speaker, and how to
cut and hang a diffuser. All nine are read-only and work the same in both modes. They use only their arguments: they store nothing,
play nothing, contact no other system and never change the live sound. They read no sensor and switch no fan. `system_capabilities`
lists them in the domain `acoustics`. The calculations and all input fields are described under
[rack heat](../rack-thermal-advisor.md), [passive crossover](../passive-crossover-advisor.md) and [diffusers](../diffuser-advisor.md).

| Tools | Needs | Key arguments | Returns |
|---|---|---|---|
| `rack_thermal_heat_load` | The devices | `devices: [{"kind": "amp_class_d", "rated_output_w": 400, "count": 2}, {"kind": "sbc_host", "load_w": 10}]`; optional `ambient_c: 25` (default) or `ambient_f`, `cabinet_width_mm`, `cabinet_height_mm` and `cabinet_depth_mm` together or `cabinet_volume_l`, `cabinet_surface_m2`, `cabinet_material: "steel_sheet"` (default), `"wood"` or `"plastic"` | `safe`, and `heat_load`: `severity` (`ok`, `warn` or `action_required`), `verdict` (`suitable`, `improve` or `do_not_use_as_is`), `flags`, `total_heat_w`, `devices`, passive_capacity_w, `cooling_needed` (`passive`, `active` or `unknown`), `violations`, `warnings` and `recommendations` |
| `rack_thermal_ventilation` | The heat | `total_heat_w: 150` or `devices`; optional the room and cabinet as above, `target_max_internal_c: 45` (default, at most 50), `intake_exhaust_layout: "passive_vents"` (default), `"sealed"`, `"active_exhaust"` or `"push_pull"`, `vent_area_cm2`, `fan_cfm`, `fan_count`, `fan_dba_at_1m`, `dust_filter_class: "none"` (default), `"coarse_mesh"`, `"merv8"`, `"merv11"` or `"hepa"` | `safe`, and `ventilation`: `severity`, `verdict` and `flags` as above, `required_cfm`, `required_free_air_cfm`, `effective_cfm`, `internal_c`, `thermal_headroom_c`, `fan_noise_dba`, `violations`, `warnings` and `recommendations` |
| `rack_thermal_audit` | Nothing | `plan: {...}` | `safe`, and `audit`: `violations`, `warnings`, `recomputed_severity`, `recomputed_verdict`, and `checks`: a list with `name`, `status` and `message` |
| `passive_crossover_tweeter_cap` | DSP crossover and tweeter impedance | `dsp_crossover_hz: 2500`, `tweeter_impedance_ohm: 6` (or `tweeter_re_ohm` or `tweeter_z_at_crossover_ohm`, which mean the same); optional `cap_corner_ratio: 0.5` (default) or target_corner_hz, amp_rated_w, `cap_type`, `cap_voltage_rating_v`, `e_series: 24` (default) or `12` | `safe`, and `tweeter_cap`: `severity`, `verdict` and `flags` as above, `standard_cap_uf`, `actual_corner_hz`, `attenuation_db_at_crossover`, phase_shift_deg_at_crossover, `min_cap_voltage_v`, `recommended_cap_voltage_v`, `violations`, `warnings` and `recommendations` |
| `passive_crossover_network` | Crossover, type of filter and both impedances | `crossover_hz: 2500`, `topology: "lr2_12db"`, `"bw2_12db"` or `"bw1_6db"`, `woofer_impedance_ohm: 8`, `tweeter_impedance_ohm: 6`; optional `tweeter_attenuation_db: -3` or `attenuation_db: 3`, `woofer_re_ohm` with `woofer_le_mh`, amp_rated_w, `inductor_dcr_ohm` | `safe`, and `network`: `severity`, `verdict` and `flags` as above, `woofer_low_pass`, `tweeter_high_pass`, `l_pad`, `zobel`, `min_cap_voltage_v`, `inductor_insertion_loss_db`, `violations`, `warnings` and `recommendations` |
| `passive_crossover_audit` | Nothing | `plan: {...}` | As for `rack_thermal_audit` |
| `diffuser_qrd_design` | Order, design frequency and well width | `order_n: 7` (11, 13, 17, 19 or 23), `design_frequency_hz: 500`, `well_width_m: 0.05`; optional `periods`, `panel_height_m`, `fin_thickness_m`, `back_thickness_m`, `end_cap_thickness_m`, `material: "plywood"` (default) or `material_density_kg_m3`, `temperature_c` or `speed_of_sound_m_s`, `listener_distance_m`, `mounting: "wall"` (default) or `"ceiling"`, `joist_lag_bolts: false` (default), `drywall_anchor_limit_kg`, `ceiling_unsupported_limit_kg` | `safe`, and `qrd`: `severity`, `verdict` and `flags` as above, `well_depths_m`, `diffusion_band_low_hz`, `diffusion_band_high_hz`, `min_listening_distance_m`, `cut_list`, `estimated_weight_kg`, `stud_mounting_required`, `ceiling_mounting_unsafe`, `violations`, `warnings` and `recommendations` |
| `diffuser_skyline_design` | Order, design frequency and block width | `order_n: 7` (5, 11 or 13), `design_frequency_hz: 1000`, `block_width_m: 0.05`; optional `backing_thickness_m`, `backing_density_kg_m3`, and material, sound, listener and mounting as above | `safe`, and `skyline`: as for `qrd`, but with `height_matrix_m`, `blocks_present` and `total_lumber_length_m` instead of `well_depths_m` |
| `diffuser_audit` | Nothing | `plan: {...}` | As for `rack_thermal_audit` |

* **An unsafe result is a result.** `ok` is true and `safe` is false if the `status` inside is `fail`: a cabinet that gets too hot, a
  tweeter crossover below 800 Hz, a polarized capacitor or one with too low a voltage rating, a passive boost, a diffuser without a
  usable band, or a panel too heavy for a ceiling without bolts into the joists.
* **`safe` is true for `warn`, and a warning can mean "not known".** Without a cabinet, `cooling_needed` is `unknown`; without
  `fan_cfm` or `vent_area_cm2` the airflow is not known. Neither says that the rack stays cool. A capacitor without `cap_type` or
  amp_rated_w was not checked for them. A panel with `stud_mounting_required` must be screwed into the studs, whatever `safe` says.
* **Passive parts are a second line of defence.** Keep the DSP high-pass of the tweeter on. A design that is refused has no figures.
* **The audits are results.** They never refuse the contents of a plan. Pass the whole result of one of the other two tools of the same
  group, or the object in it, unchanged and with its `inputs`; or an object with `inputs` and `result`. Everything is worked out again:
  missing, unknown or changed values, and `applied` or `live_sound_changed` that is not false all fail. `audit.ok` alone only says that
  the result is genuine; `safe` also needs the result to be safe.
* **Refusals.** For the other six tools, a value out of range or of the wrong type, a missing value and an unknown field are refused with
  `invalid_argument`. Where the calculation names a more exact cause, it is in `reason`, such as `unknown_field`, `missing_field` or
  `conflicting_fields`.
* **Only a plan.** Every result has `applied` and `live_sound_changed` false, and says that no playback started. Switch the system off
  and unplug it before you work on a rack or a speaker, and weigh a finished panel before you hang it.

#### Acoustic measurement history, comparison and drift

These tools keep measured frequency responses, compare two of them and report when the room or the system has moved
away from a reference. The [acoustic history](../acoustic-history.md) page describes the calculations. They work the
same in both modes, play nothing, contact no other system and never change the live sound. The snapshots are in this
server's `state_dir`, apart from the history of the dashboard.

| Tools | Needs | Key arguments | Effect |
|---|---|---|---|
| `acoustic_history_list` | Nothing | optional `tag`, `source`, `limit` (1 to 64, default 20) | Snapshots, newest first, with metrics and `band_count` but without bands |
| `acoustic_history_get` | Nothing | `snapshot_id` | One snapshot with all its bands. An unknown id is refused with `not_found` |
| `acoustic_history_record` | `allow_write` | `label`, `bands: [{freq_hz, db}, ...]`; optional `tags`, `notes`, `source`, `topology`, `active_scene`, `metrics`, `dsp_summary: {...}`, `recorded_at` | Stores a measurement at once and returns it. Does not measure |
| `acoustic_history_compare` | Nothing | `before_id`, `after_id` | Level change at each frequency, smoothness, balance, headroom, a verdict, `affected_bands` and `guidance` |
| `acoustic_history_drift` | Nothing | optional `snapshot_id` (default the newest), `reference_id` (default the pinned reference, or else the earliest), `thresholds: {...}` | `status`, `severity` (`none`, `warning`, `critical` or `unknown`), `findings`, `affected_bands` and `guidance` |

* **Private values.** IP addresses, host and tailnet names, local paths and secrets are refused with `invalid_argument` in
  every text and anywhere in the DSP summary; the message names the field, not the value. Long random-looking strings are
  refused too, so name another snapshot by its label in `notes`, not by its id.
* **Storage.** One private file (mode 0600) that is replaced as a whole. It holds 64 snapshots; then each new one drops the
  one recorded first and `dropped_snapshot_ids` names it. There is no confirmation step. A damaged file is refused with
  `storage_invalid` and not changed.
* **Reference.** No ops tool pins or deletes a snapshot. The earliest one can be dropped from a full history, so record an
  accepted tuning with a tag and pass its id as `reference_id`.
* **Comparison.** Only frequencies inside the range of both snapshots count, and missing levels are interpolated over the
  logarithm of the frequency. Snapshots without a common range are refused. Compare only measurements made with the
  same microphone, position and level.
* **Drift.** Thresholds are `max_band_shift_db` (3), `channel_imbalance_db` (2), `sub_level_drop_db` (3.5),
  `headroom_drop_db` (3) and `smoothness_regression_pct` (25). At twice its threshold a finding is `critical`. With fewer
  than two different snapshots `status` is `insufficient_data` and `severity` is `unknown`.
* **Never a boost.** Every comparison has `eq_policy` `cut_only` and `do_not_boost` true. A range that rose is a
  `cut_only_peq_candidate`; one that fell is `reposition_only`. Guidance is text: nothing runs it.

The Garage Audio MCP server and the on-platform agent do not have these tools.

Things worth knowing before you rely on a tool:

* `measure_calibration_fetch` is the only tool that contacts the internet. It is in the
  write tier. The example configuration notes that the miniDSP download is unverified
  against a real serial number and that the site's `robots.txt` disallows `/`.
* In the Docker topology CamillaDSP's websocket is inside a container with no network.
  That is intended. Set `worker.url` (worker mode): corrections, DSP changes and
  measurement then go through the device worker, and the `dsp_get_*` tools answer
  `private_by_design`. Without `worker.url` on such a host the websocket `dsp_*` tools and `room_apply_correction` return
  `camilladsp_unreachable` and the measure tools return `stack_not_ready`. See
  [troubleshooting](troubleshooting.md#camilladsp-websocket-not-reachable-by-design).
* On the worker path EQ is cut-only: at most 6 filters per channel, −12 to 0 dB, no boost.
  Peaking filters take 20 to 1000 Hz and Q 0.5 to 10. Each speaker can have one `Lowshelf`
  (20 to 500 Hz) and one `Highshelf` (1000 to 16000 Hz) among them, with Q 0.4 to 0.7071. A
  sub takes no `Highshelf`, and nothing above 300 Hz. Apply and revert stop playback; press Play again.
* `recover_audio_stack` starts or restarts the owner unit. That can make sound.

Workflows: [ops-mcp.md](../ops-mcp.md) (running, configuration, security, every tool),
[ops-mcp-room-correction.md](../ops-mcp-room-correction.md) (from a measurement to a
bounded correction), [ops-mcp-measurement.md](../ops-mcp-measurement.md) (built-in sweeps,
guided microphone placement, calibration files).

## Remote MCP

**Not deployed.** Its documentation is headed "source only, unactivated". Do not expect an
endpoint to exist.

What the source contains (`garage_audio/remote_mcp.py`, `garage_audio/remote_oauth.py`):

* Three sanitized status tools, each taking exactly `{}` (table below). One resource:
  `garage://remote/status`.
* The registry tools of the Garage Audio MCP server, as far as the token's scopes allow:
  `garage:read` gives the reading tools; `garage:read` with `garage:control` gives all of them,
  applied directly. A token that has only `garage:read` never gains control.
* `GARAGE_REMOTE_READ_ONLY=true` (`create_app(read_only=True)`) offers the reading tools only,
  whatever the token says.
* Streamable HTTP with an `Authorization: Bearer` access token, validated as an OAuth 2.1
  resource server against an issuer and a JWKS file.
* Configuration only through environment variables, all required except the one above:
  `GARAGE_REMOTE_RESOURCE`, `GARAGE_REMOTE_ISSUER`, `GARAGE_REMOTE_JWKS_FILE`,
  `GARAGE_REMOTE_POLICY_FILE`, `GARAGE_REMOTE_SOURCE_REVISION`.

| Group | Tools |
|---|---|
| Remote status | `garage_status`, `garage_capabilities`, `garage_diagnostics` |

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
| Garage Audio MCP HTTP bearer token | The file named by `--token-file`, mode 0600 | The MCP server; your client sends it as a header | Only as the client's `Authorization` header |
| Ops MCP HTTP bearer token | The file named by `server.token_file`, mode 0600 | The ops MCP server; your client sends it as a header | Only as the client's `Authorization` header, stored however your client stores secrets |
| Remote MCP access token | Issued by an OAuth provider | Not deployed | Not applicable |

General rules that the code enforces or the documentation states: tokens are read from
files that only their owner can read; they are never logged or returned by tools
(`get_ops_config` shows only whether one is configured); and they do not belong in `.env`,
Git, chat messages or MCP tool arguments.

## Checking this page against the code

```sh
python3 scripts/check-mcp-docs.py
```

Run it after adding, renaming or removing a tool. It checks each server's section of this page and
ignores fenced code blocks. It fails, and names the tool, in two cases:

* **A tool in the source is not in a tool table.** Only backticked names in table columns headed
  `Tools` or `Legacy name` count. A mention in prose, in a list, or in another column or table does
  not. For the ops server, only the part below "Ops tools" is read.
* **The section names a tool that the server does not have.** This covers every backticked name,
  also in prose, that is a tool of another server or starts with the first word of any tool, such as
  `playback_`. If the name is there on purpose and is not a tool, add it to `NOT_TOOLS` in the script.

It does not check the descriptions, the counts in the text, or whether a tool is in the right row. It
needs no installed packages, starts no server, and CI runs it.

Expected: one line per server with the same number in the code and documented, and exit status 0.
