# Home Assistant, REST and MQTT

Show the state of Garage Audio in Home Assistant, and let Home Assistant change the listening scene or stop the sound.

> **Status:** written from the server code. The login script, the `curl` commands and the bridge were run against the dashboard server
> code on loopback with synthetic data. **The Home Assistant package was not loaded in a real Home Assistant, nothing was sent to a real MQTT
> broker, and no DAC was involved.** This guide is not yet listed in [docs/README.md](../README.md).

| What | Exists? |
|---|---|
| HTTP API of the dashboard, port 8098 | Yes. Home Assistant can poll it and send it operations |
| Home Assistant integration (custom component, add-on) | No. There is an [example package](../../examples/home-assistant/garage_audio_packages.yaml) to adapt |
| Webhook receiver, or outgoing webhooks | No. "Webhook" here means that Home Assistant sends an ordinary HTTP request |
| MQTT in Garage Audio | No. A [small script](../../examples/home-assistant/status_to_mqtt_payload.py) makes MQTT payloads, and `mosquitto_pub` sends them |
| API key or bearer token in a header | No. There is a login, a session cookie and a CSRF token |
| Starting music from Home Assistant | Not part of this guide, [on purpose](#what-home-assistant-may-do) |

Choose one way for the sensors: [the package](#install-the-package) polls the dashboard from Home Assistant, and
[the MQTT bridge](#the-mqtt-bridge) runs on another machine and needs a broker. Commands always need the package.

Placeholders: `garage-audio.example.local:8098` is the name and port of your dashboard, `192.0.2.10` the LAN address of the audio host,
`<mqtt-host>` your broker. Replace them everywhere.

## Network and security

- **Never put the dashboard on the internet.** No router port forward, no Tailscale Funnel, no public tunnel or proxy.
- **LAN HTTP is not encrypted.** The token, the cookie and the CSRF token can be read by others on that network. Use a LAN you trust, or a
  tailnet, where Tailscale encrypts the traffic between devices.
- **The address must be accepted.** `GARAGE_APP_AUTHORITIES` on the audio host lists the exact `host:port` values. The URL that Home
  Assistant uses must be one of them, with the same spelling, in lower case. Everything else gets `403 host_rejected`. The list holds the
  addresses of the *dashboard*, not the address of Home Assistant.
- **A name in that list is not enough.** Home Assistant must also be able to resolve it. In a container, `.local` names often fail; then use
  the LAN address.
- **Loopback is another machine.** The dashboard publishes port 8098 on loopback and on `GARAGE_LAN_IP`. From a Home Assistant container,
  `127.0.0.1` is that container, not the audio host.
- **The dashboard token is powerful.** A session opened with it can change sound settings and, with Music Assistant connected, start
  playback. On the Home Assistant host, everybody who can read its configuration or its backups has it.

For the addresses, Tailscale and HTTPS see [Tailscale, hostnames and HTTPS](../dashboard.md#tailscale-hostnames-and-https) and
[remote access](deployment-and-operations.md#remote-access-over-tailscale).

## Sessions, cookie, CSRF and Origin

| | View-only session | Operator session |
|---|---|---|
| How it starts | `GET /api/session` on the trusted LAN address | `POST /api/login` with `{"token": "..."}` |
| Token needed | No | Yes |
| Works at | Only the one address in `GARAGE_TRUSTED_LAN_AUTHORITY`. Never with a name or a Tailscale address | Every accepted address |
| `role` | `viewer` | `automation` |
| `GET /api/status` | Yes | Yes |
| `audio.stop`, `audio.pause` | Yes | Yes |
| `scene_list`, `scene_apply`, `scene_revert` | No: `403 operator_session_required` | Yes |

Both answer with an HttpOnly cookie, `garage_session`, and with the CSRF token in `result.csrf`. After that:

- **A GET** needs the cookie.
- **A POST** needs `Cookie`, `Content-Type: application/json`, `X-CSRF-Token`, and an `Origin` that is exactly `http://` plus the `Host` of
  the request. Browsers send `Origin` by themselves; Home Assistant and `curl` do not. Login needs `Origin` and `Content-Type` too.
- **A session lasts one hour from its start.** Use does not extend it, and a restart of the dashboard ends it. After that the answer is
  `401 authentication_required`.
- **An operation that is refused still gives HTTP 200.** Look at `ok` in the reply: `{"ok": false, "result": null, "error": {"code": ...}}`.
- **Do not log in for every request.** At most 128 sessions exist, and wrong tokens are [slowed down](../dashboard.md#login-throttling-and-session-limits).
- **Do not log out from a script.** Logging out of an operator session cancels waiting measurement jobs. Let the session expire.

### Try it with curl

The health check needs no session. It says only that the web server answers, nothing about audio:

```sh
curl -fsS http://garage-audio.example.local:8098/healthz
```

Log in and read the status. The token comes from a private file, so it is not in the shell history or the process list:

```sh
BASE=http://garage-audio.example.local:8098
TOKEN_FILE=$HOME/garage-audio-token   # mode 600; holds the dashboard token
umask 077
JAR=$(mktemp)
CSRF=$(python3 -c 'import json, sys; print(json.dumps({"token": open(sys.argv[1]).read().strip()}))' "$TOKEN_FILE" |
  curl -fsS -c "$JAR" -H "Origin: $BASE" -H 'Content-Type: application/json' --data-binary @- "$BASE/api/login" |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["result"]["csrf"])')
curl -fsS -b "$JAR" "$BASE/api/status"
```

In the same shell, list the scenes. This is a POST although it only reads:

```sh
curl -fsS -b "$JAR" -H "Origin: $BASE" -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  --data '{"operation": "scene_list", "args": {}}' "$BASE/api/operations"
rm -f "$JAR"
```

### What the status contains

`GET /api/status` answers `{"ok": true, "result": {...}, "error": null}`. Useful for Home Assistant:

| Key in `result` | Meaning |
|---|---|
| `version`, `deployment_mode` | The release, and `docker` or `legacy-native` |
| `audio` | `{available, readback, error}` in Docker mode; `null` in native mode. `readback` is null when the audio worker does not answer |
| `audio.readback.state` | `off`, `paused`, `playing` or `measuring` |
| `audio.readback.readiness` | What the worker waits for, such as `waiting_for_play`, `playing` or `receiver_unavailable` |
| `audio.readback.device_open` | Whether the worker holds the DAC open |
| `audio.readback.deadline_remaining` | Seconds until the worker stops the music by itself, 4 hours after it started. 0 when nothing plays |

**The active scene is not in the status.** It comes from `scene_list`, in `result.active`, or null when no scene is active.

## What Home Assistant may do

| Operation | `args` | Effect |
|---|---|---|
| `scene_list` | `{}` | Reads the scenes and the active one |
| `scene_apply` | `{"id": "late_night"}` | Replaces the correction EQ, sets the subwoofer trim, lowers a volume above the ceiling of the scene |
| `scene_revert` | `{}` | Goes back one scene. Later changes of the sound settings are undone too, and the volume is not raised again |
| `audio.stop`, `audio.pause` | `{}` | Silence. Docker mode only. The audio worker treats both alike: the sound ends and the DAC is closed |

**A scene that changes the sound settings stops the music.** It is heard at the next Play. No scene starts playback or raises the volume.
[Listening scenes](../listening-scenes.md) has the details.

**Keep starting sound out of Home Assistant.** The operations `playback.play` and `dsp.unmute` are locked on the server: they answer
`attended_authority_required`. That lock does not cover everything. With Music Assistant connected, an operator session can start playback
with the separate operation `playback_play` ([what an agent can do](../../SECURITY.md#what-an-agent-can-do)). The package does not use it, and you should
not add it: an automation does not know whether somebody has an ear at the speaker or a hand on the amplifier. Let a person press Play.

## Install the package

You need Home Assistant with access to its configuration directory, `/config` below. Home Assistant can reload YAML settings without a
restart, but it cannot log in to Garage Audio by itself. `rest_command` can send the login, but the cookie from the reply would then have to
go through templates or entity states, where history and traces can record it. So a small script logs in and writes the two secrets.

1. **Load packages.** In `/config/configuration.yaml`:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

2. **Copy the package.** Put [`garage_audio_packages.yaml`](../../examples/home-assistant/garage_audio_packages.yaml) in
   `/config/packages/garage_audio/`. Replace the address (also in `Origin`), the door sensor and the open-door scene.

3. **Store the dashboard token** in `/config/packages/garage_audio/dashboard-token`, mode 600. It is in `dashboard-token` in the
   [auth directory of the dashboard](../dashboard.md#token-login). It is used only by the script below, never in a header.

4. **Save the login script** as `/config/packages/garage_audio/login.py`:

   ```python
   """Log in to Garage Audio and write the session for Home Assistant. Prints no secret."""
   from http.cookies import SimpleCookie
   import json, os, pathlib, sys, urllib.request

   base, folder = sys.argv[1], pathlib.Path(__file__).resolve().parent
   token = (folder / 'dashboard-token').read_text().strip()
   request = urllib.request.Request(base + '/api/login', json.dumps({'token': token}).encode(),
                                    {'Content-Type': 'application/json', 'Origin': base})
   try:
       with urllib.request.urlopen(request, timeout=10) as reply:
           csrf = json.load(reply)['result']['csrf']
           session = SimpleCookie(reply.headers['Set-Cookie'])['garage_session'].value
   except (OSError, ValueError, KeyError, TypeError) as error:
       sys.exit(f'Garage Audio login failed: {error}')
   new = folder / 'secrets.yaml.new'
   new.unlink(missing_ok=True)
   with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
       file.write(f'garage_audio_session_cookie: {json.dumps("garage_session=" + session)}\n'
                  f'garage_audio_csrf_token: {json.dumps(csrf)}\n')
   new.replace(folder / 'secrets.yaml')
   ```

   **It overwrites `secrets.yaml` in this folder only.** Home Assistant looks for a secret next to the YAML file first and then in the folders
   above, so your main `/config/secrets.yaml` stays as it is. Keep nothing else in this folder's `secrets.yaml`.

5. **Run it once** where Home Assistant runs, before you load the package. Without the two secrets, the configuration is not valid:

   ```sh
   python3 /config/packages/garage_audio/login.py http://garage-audio.example.local:8098
   ```

6. **Refresh the session.** Save this as `/config/packages/garage_audio/garage_audio_session.yaml`. It logs in every 20 minutes, so one
   failed attempt does no harm, and it reloads the two integrations that use the secrets:

   ```yaml
   shell_command:
     garage_audio_login: python3 /config/packages/garage_audio/login.py http://garage-audio.example.local:8098

   automation:
     - id: garage_audio_session_refresh
       alias: Garage Audio - refresh the session
       mode: single
       triggers:
         - trigger: homeassistant
           event: start
         - trigger: time_pattern
           minutes: "/20"
       actions:
         - action: shell_command.garage_audio_login
           response_variable: login
         - condition: template
           value_template: "{{ login.returncode == 0 }}"
         - action: rest_command.reload
         - action: rest.reload
   ```

7. **Check and restart.** Use *Developer tools*, *YAML*, *Check configuration*, then restart Home Assistant. `sensor.garage_audio_status` must
   say `ok`. Then set `input_datetime.garage_audio_quiet_start`.

If the sensor says something else, it is the error code of the dashboard:

| You see | Meaning |
|---|---|
| `authentication_required` | The session has ended, or the secrets are old. Run the login script by hand and read its message |
| `host_rejected` | The address is not in `GARAGE_APP_AUTHORITIES` |
| `origin_rejected` | `Origin` is not `http://` plus the same address and port |
| `csrf_rejected` (commands) | The CSRF token belongs to another session. Run the script and reload again |
| `operator_session_required` (scenes) | The cookie is from a view-only session |
| `login_throttled` (script: `HTTP Error 429`) | Too many wrong tokens. Correct the token file, then wait |

**Without a token on Home Assistant?** A view-only session is enough for the sensor and for stop and pause, not for scenes. It needs the
[trusted LAN address](../dashboard.md#view-only-and-operator-sessions). For sensors only, the MQTT bridge below does exactly that.

## Automations

### The garage door opens

The first automation of the package applies a scene ten seconds after the door sensor changes to open.

**There is no built-in open-door scene.** Save your own, with less bass and a volume ceiling, because bass is what neighbors hear. With an
agent, or as `args` of the `scene_save` operation:

```json
{"id": "open_door_driveway", "name": "Open door", "sub_trim_db": -6, "max_volume_pct": 35,
 "filters": {"mains": [], "sub": [{"type": "Lowshelf", "freq": 60, "q": 0.7, "gain": -4}]}}
```

These numbers are an example, not a recommendation for your driveway. The [open door advisor](../open-door-advisor.md) calculates what arrives there.

- `scene_apply` replaces a measured room correction as well. `scene_revert` brings it back.
- **The music stops if the scene changes the sound settings**, and starts again only when somebody presses Play. Somebody who drives in
  will notice. If you do not want that, leave the automation out and lower the volume by hand.
- There is no automation for the closing door. It would stop the music a second time. `rest_command.garage_audio_scene_revert` is there if you
  want it. It goes back exactly one scene, and only once.

### Quiet hours

The second automation applies `late_night` at the time in `input_datetime.garage_audio_quiet_start`. That is the built-in quiet scene: less
bass, and a volume ceiling of 40 %. There is no scene called "quiet hours"; save a custom one, for example `quiet_hours`, if `late_night` does not fit.

- **The ceiling works once.** It lowers a higher volume at that moment and needs Music Assistant. Somebody can turn it up again a minute later.
- **Nothing is undone in the morning.**
- For silence instead, call `rest_command.garage_audio_stop`. It does not lock anything: somebody can press Play again.
- Garage Audio also stores [quiet-hours rules](../playback-schedules.md), which can hold a ceiling over a whole window. They too act only when
  something calls `schedule_evaluate` regularly. Use one of the two, not both.

Both automations show a notification when the server does not confirm the scene. A confirmed scene is a software reply, not proof of what can
be heard outside.

## The MQTT bridge

[`status_to_mqtt_payload.py`](../../examples/home-assistant/status_to_mqtt_payload.py) reads the status as JSON and prints JSON. It needs only
Python and opens no network connection. `--discovery` prints the messages with which Home Assistant creates the entities, and `--state` prints
the values. The entities are read-only: the bridge accepts no commands over MQTT.

### Try it offline

From the root of the repository. The input is made up:

```sh
python3 examples/home-assistant/status_to_mqtt_payload.py --state <<'JSON'
{"ok": true, "error": null, "result": {"version": "0.0.0", "deployment_mode": "docker",
 "audio": {"available": true, "error": null, "readback": {"state": "playing", "readiness": "playing",
  "reason": "fresh_trusted_receiver_delta", "device_open": true, "standby": false, "deadline_remaining": 13325.4}}}}
JSON
```

The result is one line:

```json
{"ok": true, "error": null, "version": "0.0.0", "deployment_mode": "docker", "audio_available": true, "ready": true, "readiness": "playing", "audio_state": "playing", "reason": "fresh_trusted_receiver_delta", "device_open": true, "play_cap_remaining_seconds": 13325, "redacted": []}
```

The discovery messages, here with an empty status and another id:

```sh
echo '{}' | python3 examples/home-assistant/status_to_mqtt_payload.py --discovery --node-id shed | python3 -m json.tool
```

The options, and the tests of the bridge, the package and this page:

```sh
python3 examples/home-assistant/status_to_mqtt_payload.py --help
python3 -m unittest examples/home-assistant/test_ha_payload.py -v
```

| Input | Result |
|---|---|
| Missing field, `null`, wrong type, `NaN`, `Infinity` | `null` in the output, "unknown" in Home Assistant |
| An error reply of the dashboard, such as `authentication_required` | Exit 0, `"ok": false` and the code in `error` |
| Empty, not JSON, not an object, unreadable | Exit 1, a message on stderr, nothing on stdout |
| A key that looks like a credential (`token`, `password`, `cookie`, `api_key` and so on) | Dropped. `redacted` lists where it was, never the value |

`redacted` normally has two harmless entries, `result.agent.budget.tokens_per_day` and `result.agent.credential_source`: the names match, but
the fields hold no credential.

### Publish it

This script reads the status with a view-only session, so it stores no token. It needs `curl`, `mosquitto_pub`, and the address in
`GARAGE_TRUSTED_LAN_AUTHORITY`. Save it as `garage-audio-mqtt.sh`:

```sh
#!/bin/sh
# Usage: garage-audio-mqtt.sh BASE_URL MQTT_HOST REPOSITORY
set -eu
umask 077
base=$1 broker=$2 bridge=$3/examples/home-assistant/status_to_mqtt_payload.py
work=${XDG_STATE_HOME:-$HOME/.local/state}/garage-audio-mqtt
mkdir -p "$work"
# Uses the saved session again while it is valid, and opens a new one when it has ended.
curl -fsS -m 10 -b "$work/cookies" -c "$work/cookies" -o /dev/null "$base/api/session"
curl -fsS -m 10 -b "$work/cookies" -o "$work/status.json" "$base/api/status"
python3 "$bridge" --discovery "$work/status.json" > "$work/discovery.json"
python3 "$bridge" --state "$work/status.json" > "$work/state.json"
python3 -c 'import json, sys
for message in json.load(sys.stdin): print(message["topic"], json.dumps(message["payload"]))' < "$work/discovery.json" |
  while read -r topic payload; do
    printf '%s' "$payload" | mosquitto_pub -h "$broker" -t "$topic" -r -s
  done
mosquitto_pub -h "$broker" -t garage_audio/garage_audio/state -f "$work/state.json"
```

Run it every minute, for example from cron, as an ordinary user:

```text
* * * * * sh /path/to/garage-audio-mqtt.sh http://192.0.2.10:8098 <mqtt-host> /path/to/garage-audio
```

- **Broker login:** put `-u`, `-P` and the TLS options in `~/.config/mosquitto_pub`, one per line, mode 600. On the command line, other users can see them.
- **Discovery messages are retained, the state is not.** After five minutes without a new state, Home Assistant shows the entities as
  unavailable, so a stopped cron job or an unreachable dashboard does not look like "ready".
- **To remove the entities,** stop the job and publish an empty retained message (`mosquitto_pub -r -n`) to each `.../config` topic.
- **Without a trusted LAN address,** use the login from [the curl example](#try-it-with-curl) instead of `/api/session`, and keep the cookie
  file for most of an hour.
- **More than one system:** give each its own `--node-id`, in both calls, and change the state topic to match.
- **The active scene** needs an operator session. Save the reply of `scene_list` to a file and add `--scenes FILE` to both calls. An error
  reply in that file ends the bridge with exit 1.

## Together with an AI agent

Home Assistant is good at fixed rules: *door opens, apply this scene*. For "make it a bit less boomy with the door open", use an agent over MCP. The
two do not need to know each other: they use the same scenes on the same server. [Connecting MCP clients](mcp.md) explains the setup. Over stdio the
agent holds no dashboard token.

| You want | Tools |
|---|---|
| See scenes, and what one would change | `scene_list`, `scene_preview` |
| Save, apply and undo a scene | `scene_save`, `scene_apply`, `scene_revert` |
| Silence | `playback_stop`, `playback_pause` |
| State, and why there is no sound | `system_status`, `diagnostics_analyze` |

These are the names on the [Garage Audio MCP server](mcp.md#tools), where **changes apply directly, without an approval step**. On the
[Ops MCP server](mcp.md#listening-scenes), saving, applying and reverting scenes needs `allow_write`, which is on by default, and applying and
reverting are refused with `require_approval`. Its stop tool is `ma_stop_playback`.

Both servers can also start playback if Music Assistant is set up. On the Ops MCP server you can switch that off with `allow_playback: false`. On the
Garage Audio MCP server you cannot, so say it in the prompt:

```text
Use only scene_list and scene_preview until I say yes. Do not start playback and do not raise the volume.

1. Call scene_list. Show the active scene and my custom scenes.
2. Propose a scene with the id open_door_driveway for an open garage door: cut-only EQ, less sub, a volume ceiling.
   Show me the values first. After my yes, call scene_save, then scene_preview.
3. Tell me whether applying it would stop the music. Home Assistant applies it when the door opens; do not call scene_apply.
```

```text
The garage is too loud for the time of day. Call playback_stop now.
Then show with scene_preview what late_night would change. Apply it only after my yes. I press Play myself.
```

## Known limits

- **Not tested in a real Home Assistant.** YAML keys and action names follow its documentation at the time of writing (December 2026).
- **Polling only.** The state is up to a minute old. For stopping sound in an emergency, use the amplifier's switch.
- **Sessions last an hour.** If the login fails for an hour, the sensors show an error and the automations do nothing but notify you.
- **The rest sensor shows no scene.** Call `rest_command.garage_audio_scene_list` with a response variable, or use `--scenes` with the bridge.
- **An operator session cannot be limited to scenes.** The dashboard has two roles, not permissions per operation.
- **HTTP only in the examples.** With an [HTTPS name](../dashboard.md#tailscale-hostnames-and-https), use `https://` in the URL and in `Origin`.
- **Software state only.** `playing` means that the worker plays, not that somebody hears it.

## Related

- [Dashboard: access and state](../dashboard.md#access-and-state) and the [API contract](../../API_CONTRACT.md)
- [Listening scenes](../listening-scenes.md), [quiet hours](../playback-schedules.md) and the [open door advisor](../open-door-advisor.md)
- [Security policy](../../SECURITY.md) and [safety invariants](safety-invariants.md)
- [Agent prompt library](agent-prompt-library.md) and [everyday operations](everyday-operations.md)
- [Troubleshooting the 403 answers](troubleshooting.md#dashboard-403-host-and-origin-checks)
