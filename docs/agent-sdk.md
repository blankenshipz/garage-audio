# The on-platform agent

The dashboard has its own agent. It answers in the Chat page, runs every tool in
[agent tools](agent-tools.md) except `agent_ask`, and applies changes directly: no host
approval and no confirmation step. Each turn lists [what it changed](#what-a-turn-changed), and the last DSP
change can be undone. The speaker-safety limits stay (limiter, cut-only EQ,
-12 dBFS measurement ceiling, 4-hour play cap). The code uses only the Python standard
library (`garage_audio/agent_runtime.py`, `garage_audio/agent_harness.py`,
`garage_audio/agent_guard.py`).

It does not have the [planners](agents.md#planners) for crossovers, room decay, several subs, loudness, zone sync or gain
staging. Those are for an external agent or the `garage-audio` command.

Tested with scripted models and loopback servers only, not with a real model or real speakers
([tests](#tests)).

## Choose a provider

| Provider | Set | Default model |
| --- | --- | --- |
| `anthropic` (Messages API) | `ANTHROPIC_API_KEY` | `claude-opus-5-6` |
| `openai` (Chat Completions) | `OPENAI_API_KEY` | `gpt-4.1-mini` |
| `openai_compatible` (Ollama, vLLM, LM Studio) | `GARAGE_AGENT_BASE_URL` and `GARAGE_AGENT_MODEL` | none |

Set the variables in `.env`, or put the key alone in `agent-token` (mode 600, owned by the
dashboard user) in `GARAGE_DASHBOARD_AUTH_DIR`. `compose.dashboard.yaml` passes them all to the
container. Then recreate it. On the owner-managed stack the variables belong in the frozen
environment file that `audio-boot.json` names; a new hash there needs an owner restart.

- `GARAGE_AGENT_API_KEY` or `GARAGE_AGENT_TOKEN_FILE` holds a key for whichever provider is
  chosen, and wins over the two vendor variables.
- `GARAGE_AGENT_PROVIDER` overrides the detection. Without it a base URL selects
  `openai_compatible`, and vendor keys are then never sent to that server. Otherwise the
  provider that has a key is used; with both keys, the one saved in Setup, else Anthropic.
- `garage-audio doctor` checks these variables where it runs. It never reads a key file and does
  not contact the provider.
- A server on a private address works without a key. A public one needs a key and HTTPS.
- Setup can save provider, model, steps and wait time. The environment wins over it.
- The model must support tool calls. The prompt and tool list are long, so give a local model
  a context window of 32K tokens or more.

## What leaves the host

Without a provider, nothing. With one, every model request of a run goes to that provider only
(redirects are not followed), and it may bill you. A request holds:

- the system prompt, and the names, descriptions and argument schemas of the tools;
- the whole conversation so far: your messages, the replies, the tool calls with their arguments, and
  the reasoning blocks that an Anthropic model returned earlier;
- the tool results: system state, room names and notes, measurement data, track and player names, host
  log lines, ids and IP addresses. Known credential shapes are [removed first](#tool-results).

Room photos are never sent. To keep everything on your network, use a model server of your own.

## Limits of one run

| Limit | Value | Past it |
| --- | --- | --- |
| Model requests | 16; Setup can lower it | The last request allows no more tools, so the model must answer |
| Tool calls | 16 | The tool does not run (`tool_limit`), and the model must answer |
| Calls of one tool: `audio_volume_set`, `audio_mute_set`, `playback_next`, `playback_previous`, `playback_play`, `measurement_start` | 6 each, failed attempts included | The tool does not run (`tool_repeat_limit`); others still do |
| Duration | 10 minutes | The run fails with `agent_timeout` |
| Output of one reply (Anthropic and OpenAI) | 16,000 tokens | The reply is cut |
| One tool result | 24,000 characters | The result is cut, and the model is told |
| Runs at the same time | 4, one per conversation | The message is refused with `agent_busy` |

No lock is held while the provider or a tool works. Cancel stops a silent provider at once; a tool
that has started finishes first, and changes already made stay.

## Budget

| Limit | Default | Variable | Allowed values |
| --- | --- | --- | --- |
| Runs per hour | 30 | `GARAGE_AGENT_RUNS_PER_HOUR` | 1 to 600 |
| Runs per day | 200 | `GARAGE_AGENT_RUNS_PER_DAY` | 1 to 2,000 |
| Tokens per day | 2,000,000 | `GARAGE_AGENT_TOKENS_PER_DAY` | 1,000 to 100,000,000 |

- The windows roll: a run stops counting 60 minutes or 24 hours after it began. An invalid value
  gives the default; there is no "unlimited".
- With Docker, set the limits in `.env` and recreate the container; `compose.dashboard.yaml` passes them on.
- One user message is one run, from Chat or from `agent_ask`. It counts when it begins, so a run
  that fails before the provider answers counts too.
- Over a limit, `agent.run` answers `agent_budget_exhausted` with the limit and the time it resets,
  and does not save the message. `agent.status` shows `limit`, `remaining` and `resets_at` for each
  limit under `budget`; `resets_at` is null while runs are accepted.
- Tokens are input (cached input included) plus output, as the provider reports them, and are added
  when a run ends. A run that has begun is never stopped by this limit, so the total can end above
  it. Replies that were cut off, and servers that report no token counts, add nothing. Set a
  spending limit at the provider as well.
- A model server on a private address has no token limit, and its tokens are not counted.
- Usage is in `agent-config/usage.json` in the dashboard state directory. If that file is damaged,
  runs are refused for one hour and counting then starts again.

These limits bound inference and repetition only. They add no approval step, and tools that an MCP
client calls directly are not limited.

## Tool results

Every tool result passes two steps before it is saved in the conversation or sent to the provider.

- **Credentials** become `[redacted]`: provider keys (`sk-...`), `Bearer ...`, JSON web tokens, the
  password in a URL such as `http://user:password@host/`, and the values of keys whose name ends in
  token, secret, password, api_key or authorization. Ids, player ids and IP addresses stay, because the tools need them back. This matches known shapes only, so another
  kind of secret is not found, and ordinary text such as `Secret: Name` loses a word. Your own messages
  and results saved by an earlier version are not changed. A result that cannot be checked, for example
  because it is nested too deeply, is withheld and the model receives `service_unavailable`.
- **Outside text** (titles, player and room names, notes, imported data, log lines) loses control and
  invisible characters (also the joiners in some emoji and scripts), and the result carries a fixed `untrusted_text` note. The tools concerned are
  listed in `UNTRUSTED_TOOLS` in `garage_audio/agent_guard.py`.

The note and the prompt only inform the model. Text in a result cannot add a tool, change a bound or
raise a limit, because the code that decides those never reads results.

## Tests

| File in `tests/` | What it covers |
| --- | --- |
| `agent_guard.py` | Budgets, repeat limits, redaction and marking |
| `agent_scenarios.py` | Whole runs: play and skip, volume, no sound, EQ and revert, requests past a limit, cancel, a hostile track title, a used-up budget |
| `agent_runtime.py` | Provider selection, streaming and the tool loop |
| `agent_harness.py` | Private conversation storage |

```sh
python3 scripts/run-synthetic-tests agent_guard.py agent_scenarios.py agent_runtime.py agent_harness.py
```

In the scenarios a fixed list of replies stands in for the model. The tool loop, the conversations, the
control bridge and the worker's configuration store are the real code; the worker status and Music
Assistant are fakes. They show what the code allows whatever a model asks for, not how well a real
model answers.

## Operations

| Operation | Arguments | Result |
| --- | --- | --- |
| `agent.status` | | `state` (`ready`, `agent_not_configured`, ...), provider, model, what to do, `budget` |
| `agent.config.get` / `agent.config.set` | provider, model, credential_ref, max_turns (1-16), timeout_seconds (1-300) | saved choice, active choice, what the environment sets |
| `agent.session.create` | optional name, room_id | new conversation |
| `agent.session.list` | | conversations without their messages, last active first, with [counts](#managing-conversations) |
| `agent.session.get` | id | one conversation |
| `agent.session.rename` | id, expected_version, title | the conversation with its new title |
| `agent.session.clear` | id, expected_version | the same conversation without messages, tool calls and runs |
| `agent.session.export` | id | the transcript and the tool log as one [JSON document](#export) |
| `agent.session.delete` | id, expected_version | `{deleted: true, id}`; the conversation is gone for good |
| `agent.context` | | the fixed limits, quick actions, tool count and readiness; also without a provider ([fields](../API_CONTRACT.md#agent-context-and-tool-timeline)) |
| `agent.run` | id, expected_version, message, optional timeline | the conversation after the reply; waits for the whole run |
| `agent.cancel` | id, expected_version | stops the active run |
| `agent_ask` | message, optional session_id | `{session_id, state, reply, tool_calls}` |

The same module serves the `acoustic.*`, `fleet.*`, `routing.*`, `target.*`, `audit.*`, `crossover.*`,
`decay.*`, `schedule.*`, `sleep_timer.*` and `bundle.*` operations ([contract](../API_CONTRACT.md)). They
need no provider and are not tools of this agent: an MCP client calls them with `garage_operation`.

`agent.run` without a provider answers `agent_not_configured` and saves nothing. A run that fails
later keeps the message and the finished tool calls, and `last_error` says why.

`POST /api/chat/stream` takes the `agent.run` arguments from an operator session and answers with
server-sent events: `run_start`, `delta` (`text`), `tool_call` (`id`, `name`, `summary`),
`tool_result` (`id`, `name`, `ok`, `error`, `duration_ms`, `mutating`), then one `done` (`session`) or
`error` (`error`, `session`). Both last events also carry [`changes_made` and
`change_summary`](#what-a-turn-changed). A request refused before it starts gets the usual JSON envelope. Closing the page does
not stop the run.

Conversations are private files in `agent-sessions` in the dashboard state directory: 128
conversations, and a new message is refused once one is larger than 1 MiB or 384 items. At 128 a new
conversation is refused with `storage_limit` until you delete one with `agent.session.delete`, which
needs an operator session. It removes that one file and cannot be undone. It answers `agent_busy`
while a run is active in the conversation and `version_conflict` when `expected_version` is out of date.

`agent_ask` without a `session_id` starts a conversation. When the budget is used up it answers
`agent_budget_exhausted` before it creates one, and when the run is refused before the message is
saved, for example with `agent_busy`, it deletes the empty conversation again. It never deletes a
conversation whose `session_id` you gave.

### Managing conversations

Each `agent.session.list` entry has the fields of the conversation except `items` and `runs`, plus:

| Field | Meaning |
| --- | --- |
| `title` | The name a person gave, otherwise the first message, shortened. `name` is kept for older clients |
| `version` | Send it as `expected_version` with the next change |
| `created_at`, `updated_at` | Unix seconds. A rename changes `updated_at` |
| `last_activity` | Time of the last message or run, or of a clear. A rename does not count. The list is sorted by it |
| `message_count` | Your messages and the agent's replies that have text |
| `mutating_tool_call_count` | Tool calls that can change something, refused and failed ones included |
| `item_count` | All stored items, tool results included |

The counts are computed when the list is read, so conversations of older versions have them too.

- **Rename** takes a title of 1 to 120 characters. Control and invisible characters are removed.
- **Clear** removes the messages, tool calls and runs for good. The id, title, room and creation time stay.
- **Clear and delete** answer `agent_busy` while a run is active. They do not undo what the agent changed.
- **Rename, clear, delete and export** need an operator session; a view-only session gets HTTP 403. The
  first three answer `version_conflict` when `expected_version` is out of date.

### Export

`agent.session.export` changes nothing. The document has `format` (`garage-audio-agent-session`),
`format_version` (1), `exported_at` and:

- `session`: id, title, room, version, state, times and the counts above;
- `messages`: your messages and the replies, with `changes_made` and `change_summary`;
- `tool_calls`: the audit log, in order. Each has `sequence`, `id`, `run_id`, `tool`, `mutating`, `status`
  (`ok` or `error`), `error`, `duration_ms` (null when it was not recorded), `arguments` and `result`;
- `runs`: provider, model, usage, state, times and the ids of its tool calls.

Credentials that the [tool-result redaction](#tool-results) recognizes are replaced by `[redacted]`, in
messages, arguments and results. The private reasoning data of a provider is left out. If the document cannot be
checked, the answer is `export_unavailable` and nothing is exported. Redaction does not make the file
public: it still holds your messages and the names of your rooms and devices.

### What a turn changed

When a turn called at least one tool that can change something, its last assistant message has
`changes_made` and `change_summary`. They are saved with the conversation and never sent to the provider.
The `done` and `error` events have the same two fields, because a failed or cancelled run may have changed
something too. In an event the list is empty when there was no such call.

One `changes_made` entry per call:

| Field | Meaning |
| --- | --- |
| `tool` | Tool name |
| `label` | The action in plain English, for example `Applied EQ filters` |
| `target` | What it acted on, for example `Left and right`, or null |
| `status`, `error` | `ok` with null, or `error` with the message |
| `changed` | false when the call failed or the setting was already in place |
| `duration_ms` | How long the call took |
| `revert_available`, `revert_action` | true and `dsp_revert` when this DSP change can be undone. At most one entry per turn, because `dsp_revert` goes back one step |
| `dsp_revision` | The DSP revision after the change, or null |

`change_summary` has `mutating_calls`, `failed`, `dsp_changes`, `dsp_revert_available`, `revert_action` and
`dsp_revision` for the whole turn.

`dsp_revert` takes no arguments and undoes whatever DSP change came last, also one made by another client.
The saved flag describes the moment of the turn. **Before you offer an undo later, compare `dsp_revision`
with `revision` of `dsp_status`; if they differ, do not offer it.**

## Record storage

Legacy session/profile records now use anchored no-follow private directories/files,
unique exclusive temp files, file+directory fsync and hard-link rejection. Detailed
records are authoritative; exact record inode/mtime/size identity regenerates manifests
after an interrupted record/manifest pair write, regardless of manifest mtime. Normal
lists remain lightweight and never parse original REW point data.
Focused persistence tests prove local behavior only, not deployed restart acceptance.

## Docker public audio boundary

The default `GARAGE_DEPLOYMENT_MODE=docker` uses only the worker's public Unix IPC.
`audio.status {}`, `audio.stop {}` and `audio.pause {}` are shared strict typed
operations; no caller socket/path, grant, Play, Resume, Seek or volume parameter.
The fixed default is `/run/garage-audio/public/control.sock`, optionally configured
server-side with the existing `GARAGE_AUDIO_CONTROL_SOCKET` environment variable.
Linux verifies worker UID1002 with SO_PEERCRED; the worker admits dashboard UID1000.
Dashboard requires supplementary GID1003 and only the public-directory mount:
`audio-public:/run/garage-audio/public:ro`. Never mount the full runtime, event socket,
PipeWire runtime, device nodes, raw DSP, privileged socket or Docker socket into the app.
No MA/backend credential is necessary to invoke these silence-only operations.

Requests are exact newline-delimited `{operation}` objects. Replies are single bounded
16KiB frames, validated and projected to non-secret status fields under a total2s
deadline. Unavailable/invalid replies fail with `audio_unavailable`; rejected worker
identity/operations have structured errors. Raw worker exception text is not returned.
Silence readback does not imply DAC sound verification or exclusive host ownership.

Authenticated+CSRF `/api/speakers/stop` and authenticated `/api/speakers/status` route
through the same shared boundary in Docker mode, independent of the agent/model.
Validated silence-only IPC bypasses the application's persistence/busy lock because
it writes no app state; the real Linux HTTP fixture checks Stop while that lock is held.
Legacy speaker session/setup/action/enable are explicitly unavailable there, never
forwarded to native services. The old broker/controller is selected only by explicit
`GARAGE_DEPLOYMENT_MODE=legacy-native`, not by socket failure. Docker DSP mute maps to
Stop; native DSP apply/volume/sub-trim cannot fall back. `status.audio` reports actual
worker availability; raw DSP remains worker-private/unavailable to the app.

`setup.status.audio` is `{available,readback,error}`. A reachable FILE worker remains
`device.available:false`, `verified:false`, `code:physical_device_unavailable`;
it is software readiness, not hardware qualification. MA credential metadata still
describes optional app-side MA readback setup, not public audio Stop authority.
Candidate deployment, matching UI rerender and real SSH MCP remain separate gates.

## App-owned official Spotify Connect setup

These operations use pinned `music-assistant-client==1.6.0` public config methods
and fixed public flow routes supported by MA2.10.5. They are not a generic MA API.
All return the shared `{ok,result,error}` envelope; all arguments are strict objects.

| Operation | Arguments | Result |
|---|---|---|
| `setup.spotify.status` | `{}` | provider/configured/player_id/player_bound/enabled/runtime_verified:false/official_setup_completed/active_flow |
| `setup.spotify.begin` | `{}` | start new official provider flow; refuses an existing garage provider |
| `setup.spotify.reconfigure` | `{}` | reconfigure the server-bound garage provider without deleting accounts or keys |
| `setup.spotify.flow.get` | `{id}` | current app-owned flow projection; terminal readback retained |
| `setup.spotify.flow.abort` | `{id}` | abort pending owned flow; retain originals and existing provider credentials |
| `setup.spotify.flow.submit` | `{id,step:"backend"}` | selects only `soloist`, not community fallback |
| same | `{id,step:"soloist_terms",accept_terms:boolean}` | explicit download/refresh terms response; never sound approval |
| same | `{id,step:"soloist_api_key",credential_ref:"spotify-soloist"}` | resolve fixed private server key reference, never echo or persist its value |
| same | `{id,step:"soloist_api_key",keep_stored_key:true}` | preserve an existing MA key only when the current public form confirms one exists |
| `setup.spotify.configure` | `{advertised_name}` | after reviewed Soloist setup, bind the fixed player/name and server-required `volume_mode=spotify_authoritative`; no caller-selectable mode |

Flow projection: `{id,type,step,expires_at,fields,requires_human_action,human_handoff,
sound_authority:false,secure_values_returned:false,validation_failed}`. `id` is an
app-generated32-hex ID, not MA's raw flow ID. Reviewed form steps are `backend`,
`soloist_terms`, `soloist_api_key`; progress/finish/abort are status-only. The terms
and key steps also return static reviewed `notice` and fixed official Spotify
documentation/policy/key-page `links`; never MA-supplied URLs, images or secure values.
The terms notice preserves upstream's Premium requirement and warning that using
Soloist through MA may violate Spotify terms. Consent is user-owned and permits
download/run/retain/automatic refresh only; no human sound authority is asserted.
Do not fabricate consent from agent text. Own-agent tools exclude all setup mutations.

Form fields are typed app names, not raw provider entries. Backend offers only
`soloist`; terms checkbox defaults false; key form offers the fixed server reference
and `keep_stored_key.available`. No API key, password, arbitrary URL/path, provider,
player, command, enabled flag, playback, seek, volume, DSP or account-deletion input.
`advertised_name` is1–60 literal ASCII letters/digits/spaces/dot/underscore/hyphen,
starts alphanumeric and cannot contain template braces. Configure sends only public
`connected_players:[fixed_player]` and `publish_name_template:advertised_name`; existing
secure setup data, volume policy, queue, and unrelated providers remain untouched.

Server references: existing `MA_TOKEN_FILE` (provider config read/write + player read scopes),
optional `GARAGE_SOLOIST_API_KEY_FILE` for separately human-owned personal-key handoff.
Neither value/path is returned. Exact fixed player comes from server `GARAGE_AUDIO_PLAYER`
(default `02:00:00:00:21:01`); optional existing provider selection is server
`GARAGE_CONNECT_PROVIDER` or a private app binding. Otherwise only a unique provider
already bound exclusively to that fixed player can be selected. Other-player or
ambiguous bindings fail without mutation. Unreviewed external/secure forms fail closed.

All remote work has a15s deadline; retained owned flows have at most30min interactive
lifetime and32-record bound. Expiry/abort do not revoke daily Spotify credentials or
disable ordinary playback. Reload uses `status.active_flow` then `flow.get`; stale
step submission requests readback instead of blindly advancing. Non-secret attempted
step metadata is journaled before submit so a lost finish response can be reconciled.
Legacy/unproven provider backend requires explicit reviewed reconfigure before the
app changes its binding/name; configured state never proves runtime login or audio.

### Required volume policy and restart response contract

Before configure writes, the exact pinned SDK1.6.0 helper
`ma.config.get_provider_config_entries("spotify_connect", instance_id=server_bound_id)`
must advertise one visible string `volume_mode` entry with an enabled enum option
`spotify_authoritative`, and the stored selected backend must be `soloist`.
The partial save includes only connected_players, publish_name_template and that fixed
volume_mode; independent public get_provider_config readback verifies backend, policy,
player and name. Unsupported/hidden/disabled enums or a non-Soloist backend yield
`required_volume_policy_unavailable` before save; wrong persisted mode/backend yields
`required_volume_policy_mismatch`. There is no silent player_only fallback or new mode,
backend, URL, target or generic config argument. Old MA status/Stop/quiet setup remains
usable; required policy availability is not a requirement to view or cancel setup.

Status adds `backend` (reviewed enum or null), `required_volume_mode`,
`configured_volume_mode` (reviewed enum or null), `volume_policy_available`,
`volume_policy_error` (null or redacted code/message), `volume_policy_configured`,
and `runtime_qualified:false`; existing `runtime_verified:false` and sound_authority:false
remain. A saved policy is not receiver/headroom/phone/device qualification.
`setup.status.spotify_readiness` is `{provider_configured, volume_policy_configured,
runtime_qualified:false, ready:false, code}`. The code distinguishes credential/offline
failure, setup_restart_required, ma_provider_setup_required,
required_volume_policy_unavailable/mismatch, or runtime_qualification_required.

Pinned MA2.10.5 reports a missing owned flow with a specific public code0 error and
exact Unknown-(or-finished)-flow message. Only that verified response terminalizes the
retained local record; offline, timeout, authentication/scope and unrelated code0 errors
do not. No raw upstream ID/error is forwarded. Terminal projection is:
`{id, type:"interrupted", step:"interrupted", expires_at, fields:[],
requires_human_action:false, sound_authority:false, secure_values_returned:false,
restart_required:true, code:"setup_restart_required", reason:"ma_flow_missing", notice}`.
`flow.get` succeeds with this readback; submit/abort of an already interrupted record
returns setup_restart_required. Abort that first discovers missing upstream ownership
returns interrupted, not a fabricated successful MA cancellation.

Status/reload reconciles a cached active step against the public get route. It returns
`active_flow:null`, `last_flow:<interrupted projection>`, `setup_restart_required:true`.
UI should display that retained interrupted notice and offer Start official setup (or
Review existing setup if a provider exists), not terms/key continuation. New begin or
reconfigure reconciles before checking active ownership and creates a new app ID with
fresh reviewed steps; previous consent/key flags are not copied. Once a new flow exists,
setup_restart_required becomes false; its later abort is last_flow:type abort. Stored
enrolled receiver credentials remain untouched; this recovery never completes setup,
grants sound, initiates authentication or disables ordinary playback.

Real isolated stockMA restart→interrupted readback→new Soloist choice→unchecked terms→abort
passed, including offline cached-step preservation and independent FILE Stop. The new
policy enum/configure integration has strict unit/readback and actual SDK/model proof;
live patched-provider qualification awaits the existing upstream/audio-owner candidate,
not a copied upstream patch or a production provider mutation.

Begin/reconfigure/submit/configure require actual public-worker OFF/device-closed/no
owned children and fixed MA source idle; configure also requires that player available.
Stop remains independent of setup's app lock; no sound is initiated.
Public MA wire logging is code-disabled before authentication/secure forms even if
ambient logging is DEBUG. Errors are redacted structured codes: `ma_credential_required`,
`credential_invalid`, `soloist_credential_required`, `ma_authentication_required`,
`ma_scope_required`, `ma_setup_timeout`, target/flow prerequisites and generic
`ma_setup_unavailable`, never raw provider errors or values.

`setup.status.spotify_setup` contains this status envelope alongside existing device
readiness. Missing app MA credential remains a prerequisite, not an invitation to a
new dashboard token ceremony. Unit tests mock MA/socket boundaries explicitly and
prove strict schemas/redaction/no-sound mapping only. Authenticated live provider
setup, UI forms and affected candidate M3 acceptance remain separate unfinished gates.

## Dependency compatibility

The full lock installs and passes `pip check` on Python3.13 (existing
`music-assistant-client==1.6.0` requires Python≥3.13). MCP remains `1.30.0`, not
silently upgraded. The on-platform agent needs no provider SDK: `openai-agents`, `openai` and
the packages only they needed are no longer in `requirements.txt` or `requirements.lock`.
Pillow12.3.0 is installed for local safe photo parsing, not provider vision.
