# Operator MCP server (garage-audio-ops)

An MCP server an operator's AI agent can use to inspect, recover and tune the garage
audio stack: Music Assistant, Squeezelite and Spotify Connect in Docker, through
PipeWire and CamillaDSP to the USB interface, amplifiers, two mains and a sub, all run
by the `garage-audio-network` supervisor ([audio recovery](audio-recovery.md)).

**For normal use, connect to the [Garage Audio MCP server](guides/mcp.md) instead.** It is the
canonical server and controls the whole system. This one adds host-side detail that a
container cannot offer: microphone capture and guided measurement, a legacy native
CamillaDSP, and supervisor and container inspection. It also has read-only planners for
[placement](placement-advisor.md), [limiters](limiter-advisor.md),
[amplifiers and cables](amp-matching.md) and [speaker enclosures](enclosure-advisor.md), which need
no audio hardware. Its `agent_ask` tool hands a request to
the on-platform agent through the dashboard.

**Changes apply directly by default.** No human record or confirmation is needed. The
[speaker-protection limits](#speaker-protection-limits) always apply. An operator can
tighten the server: see [the switches](#security-model) and
[optional human approval](#human-approval).

The room-correction workflow is described in [ops MCP room correction](ops-mcp-room-correction.md).
Built-in room measurement (log sweeps through the stack, guided mic placement, room model)
is described in [ops MCP measurement](ops-mcp-measurement.md).

## Two modes: worker (Docker stack) and legacy

The server changes DSP and plays measurement signals through exactly one of two paths,
chosen by configuration:

| | **Worker mode** (`worker.url` set) | **Legacy mode** (`worker.url` null) |
|---|---|---|
| For | The Docker stack | A native install where CamillaDSP's websocket is on host loopback |
| DSP writer | The device worker only | This server, over the CamillaDSP websocket |
| Measurement signal | Rendered and played by the device worker | `measurement.play_argv` into the stack sink |
| Microphone capture | This server, on the host (`measurement.record_argv`) | The same |
| Who enforces the limits | The worker, and this server before it | This server |
| Tools for a change | `room_apply_correction`, `room_revert_correction`, and the `dsp_*` tools for EQ, delay, gain, crossover, snapshots, presets and A/B | `room_apply_correction`, the websocket `dsp_*` write tools, `dsp_restore_backup` |

Worker mode is one path:

```
agent -> ops MCP (host) -> dashboard /api/operations (loopback HTTP, automation token)
      -> device worker -> audio.config.* / audio.measure.*
```

The device worker is the only process that opens the DAC, so it is the only DSP writer
and the only sound source. **The websocket path is retired on the Docker stack:** with
`worker.url` set, `dsp_update_peq`, `dsp_set_channel_delay` and `dsp_set_channel_gain` go through
the worker instead ([DSP tools in worker mode](guides/mcp.md#dsp-tools-in-worker-mode)), and
`dsp_set_main_volume`, `dsp_set_mute`, `dsp_confirm_change` and `dsp_restore_backup` are refused with
`not_available_worker_mode` and a pointer to the worker tools. The `dsp_get_*` read
tools do not fail; they return the worker's accepted configuration or status with
`dsp_evidence: "private_by_design"`. Do not publish or proxy CamillaDSP's websocket
([DAC isolation](dac-isolation.md)).

`tuning_status` (read) reports the mode and what is possible right now. Call it first.

In worker mode the server uses the worker's direct operations, `audio.config.apply_direct`
and `audio.measure.start_direct`. The owner can switch those off in the root-owned tuning
policy `/etc/garage-audio/tuning/tuning.json`: `hardware_apply: false` or
`measurement: false` refuses them, and an unusable file blocks them. Without the file they
are allowed.

## Human approval

**Optional, off by default.** Everything in this section applies only with
`require_approval: true` in the configuration (or `GARAGE_OPS_MCP_REQUIRE_APPROVAL=true`).
Then `agent_ask` is refused too, because the on-platform agent applies changes directly.
The setting covers this server only: the Garage Audio MCP server and the dashboard still
apply directly. To stop direct changes everywhere, use the tuning policy above.

Approval is never a tool argument. It is a short-lived **record that a human writes as
root** on the audio host:

```
sudo scripts/approve-audio-change apply <64-hex proposal id>     # one apply of one proposal, default 10 min, max 15
sudo scripts/approve-audio-change measure [--minutes N] [--max-dbfs L]   # measurement runs, max 30 min
sudo scripts/approve-audio-change dsp [--minutes N]              # legacy websocket write session, max 30 min
sudo scripts/approve-audio-change list | revoke
```

* Run it from the **root-owned release copy** of the repository, not from a checkout an
  agent can edit. The command refuses to run otherwise.
* Records go to `/var/lib/garage-audio/approvals` (root-owned; `approvals_dir`). They
  are not secrets; the agent may read them. It cannot write them.
* **Why the agent cannot approve.** The ops server and the dashboard are both reachable
  by the agent, so neither can be the place where consent is checked. In worker mode the
  worker itself checks two root-owned inputs on every apply and every measurement, from
  its own read-only mounts: the tuning policy `/etc/garage-audio/tuning/tuning.json`
  (switches `hardware_apply` and `measurement`, `confirm_seconds`,
  `measurement_max_dbfs`, `protection`) and the approval records. The server account
  must therefore not be root, must not have passwordless sudo and must not be in the
  `docker` group; otherwise approval is not independent.
* **What the human compares.** `room_apply_correction` returns the worker proposal id,
  the diff and the exact command. The dashboard's **Tuning** panel shows the same id and
  diff, read from the worker. The human compares the id with the dashboard, not with
  what the agent says. There is no approve button anywhere in the web UI.
* An absent, `false` or unusable policy means disabled (`hardware_apply_disabled`,
  `measurement_disabled`, `tuning_policy_invalid`). Only the owner can change it.
  Check a policy file with `scripts/check-host-config --tuning <file>`; the example is
  `config/audio-tuning.example.json`.
* An `apply` record is used once. It is consumed just before the commit; if the commit
  is then cancelled (for example by a Stop), the human must approve again.
* A `measure` record carries a level cap and a bounded number of runs. The level is also
  capped by the policy's `measurement_max_dbfs`.

**Confirm is not an approval.** `room_confirm_correction` (and legacy
`dsp_confirm_change`) only stop the automatic revert of a change a human already
approved. The agent can call them, so the dead-man protects against a lost session or a
forgotten trial, not against an agent that keeps its own approved change. Ask the user
before confirming.

In legacy mode there is no worker, so the ops server checks the same records itself: a
`measure` record for audible measurement, and a `dsp` record for every CamillaDSP
configuration write, unmute and volume increase. Muting and volume decreases need no
record.

## Trial and automatic revert (dead-man)

Only with `require_approval`. By default a change stays until you undo it with
`room_revert_correction` (worker mode) or `dsp_restore_backup` (legacy mode).

With `require_approval`, every applied correction starts as a trial.

* **Worker mode.** `room_apply_correction` returns `trial_expires_in_seconds` (the
  policy's `confirm_seconds`, default 900). Unless `room_confirm_correction` arrives in
  time, the worker returns to the previous configuration by itself (worker reason
  `configuration_trial_expired`). The deadline is stored with the accepted state, so a
  worker restart does not extend it. `room_revert_correction` goes back at any time
  during the trial, and once after a confirm; it needs no approval. A reverted
  configuration cannot be brought back without a new approval.
* **Apply, revert and expiry all stop playback.** The new graph loads at the next Play.
  Tell the user to press Play again.
* While a trial is pending, another apply is refused with `trial_pending`.
* **Legacy mode.** Each websocket configuration write is a trial of
  `limits.confirm_seconds` (default 300, at most 3600). Without `dsp_confirm_change` the
  configuration from before the first unconfirmed write is restored. This only happens
  while a server process runs: by a timer, at the next write, or at the next server
  start.

## Limits on the worker path

The worker compiles the graph itself and accepts only what `audio_config` allows
([audio configuration](audio-configuration.md)):

* **Cut-only correction:** at most 6 Peaking filters per channel, gain −12 to 0 dB, Q 0.5
  to 10. **No boost on the worker path**; a proposal with a positive gain is refused
  before it reaches the worker, and `room_propose_peq` forces `max_boost_db` to 0.
* **Sub on output 5.** With the device policy's `outputs: [3, 4, 5]` the layout is
  `powered-sub-2.1`: optional `crossover` (default LR4 at 80 Hz), `sub_alignment`
  (`trim_db`, `delay_ms`, `invert`; all three keys). These keys are refused without a
  routed sub. `mains_alignment` sets `trim_db` and `delay_ms` per main, with or without one.
* **Protection** comes from the root policy (`protection.limiter_db`, `soft_clip`,
  `mains_highpass_hz`, `sub_highpass_hz`) and cannot be changed by a proposal.
  The limiter is the last stage on every routed output. **It is a clipper** (a hard or
  soft clamp at `limiter_db`, default −1 dBFS), not a look-ahead limiter: it bounds the
  digital peak, it does not make an overdriven signal sound clean and it does not
  protect a driver from sustained power.
* **The 4-hour play cap is unchanged.** Nothing in tuning extends or resets it.

The table under [Speaker-protection limits](#speaker-protection-limits) applies to the
legacy websocket path.

## Normal journey

1. **Setup (once):** copy the example config, create the token file (HTTP only) and
   validate it with `--check-config`. Set a switch to `false` if you do not want it.
2. **Connect:** the agent starts `python -m garage_audio.ops_mcp` over stdio, or
   connects to `http://127.0.0.1:<port>/mcp` with `Authorization: Bearer <token>`.
3. **Use:** `get_status` or `diagnose` first. Then use the other read tools, or the
   write tools the operator enabled.
4. **Result:** every tool returns structured JSON. Every write returns what changed
   and how to undo it: `room_revert_correction` in worker mode, a `backup_id` on the
   legacy DSP path.
5. **Exit and reconnect:** the server is stateless per request. Backups, measurements
   and proposals live in `state_dir` and survive restarts. Reconnect by initializing
   again.

## Running it

```
python -m garage_audio.ops_mcp [--transport stdio|http] [--config PATH] [--check-config]
```

* `stdio` is the default. stdout carries the protocol and all logging goes to stderr.
* `http` serves MCP Streamable HTTP (stateless, JSON responses) at `/mcp` only.
* `--check-config` validates the configuration and, with `--transport http`, the
  token. It then prints the effective non-secret configuration and exits.
  A configuration error exits with status 2 and a one-line reason.

The core (configuration, safety policy, tool handlers, clients, room-correction math)
is standard library only. Only `garage_audio/ops_mcp/transport.py` imports the pinned
MCP SDK (`mcp==1.30.0`, which also brings Starlette and uvicorn). If the SDK is missing,
startup fails with a clear "install the pinned requirements" message.

Example stdio client entry (paths are placeholders):

```json
{"command": "<venv>/bin/python",
 "args": ["-m", "garage_audio.ops_mcp", "--config", "/etc/garage-audio-ops-mcp/config.json"],
 "cwd": "<path to garage-audio checkout>"}
```

A systemd unit for the HTTP transport is provided as
`config/system/garage-audio-ops-mcp.service.example`. It is an **EXAMPLE** that no
script installs. Read its header before copying it.

## Configuration

Start from `config/ops-mcp.example.json`. Copy it to a private location such as
`/etc/garage-audio-ops-mcp/config.json`, edit the placeholders and pass `--config`
(or set `GARAGE_OPS_MCP_CONFIG`). Keys starting with `_comment` are ignored. Unknown
keys, wrong types and out-of-range values stop startup.

| Key | Default | Meaning |
|---|---|---|
| `allow_write` | `true` | Enables write tools (recovery, DSP changes, pause/stop, room apply) |
| `allow_playback` | `true` | Together with `allow_write`: start/resume playback, player volume/mute/grouping, DSP unmute |
| `allow_measure` | `true` | Together with `allow_write`: measurement signals (noise check, level-check tones, sweeps) ([measurement](ops-mcp-measurement.md)) |
| `require_approval` | `false` | `true`: DSP changes and audible measurements also need a [human approval record](#human-approval), and a DSP change is a trial |
| `worker.url` | `null` | Dashboard base URL. Setting it switches on **worker mode**. Must be `http://127.0.0.1:<port>` or `http://localhost:<port>` |
| `worker.token_file` | `null` | File with the dashboard automation token; owned by the server user, mode 0600 |
| `worker.timeout_seconds` | `20` | Timeout for one worker call |
| `approvals_dir` | `/var/lib/garage-audio/approvals` | Root-written approval records, used only with `require_approval`. Legacy mode: checked by this server. Worker mode: read only for display in `tuning_status`; the worker decides from its own mount |
| `state_dir` | `$XDG_STATE_HOME/garage-audio-ops-mcp` | Backups, measurements, proposals. Created with mode 0700 if missing. An existing directory must be owned by the server user with mode 0700; otherwise state writes are refused with `state_dir_unsafe` (it is not chmod-ed for you) |
| `server.host` / `server.port` | `127.0.0.1` / `8766` | HTTP bind address |
| `server.token_file` | none | HTTP bearer token file (preferred) |
| `server.allowed_hosts` | `[]` | Extra `host:port` values accepted in the `Host` header (for example behind a proxy) |
| `limits.*` | see below | Speaker-protection limits. Can only be tightened |
| `limits.confirm_seconds` | `300` | Legacy mode with `require_approval`: dead-man window for a DSP change (at most 3600). In worker mode the root policy's `confirm_seconds` applies instead |
| `supervisor.unit` | `garage-audio-network.service` | Owner unit managed by the service manager |
| `supervisor.status_root` | `/var/lib/garage-audio-network` | Recovery record read by `audio_recovery status` |
| `supervisor.systemctl` | `["systemctl"]` | argv prefix (no shell) |
| `supervisor.min_action_interval_seconds` | `120` | Minimum gap between recovery actions |
| `containers.docker` / `.label` / `.names` | `["docker"]` / `garage.audio.generation` / `[]` | Read-only container inspection |
| `logs.journalctl` / `.units` / `.containers` / `.max_lines` | `["journalctl"]` / owner unit / `[]` / `200` | Log sources an agent may read |
| `music_assistant.url` | `http://127.0.0.1:8095` | MA server base URL (no path or credentials) |
| `music_assistant.token_file` | none | MA long-lived token file |
| `music_assistant.players` | `[]` | If non-empty, only these player ids may be controlled |
| `camilladsp.host` / `.port` | `127.0.0.1` / `1234` | CamillaDSP websocket (legacy mode only; not used in worker mode) |
| `camilladsp.channels` | unset | 0-based pipeline output index for `left`, `right` and `sub`. The worker-compiled graph routes interface outputs 3/4/5, so the indexes are 2/3/4. An index that is not a destination of the live `route` mixer is refused (`channel_not_routed`) |
| `camilladsp.backup_retention` | `50` | Number of DSP backups kept (5 to 1000) |
| `room_correction.*` | see the [workflow](ops-mcp-room-correction.md) | Proposal bounds and smoothing |
| `measurement.*` | see [measurement](ops-mcp-measurement.md#configuration) | Player/recorder argv, channels, loopback, measurement limits (tighten-only), REW backend |

Environment overrides (applied after the file):

| Variable | Overrides |
|---|---|
| `GARAGE_OPS_MCP_CONFIG` | config path when `--config` is not given |
| `GARAGE_OPS_MCP_ALLOW_WRITE`, `GARAGE_OPS_MCP_ALLOW_PLAYBACK`, `GARAGE_OPS_MCP_ALLOW_MEASURE` | `allow_write`, `allow_playback`, `allow_measure` (`true`/`false`) |
| `GARAGE_OPS_MCP_REQUIRE_APPROVAL` | `require_approval` (`true`/`false`) |
| `GARAGE_OPS_MCP_STATE_DIR` | `state_dir` |
| `GARAGE_OPS_MCP_HOST`, `GARAGE_OPS_MCP_PORT` | `server.host`, `server.port` |
| `GARAGE_OPS_MCP_TOKEN_FILE` | `server.token_file` |
| `GARAGE_OPS_MCP_TOKEN` | the bearer token itself, used only when no token file is set |
| `GARAGE_OPS_MCP_MA_URL`, `GARAGE_OPS_MCP_MA_TOKEN_FILE` | Music Assistant URL and token file |
| `GARAGE_OPS_MCP_CAMILLA_HOST`, `GARAGE_OPS_MCP_CAMILLA_PORT` | CamillaDSP websocket address |
| `GARAGE_OPS_MCP_SUPERVISOR_UNIT`, `GARAGE_OPS_MCP_RECOVERY_ROOT` | `supervisor.unit`, `supervisor.status_root` |

## Security model

* **Direct by default, tightened by configuration.** All tools are always listed, so an
  agent can see what exists. Each description starts with `[read-only]`, `[local state only]`, `[WRITE]`,
  `[PLAYBACK]`, `[MEASURE]`, `[DELEGATE]` or `[STOP]`, and disabled tools say so. A disabled tool is
  **refused server-side** with `write_disabled` before its arguments are parsed or any
  client is touched. Hiding a tool is not the protection. The gate is.
* **Access levels.** `read` and `local` tools are always available (`local` writes
  only to `state_dir`). `write` needs `allow_write=true`. `playback` needs
  `allow_write=true` **and** `allow_playback=true`. `measure` (audible measurement
  signals) needs `allow_write=true` **and** `allow_measure=true`. `delegate` (`agent_ask`)
  needs all three and no `require_approval`. `stop` (`measure_abort`) is always available.
* **HTTP bearer token.**
  * HTTP refuses to start without a token.
  * Prefer `server.token_file`: a regular file (not a symlink), owned by the server
    user, mode 0600. A looser file is rejected.
  * The token must be 32 to 4096 printable ASCII characters with no whitespace.
  * Comparison is constant-time (`hmac.compare_digest`). A missing or wrong token
    gets `401` with `WWW-Authenticate: Bearer`, before routing, for every path.
  * The token is never logged, echoed or included in errors.
  * Generate one with `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`.
* **Loopback by default.** The server binds to `127.0.0.1` and uses the SDK's
  DNS-rebinding protection: only loopback `Host`/`Origin` values plus
  `server.allowed_hosts` are accepted. A non-loopback bind logs a warning. If you
  need remote access, put the server behind a private network or TLS proxy you
  control. It has no TLS of its own.
* **Credentials** for Music Assistant are read from a file with the same 0600 rule
  and are never returned. `get_ops_config` shows only whether a token is configured.
  Log lines returned to the agent are bounded and credential-redacted.
* **No shell, no sudo.** Every command is an argv list from the configuration. The
  server never runs `docker stop`, `kill` or `start`, never escalates privileges and
  never edits supervisor state.
* **Outbound internet: one tool only.** `measure_calibration_fetch` (write tier) downloads a
  mic calibration file. It talks only to each provider's host allowlist, over HTTPS, with
  manual redirects inside that allowlist, and it refuses any non-public address. Responses
  have a size cap and timeouts, and there are no retries. The generic URL provider is off
  unless the operator enables it with its own hosts. Details are in
  [measurement](ops-mcp-measurement.md#microphone-calibration).

### What a connected agent can do

With the default configuration the agent can start and stop media, change player volume (up
to `limits.ma_volume_max`), group players, change the DSP inside the limits, play measurement
signals and restart the owner unit, all without asking. That is an owner decision. For less:

* `allow_playback: false`: no unattended sound from music players;
* `allow_measure: false`: no measurement signals;
* `allow_write: false`: read-only;
* `require_approval: true`: a human record for each DSP change and measurement session;
* `music_assistant.players`: only these players can be controlled.

### Privileges the server account needs

Grant these deliberately. Without them the matching tools report "unavailable" and
everything else keeps working.

* **Recovery:** `systemctl start|restart --no-block <unit>` on the owner unit. For a
  dedicated unprivileged account, use a narrow polkit rule, for example
  `/etc/polkit-1/rules.d/50-garage-audio-ops-mcp.rules`:

  ```js
  polkit.addRule(function (action, subject) {
    if (action.id == "org.freedesktop.systemd1.manage-units" &&
        action.lookup("unit") == "garage-audio-network.service" &&
        (action.lookup("verb") == "start" || action.lookup("verb") == "restart") &&
        subject.user == "<ops-user>") {
      return polkit.Result.YES;
    }
  });
  ```

* **Container inspection:** `docker ps` and `docker inspect` need Docker socket access,
  which is **root-equivalent**. Grant it only if you accept that. Otherwise leave
  `get_containers` unavailable.
* **Logs:** membership of the `systemd-journal` group (or equivalent) for `journalctl -u`.

* **Worker mode:** network access to the dashboard on host loopback and read access to
  `worker.token_file`. Nothing else: no Docker socket is needed for tuning.
* **Microphone:** read access to the mic's ALSA capture node (usually the `audio`
  group). Do not change the ownership of the interface's playback or control nodes.
* **Never run it as root**, and give it no write access to `/etc/garage-audio/tuning`: that
  file is the owner's switch. If you use `require_approval`, the account must also have no
  passwordless sudo, no `docker` group and no write access to the approvals directory.
  Any of these lets the agent approve itself.

## Speaker-protection limits

These limits apply to the **legacy websocket path** and to proposals in general. On the
worker path the tighter [worker limits](#limits-on-the-worker-path) apply as well.

Hard caps are code constants (`garage_audio/ops_mcp/safety.py`, `HARD`). The
`limits` section may only tighten them. A value that would loosen a hard cap stops
startup instead of being clamped.

**Without `require_approval`, EQ and channel gain are cut-only**: `max_boost_db` and
`channel_gain_max_db` count as 0 dB whatever the file says. In every mode a write that would
remove or weaken an active limiter is refused, and measurement signals never exceed −12 dBFS.

**The 4-hour play cap is enforced by the device worker, not by this server.** It holds on the
Docker stack, for the music that the worker plays, and no tool can extend it. In legacy mode
there is no device worker, and this server does not enforce the cap itself: nothing here stops
the music after 4 hours. `system_capabilities` reports this under `play_cap`.

| Limit | Hard cap | Shipped default |
|---|---|---|
| `max_boost_db` (PEQ/shelf positive gain; only with `require_approval`) | +6 dB | 0 dB in the example file, +3 dB if the key is missing |
| `min_gain_db` (deepest cut) | −24 dB | −15 dB |
| `freq_min_hz` / `freq_max_hz` | 20 / 20000 Hz | 20 / 20000 Hz |
| `q_min` / `q_max` | 0.1 / 20 | 0.3 / 10 |
| `delay_max_ms` | 50 ms | 20 ms |
| `channel_gain_min_db` / `channel_gain_max_db` (above 0 only with `require_approval`) | −60 / +6 dB | −40 / 0 dB |
| `volume_ceiling_db` (CamillaDSP main volume) | 0 dB | −10 dB |
| `max_filters_per_channel` (room proposals) | 10 | 8 |
| `ma_volume_max` (Music Assistant 0–100) | 100 | 50 |

DSP changes are checked against these limits for the whole resulting configuration.
A change is rejected if it adds any violation, or if a filter it edits would still
be outside the limits. Violations that already exist in filters the change does not
touch are reported, not fixed. `dsp_get_config` lists them.

The server can only bound filters whose level effect it understands: `Gain` (dB or
linear), `Delay`, `Volume` on the Main fader, `Dither`, `Limiter`, Biquad
Peaking/shelf/pass/notch/bandpass/allpass, and Butterworth/Linkwitz-Riley
`BiquadCombo` crossovers. Any other filter (Biquad `Free` or `LinkwitzTransform`, `Conv`,
`DiffEq`, `Loudness`, `Volume` on an Aux fader, other `BiquadCombo` shapes, unknown
types) is reported as an "unbounded filter type" violation. Second-order shelves also
need `q` within the Q limits or `slope` within 1–12 dB/octave. Second-order high-pass and
low-pass filters need a `q` whose resonance stays within 6 dB (`q` up to about 1.9);
steeper crossovers belong in a `BiquadCombo`.

The same applies outside `filters`. Every entry in the `processors` section (for
example a `Compressor`, whose `makeup_gain` can add level), every `Processor` pipeline
step, any pipeline step other than `Filter` and `Mixer`, and any top-level section other
than `title`, `description`, `devices`, `filters`, `mixers`, `processors` and
`pipeline` is reported as unbounded. No write can introduce any of these.

## DSP backups and rollback

This section describes the **legacy websocket path**. In worker mode there are no
backups: the worker keeps the previous configuration and `room_revert_correction`
returns to it.

With `require_approval`, every configuration write, unmute and volume increase first needs a
valid `dsp` approval record (`approval_required` otherwise), and every configuration write
is a trial until `dsp_confirm_change` ([dead-man](#trial-and-automatic-revert-dead-man)).

In legacy mode every DSP write (`dsp_update_peq`, `dsp_set_channel_delay`, `dsp_set_channel_gain`,
`dsp_set_main_volume`, `dsp_set_mute`, `dsp_restore_backup`, `room_apply_correction`)
runs under one lock (in-process plus a `flock` in `state_dir`) and follows these steps:

1. Read the active config.
2. Build the change on a copy.
3. Check it against the limits, and that no limiter is lost.
4. Ask CamillaDSP to validate it (`ValidateConfigJson`). If unsupported, CamillaDSP
   validates on apply.
5. **Write a backup** of the previous config, volume and mute. The backup file is
   atomic, timestamped, mode 0600 in `state_dir/dsp-backups`.
6. Apply the change.
7. Read it back.

If applying fails, nothing changes and the backup id is reported. Retention keeps the
newest `camilladsp.backup_retention` backups and never prunes the one just written,
even if the clock stepped back.

`dsp_list_backups` shows them. `dsp_restore_backup` restores one:

* The restore is itself validated against the **current** limits and backed up first,
  so a restore can be undone.
* The restored config must be bounded as a whole. If it contains anything unbounded
  (filter, processor, pipeline step or section, as above), or any value is outside the
  hard caps, the restore is refused with `safety_limit` before anything is applied or
  backed up. This applies even if the same item is live now. Fix such configs through
  the reviewed configuration process.
* `restore_volume=true` also restores the volume. The volume is checked against the
  ceiling before anything is applied.
* It restores an unmuted state only when `allow_playback` is on.

## Recovery semantics

`recover_audio_stack` uses the supervisor's sanctioned path only:
`systemctl start|restart --no-block <supervisor.unit>`. The `action` argument
defaults to `auto`, which means restart if the unit is active, otherwise start.
`plan_recovery` is the dry run. Following [audio recovery](audio-recovery.md):

| Supervisor state | Behaviour |
|---|---|
| `ready` | allowed. The plan notes that a restart interrupts current playback |
| `starting`, or unit activating/deactivating/reloading | refused unless `force=true` |
| `backoff` | refused unless `force=true`. The supervisor is already retrying, and a restart resets its bounded retry accounting |
| `waiting_for_dhcp` | refused unless `force=true`. The supervisor has no DHCP lease (check the router/DHCP server) and retries by itself without a count limit; a restart leaves the DHCP-outage mode, so later lease failures fall back to the bounded retries |
| `waiting_for_device` | allowed. The audio interface is unplugged or off; the supervisor resumes by itself within 300 s once it is back, and a restart only makes that immediate |
| `terminal` / `exhausted` | refused unless `force=true`. The supervisor stopped retrying on purpose; the refusal includes the recorded explanation and guidance. Find and fix the cause first, then use `force=true` |
| unknown / unavailable | allowed. The service-manager state is the only evidence |

Separately, a recovery action within `supervisor.min_action_interval_seconds` of the
previous one is always refused. `force` does not bypass this. Each action is recorded
in `state_dir`.

## Tools

| Tool | Access | Purpose |
|---|---|---|
| `get_status` | read | Overall status: recovery state (`audio_recovery status`), unit, containers, MA and CamillaDSP reachability |
| `get_supervisor_state` | read | Owner recovery record plus service-manager unit state |
| `get_heartbeat` | read | Guard heartbeat age and tolerance (diagnostic only) |
| `get_containers` | read | Container states via `docker ps`/`inspect` for the configured label/names |
| `check_music_assistant` | read | Is the MA server reachable? |
| `get_recent_logs` | read | Bounded, redacted recent log lines from a configured unit or container |
| `diagnose` | read | Plain-words diagnosis and suggested next steps |
| `get_ops_config` | read | Effective configuration and limits (no credential values) |
| `plan_recovery` | read | Dry run of `recover_audio_stack` |
| `recover_audio_stack` | write | Start/restart the owner unit via the service manager |
| `ma_list_players` | read | Players with state, volume and current media |
| `ma_get_queue` | read | A player's queue |
| `ma_search` | read | Search the MA library and providers |
| `ma_play_media` | playback | Play a media URI on a player |
| `ma_player_command` | playback | Resume, next or previous |
| `ma_stop_playback` | write | Pause or stop a player (reduces output) |
| `ma_set_volume` | playback | Player volume 0–100, capped at `ma_volume_max` |
| `ma_set_mute` | playback | Mute or unmute a player |
| `ma_group_players` | playback | Group (sync) players to a target |
| `ma_ungroup_player` | playback | Remove a player from its group |
| `dsp_get_config` | read | Active CamillaDSP config and existing limit violations. Worker mode: the worker's accepted configuration (`private_by_design`) |
| `dsp_get_filters` | read | Filters, mixers and pipeline with the left/right/sub map. Worker mode: the accepted configuration |
| `dsp_get_levels` | read | Levels, peaks, clipped samples, load, volume and mute. Worker mode: the worker status |
| `dsp_set_main_volume` | write | Legacy only. Main volume in dB, never above the ceiling; an increase needs a `dsp` record |
| `dsp_set_mute` | write | Legacy only. Mute (unmute additionally needs `allow_playback` and a `dsp` record) |
| `dsp_confirm_change` | write | Legacy only. Keep the unconfirmed DSP change(s); without it they are restored after `limits.confirm_seconds` |
| `dsp_update_peq` | write | Change or create a filter on a channel. Worker mode: edits the correction EQ, cut-only. Legacy: a Peaking filter on a mapped channel |
| `dsp_set_channel_delay` | write | Per-channel delay. Legacy: via an `ops_<channel>_delay` filter |
| `dsp_set_channel_gain` | write | Per-channel trim. Worker mode: −24 to 0 dB. Legacy: via an `ops_<channel>_gain` filter |
| `dsp_list_backups` | read | Automatic DSP backups (legacy path) |
| `dsp_restore_backup` | write | Legacy only. Restore a backup (validated and backed up) |
| `room_import_measurement` | local | Import a REW text frequency-response export |
| `room_list_measurements` | read | Measurement history |
| `room_compare_to_target` | read | Deviation from a target curve, with the absolute target and measured curves for a plot |
| `room_propose_peq` | local | Cut-biased PEQ proposal. Worker mode: cut-only, at most 6 filters, −12 to 0 dB |
| `room_propose_alignment` | local | Mains and sub delay and level alignment |
| `room_preview_yaml` | read | CamillaDSP YAML fragment for a proposal |
| `room_apply_correction` | write | Apply a proposal. Worker mode: propose/validate/apply through the worker; it stays until reverted. Legacy: re-validated and backed up first. With `require_approval` it first returns `awaiting_human_approval` with the command, then starts a trial |
| `room_confirm_correction` | write | Worker mode with `require_approval`. Keep the configuration on trial (takes the worker's 64-hex proposal id). Not an approval |
| `room_revert_correction` | write | Worker mode. Return to the configuration before the last apply; needs no approval |
| `tuning_status` | read | Mode, policy switches, active protection, trial and time left, proposals awaiting approval with the exact command, valid grants, running measurement |
| `room_profile_get` | read | Room profile (dimensions, speakers, seats, notes) and missing fields |
| `room_profile_update` | local | Partial room-profile update in m/cm/ft/in |
| `room_modes` | read | Axial modes, seat coupling and placement advice |
| `measure_plan` | read | Mic positions around a seat with plain metric/imperial descriptions |
| `measure_status` | read | Measurement extra installed?, running measurement, confirmed levels, limits |
| `measure_list_devices` | read | Capture-device listings from configured read-only commands |
| `measure_mic_detect` | read | Find the measurement mic (read-only `/proc` + `/sys` + listing); candidate serial or ask the user |
| `measure_calibration_status` | read | Active mic calibration per orientation (0°/90°), session match, providers, manual steps |
| `measure_calibration_fetch` | write | Download the per-serial mic calibration (miniDSP UMIK-1/2; operator-enabled URL), validate, store, activate. The only tool that uses the internet |
| `measure_import_calibration` | local | Import a UMIK-style or generic calibration from pasted contents or the operator's `import_dir`, or re-activate a stored one |
| `measure_list_calibrations` | read | Stored mic calibrations with metadata and `active_for` |
| `measure_noise_check` | measure | Record background noise (plays nothing) |
| `measure_level_check` | measure | Stepwise level check with a short tone (audible) |
| `measure_sweep` | measure | Log-sweep measurement of one channel (audible). `bypass_correction` defaults to `true` (fitting); `false` verifies |
| `agent_ask` | delegate | Hand a request in plain words to the on-platform agent, through the dashboard (needs `worker.url`) |
| `measure_abort` | stop | Stop the running measurement (only this server's children) |
| `measure_get` | read | A stored measurement with decay times, distortion, plot metadata and files |
| `measure_average` | local | Power or vector average of stored measurements |
| `measure_session_start` | local | Start a guided measurement session (plan + state machine) |
| `measure_session_status` | read | Session progress and the exact next step |
| `measure_session_confirm_placement` | local | The person confirmed the mic is at the position |
| `measure_session_advance` | local | Next position, redo a channel/position, or skip |
| `measure_session_finish` | local | Average across positions and store the result |
| `measure_session_cancel` | local | Cancel a session (aborts its running measurement) |

The server has 197 tools, 136 of them read-only. The ones below came later, and a few more planners are only in the
MCP guide, which [lists every ops tool](guides/mcp.md#ops-tools) with its arguments and the
differences between the modes:

| Tools | Access | Purpose |
|---|---|---|
| `diagnostics_analyze`, `system_capabilities` | read | [Root cause of "no sound"](smart-diagnostics.md); every tool by domain, with what is enabled |
| `diagnostics_remediate` | write | Apply only the known-safe fixes |
| `dsp_snapshot_list`, `dsp_preset_list` | read | Worker mode only. Saved DSP snapshots; listening presets |
| `dsp_set_crossover`, `dsp_snapshot_save`, `dsp_snapshot_restore`, `dsp_snapshot_delete`, `dsp_preset_apply`, `dsp_ab_compare` | write | Worker mode only ([details](guides/mcp.md#dsp-tools-in-worker-mode)) |
| `dsp_identify_speaker` | measure | Worker mode only. **Audible**: three short tones on one speaker |
| `scene_list`, `scene_preview` | read | [Listening scenes](listening-scenes.md). Preview needs worker mode |
| `scene_save`, `scene_delete`, `scene_apply`, `scene_revert` | write | Change, apply and revert scenes. The last two need worker mode |
| `guided_tuning_status` | read | [Guided room tuning](guided-room-tuning.md), offline |
| `guided_tuning_start`, `guided_tuning_next`, `guided_tuning_ab`, `guided_tuning_commit`, `guided_tuning_rollback`, `guided_tuning_cancel` | write | Run a guided session. Does not change the live sound |
| `bundle_export`, `bundle_validate`, `bundle_diff` | read | [Profile bundles](profile-bundles.md) |
| `bundle_import`, `bundle_rollback` | write | Store the records of a bundle, or put the previous ones back |
| `routing_rules_list`, `routing_simulate` | read | [Source routing rules](source-routing.md) |
| `routing_rule_save`, `routing_rule_delete` | write | Change the stored rules |
| `fleet_targets_list`, `fleet_sync_plan` | read | [Fleet registry](fleet-profiles.md), and a dry-run plan for a bundle |
| `fleet_target_upsert` | write | Register or change a system |
| `audit_report_generate` | read | [Share-safe audit](audit-report.md) of this server's records |
| `target_curves_list`, `target_peq_synthesize` | read | [Target curves](target-curves.md), and a cut-only EQ plan |
| `target_curve_save`, `target_curve_delete` | write | Change the custom curves |
| `crossover_plan_generate`, `crossover_plan_audit` | read | [Crossover advisor](crossover-advisor.md) |
| `room_modes_analyze`, `room_sbir_analyze`, `room_response_classify` | read | [Room acoustics](room-acoustics.md) |
| `placement_evaluate`, `placement_optimize`, `placement_audit` | read | [Placement](placement-advisor.md) of two speakers and the seat |
| `limiter_design`, `limiter_simulate`, `limiter_audit` | read | [Limiter advisor](limiter-advisor.md): protection limiter and high-pass filters for a driver |
| `amp_match_evaluate`, `amp_match_cable_loss`, `amp_match_audit` | read | [Amplifier matching](amp-matching.md) and cable loss |
| `enclosure_design`, `enclosure_compare`, `enclosure_audit` | read | [Speaker enclosures](enclosure-advisor.md), port tuning and excursion |
| `treatment_porous`, `treatment_plan`, `treatment_audit` | read | [Treatment planner](treatment-planner.md): porous panels, bass traps and the RT60 before and after |
| `power_circuit_budget`, `ground_loop_diagnose`, `power_plan_audit` | read | [Power and grounding](power-grounding-advisor.md): the load on one mains circuit, the switching order, and safe cures for hum |
| `coverage_evaluate`, `coverage_map`, `coverage_plan_audit` | read | [Speaker coverage](coverage-advisor.md): where aimed speakers can be heard clearly ([arguments](guides/mcp.md#speaker-coverage-stereo-imaging-and-phase)) |
| `imaging_mirror_points`, `imaging_comb_filter`, `imaging_plan_audit` | read | [Stereo imaging](imaging-advisor.md): early reflections, and how alike both channels are at the seat |
| `phase_crossover_align`, `phase_group_delay`, `phase_plan_audit` | read | [Phase](phase-advisor.md): polarity and summation at a crossover, and group delay |
| `bom_check_compatibility`, `bom_budget_plan`, `bom_audit` | read | [Hardware list](bom-advisor.md): whether the parts fit together, and what they cost against a budget |
| `dsp_lint_check`, `dsp_lint_chain_response`, `dsp_lint_diff` | read | [DSP linter](dsp-linter.md): check, response and comparison of CamillaDSP configurations given as arguments, not of the active one |
| `abx_level_match` | read | [Listening tests](listening-test-advisor.md): the cuts that make configurations equally loud before a blind test |
| `maintenance_drift`, `maintenance_schedule`, `maintenance_audit` | read | [Maintenance](maintenance-advisor.md): how far a checkup drifted from the baseline, and which maintenance task is due ([arguments](guides/mcp.md#maintenance-cables-and-profile-comparison)) |
| `cabling_speaker_run`, `cabling_interconnect_run`, `cabling_audit` | read | [Cabling](cabling-advisor.md): gauge, loss and jacket of a speaker cable, and treble loss and hum risk of a signal cable |
| `profile_diff_compare`, `profile_diff_migration_plan`, `profile_diff_audit` | read | [Profile comparison](profile-diff-advisor.md): whether a new audio profile given as an argument protects the speakers less, and a safe order for the change |
| `rack_thermal_heat_load`, `rack_thermal_ventilation`, `rack_thermal_audit` | read | [Rack heat](rack-thermal-advisor.md): how much heat the devices of a rack give off, and whether vents, fans and filter get rid of it ([arguments](guides/mcp.md#rack-heat-passive-crossovers-and-diffusers)) |
| `passive_crossover_tweeter_cap`, `passive_crossover_network`, `passive_crossover_audit` | read | [Passive crossover](passive-crossover-advisor.md): the capacitor that protects a tweeter, and the parts of a passive two-way crossover |
| `diffuser_qrd_design`, `diffuser_skyline_design`, `diffuser_audit` | read | [Diffusers](diffuser-advisor.md): cut list, weight, band and mounting of a QRD or skyline panel |

The server also exposes seven read-only resources and four prompts:

* Resources: `garage-audio://status`, `garage-audio://dsp/config`, `garage-audio://tuning/status`,
  `garage-audio://measurements`, `garage-audio://room/profile`,
  `garage-audio://measure/plan` and `garage-audio://measure/session`.
* Prompts: diagnose a problem, a room-correction session, play something, and
  `guided-room-measurement`.

Errors are structured as `{"error": {"code", "message", "details"?}}`. Codes include:

* `write_disabled`, `playback_disabled`
* `recovery_refused`
* `safety_limit` (speaker-protection violation)
* `camilladsp_unreachable`, `ma_unreachable`
* `docker_unavailable`, `logs_unavailable`
* `invalid_argument`, `busy` (a measurement is running; carries `hint: "measure_abort"`)
* approval and tuning: `approval_required` (carries the exact command to show the human),
  `hardware_apply_disabled`, `measurement_disabled`, `trial_pending`, `no_trial_pending`,
  `trial_expired`, `verification_only_measurement` (the sweep was taken with the
  correction active, was imported, or predates a routing change; not a fitting basis on
  the worker path), `not_available_worker_mode`
* worker: `worker_not_configured`, `worker_credential_invalid`, `worker_unavailable`,
  `worker_rejected`, `config_invalid_for_worker`. An error caused by a worker refusal
  carries the worker's whitelisted `reason` code when there is one, for example
  `tuning_policy_invalid`, `playback_active`, `playback_paused`, `stale_proposal`,
  `not_validated`, `outputs_differ_from_policy`, `layout_differs_from_policy`, `measurement_interval`,
  `level_above_cap`. The worker's free text is never forwarded
* measurement: `measurement_extra_missing`, `measurement_unconfigured`, `calibration_required`,
  `stack_not_ready`, `stack_muted`, `stack_busy`, `sink_unavailable`, `measurement_aborted`,
  `measurement_failed`, `measurement_timeout`, `playback_failed`, `capture_failed`,
  `session_state`, `session_quality`

The worker also reports its own reason codes in the dashboard status, for example
`tuning_policy_invalid` (Play refused: the policy file is unusable),
`configuration_trial_expired` (the trial ended without a confirm and was reverted) and
`measurement_preempted_by_play` (a human pressed Play during a measurement; Play always
wins). See [troubleshooting](guides/troubleshooting.md#tuning-approval-trial-and-measurement-refusals).

Raw exception text is never returned.

## Known limits and open risks

* **Isolated CamillaDSP.** In the hardened deployment ([DAC isolation](dac-isolation.md)),
  CamillaDSP's raw websocket listens on `127.0.0.1:1234` **inside a private network
  namespace** that host applications cannot reach. **Do not proxy or publish the raw
  websocket.** That would undo the isolation. Use worker mode there: corrections and
  measurement go through the device worker and need no websocket. In worker mode
  `diagnose` reports `dsp_evidence: "private_by_design"` and no longer needs the
  websocket to report `healthy`. Without `worker.url` on such a host, the `dsp_*` tools
  and `room_apply_correction` report `camilladsp_unreachable` and measurement reports
  `stack_not_ready`.
* **Unverified against real hardware.** The tools are tested against fakes for the
  device worker, the dashboard HTTP path, CamillaDSP, Music Assistant, `systemctl`,
  `docker` and `journalctl`. No live deployment, audible result or amplifier behaviour
  is claimed by this document. In particular the dashboard login path of the worker
  client, a worker-run sweep on a real interface, and capture on the host while the
  container holds the playback device have not been run on hardware.
* **Measurement is verified only against a simulated room**
  ([measurement](ops-mcp-measurement.md#verification)).
* **`require_approval` depends on host hygiene.** If the server account can become root, the
  approval records prove nothing. Host and container clocks must agree: record expiry
  and the trial deadline use wall-clock time.
* **Limits protect against bad parameters, not every hazard.** Keep amplifier gain
  structure and hardware protection in place.
