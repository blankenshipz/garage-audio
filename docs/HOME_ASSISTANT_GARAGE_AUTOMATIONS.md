# Home Assistant garage automations

Four blueprints that let Home Assistant react to the garage: the door, a shop tool, the time of day, and an empty room. They change scenes,
lower the volume or stop the sound. They never start it.

> **Status:** written from the server code. The files pass the [validator](#check-the-blueprints). **They were not tested in a real Home
> Assistant, and not with a real garage door, smart plug or DAC.** Try each one while you stand next to the amplifier.

| Blueprint | When | What Garage Audio does |
|---|---|---|
| [Garage door scene switch](../examples/home-assistant-automations/01-garage-door-scene-switch.yaml) | The door opens or closes | `scene_apply` |
| [Shop tool auto duck](../examples/home-assistant-automations/02-shop-tool-auto-duck.yaml) | A smart plug reports more than 400 W | `audio_volume_get` and `audio_volume_set`, or `playback_pause` |
| [Quiet hours neighbor mode](../examples/home-assistant-automations/03-quiet-hours-neighbor-mode.yaml) | Evening and morning | `scene_apply`, and `audio.config.get` to read the limiter |
| [Idle and play cap guard](../examples/home-assistant-automations/04-idle-and-playcap-guard.yaml) | Before the 4-hour cap, or without motion | `audio.stop` |

## What Garage Audio cannot do

Some things that you may expect do not exist. The blueprints use the closest real operation:

| You may want | What there is |
|---|---|
| A Home Assistant integration, webhooks or an API key | An HTTP API with a login, a session cookie and a CSRF token. Home Assistant polls it |
| A built-in scene for an open door or a closed garage | [Custom scenes](#save-the-two-scenes) that you save once |
| A tighter limiter at night | No operation changes the limiter. Blueprint 3 reads it and tells you when it is higher than you want |
| Standby | No operation for it. `audio.stop` ends the sound and closes the audio device. The amplifier stays on |
| A longer play cap | Nothing can extend it. Blueprint 4 only tells you that it is near |

## Set up the connection

1. **Install the [example package](../examples/home-assistant/garage_audio_packages.yaml)** with the steps in
   [Home Assistant, REST and MQTT](guides/home-assistant-and-webhooks.md#install-the-package). It has the sensors, the commands for scenes and
   stop, and the time helper for the start of quiet hours. The steps include the login script, because **a session ends after one hour**.

2. **Delete the `automation:` part of that package.** It has a door and a quiet-hours automation of its own, and they would run as well.

3. **Check `/config/configuration.yaml`.** It needs the packages:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

4. **Add four commands and one helper.** Save this as `/config/packages/garage_audio/garage_automations.yaml`. It is a generic
   `rest_command` template: replace `<YOUR_GARAGE_AUDIO_HOST>` everywhere with the name or address of your dashboard.

   ```yaml
   rest_command:
     garage_audio_volume_get:
       url: "http://<YOUR_GARAGE_AUDIO_HOST>:8098/api/operations"
       method: POST
       headers:
         Cookie: !secret garage_audio_session_cookie
         Origin: "http://<YOUR_GARAGE_AUDIO_HOST>:8098"
         X-CSRF-Token: !secret garage_audio_csrf_token
       content_type: application/json
       payload: '{"operation": "audio_volume_get", "args": {}}'
       timeout: 30

     garage_audio_volume_set:
       url: "http://<YOUR_GARAGE_AUDIO_HOST>:8098/api/operations"
       method: POST
       headers:
         Cookie: !secret garage_audio_session_cookie
         Origin: "http://<YOUR_GARAGE_AUDIO_HOST>:8098"
         X-CSRF-Token: !secret garage_audio_csrf_token
       content_type: application/json
       payload: '{"operation": "audio_volume_set", "args": {"level": {{ level | int }}}}'
       timeout: 30

     garage_audio_playback_pause:
       url: "http://<YOUR_GARAGE_AUDIO_HOST>:8098/api/operations"
       method: POST
       headers:
         Cookie: !secret garage_audio_session_cookie
         Origin: "http://<YOUR_GARAGE_AUDIO_HOST>:8098"
         X-CSRF-Token: !secret garage_audio_csrf_token
       content_type: application/json
       payload: '{"operation": "playback_pause", "args": {}}'
       timeout: 30

     garage_audio_config_get:
       url: "http://<YOUR_GARAGE_AUDIO_HOST>:8098/api/operations"
       method: POST
       headers:
         Cookie: !secret garage_audio_session_cookie
         Origin: "http://<YOUR_GARAGE_AUDIO_HOST>:8098"
         X-CSRF-Token: !secret garage_audio_csrf_token
       content_type: application/json
       payload: '{"operation": "audio.config.get", "args": {}}'
       timeout: 30

   input_datetime:
     garage_audio_quiet_end:
       name: Garage quiet hours end
       has_date: false
       has_time: true
   ```

   The two secrets are the ones that the login script writes to `secrets.yaml` in the same folder. **Never type a cookie or a token into this
   file.** The address must be in `GARAGE_APP_AUTHORITIES` on the audio host, with the port and the same spelling, or the answer is 403.

5. **Check and restart.** Use *Developer tools*, *YAML*, *Check configuration*, then restart Home Assistant.

6. **Set both times**, `input_datetime.garage_audio_quiet_start` and `input_datetime.garage_audio_quiet_end`. Until they differ, blueprints 1
   and 3 treat the whole day as quiet hours, on purpose.

7. **Test one harmless command.** In *Developer tools*, *Actions*, run `rest_command.garage_audio_config_get`. The reply must contain
   `ok: true`. An operation that is refused also has HTTP status 200, so look at `ok`. The
   [table of error codes](guides/home-assistant-and-webhooks.md#install-the-package) explains the others.

The volume commands need Music Assistant connected to Garage Audio. Everything here except reading the configuration and stopping needs an
operator session, which the login script opens.

### Save the two scenes

Blueprints 1 and 3 use two scenes of your own. Save them with an [agent over MCP](guides/mcp.md#listening-scenes) (`scene_save`), or send each as
the `args` of the operation `scene_save`, as in the [curl example](guides/home-assistant-and-webhooks.md#try-it-with-curl). The numbers are
examples, not a tuning for your garage.

The closed garage. **A scene replaces the whole correction EQ, also a measured one**, so put your room correction in here:

```json
{"id": "closed_garage_room_eq", "name": "Closed garage",
 "filters": {"mains": [{"freq": 250, "q": 1, "gain": -2}],
             "sub": [{"freq": 45, "q": 3, "gain": -4}]}}
```

A scene has one filter list for the mains and one for the sub. If your correction differs between left and right, a scene cannot hold it
exactly. Then do not use blueprints 1 and 3 for that room without deciding which of the two you want.

The open door, with less bass and a volume ceiling:

```json
{"id": "open_door_driveway", "name": "Open door", "sub_trim_db": -6, "max_volume_pct": 35,
 "filters": {"mains": [], "sub": [{"type": "Lowshelf", "freq": 60, "q": 0.7, "gain": -4}]}}
```

Look at each with `scene_preview` before you use it. Every gain is from -12 to 0 dB; a boost is refused. See
[Listening scenes](listening-scenes.md).

## Import the blueprints

You need Home Assistant 2024.10 or newer. Copy the four YAML files from
[`examples/home-assistant-automations/`](../examples/home-assistant-automations/README.md) to `/config/blueprints/automation/garage_audio/` and
reload the automations. Or import each one in *Settings*, *Automations & scenes*, *Blueprints*, *Import blueprint* with its GitHub address:

```text
https://github.com/blankenshipz/garage-audio/blob/main/examples/home-assistant-automations/01-garage-door-scene-switch.yaml
https://github.com/blankenshipz/garage-audio/blob/main/examples/home-assistant-automations/02-shop-tool-auto-duck.yaml
https://github.com/blankenshipz/garage-audio/blob/main/examples/home-assistant-automations/03-quiet-hours-neighbor-mode.yaml
https://github.com/blankenshipz/garage-audio/blob/main/examples/home-assistant-automations/04-idle-and-playcap-guard.yaml
```

Then create an automation from each blueprint that you want.

## The four automations

**A scene that changes the sound settings stops the music.** It is heard at the next Play, which a person presses. This applies to
blueprints 1 and 3.

### 1. The garage door

*You open the door to work on the driveway. The bass goes down before the neighbors hear it.*

- After the door has been open for 10 seconds, it applies `open_door_driveway`. After it has been closed for 10 seconds, it applies
  `closed_garage_room_eq`.
- **During quiet hours it does nothing**, so the quiet scene stays, whatever the door does.
- A sensor that comes back after a restart does not count as a door that moved.
- The volume ceiling of a scene works once. Closing the door does not raise the volume again.

If you do not want the music to stop when somebody drives in, leave this one out.

### 2. The shop tool

*You start the table saw. The music drops to 15 %.*

- The smart plug must report more than 400 W for 2 seconds. Set the threshold above the idle power of your tool.
- **Lower the volume** reads the present volume and sends a new one only when that is lower. **Pause** pauses the player.
- **Nothing comes back when the tool stops.** You turn it up or press Play yourself, when your ears and hands are free.
- If the volume cannot be read, you get a notification and nothing changes.

**This is not hearing protection.** The saw is the loud part; wear ear protection. Less music does mean that you do not turn it up over the
saw. **It does not protect a circuit either.** On a shared 15 A circuit the tool is nearly all of the load, and quieter music changes little.
Give the tool its own circuit if you can, and leave the breaker to do its work. The plug must be rated for the starting current of the
tool, and nothing here switches the plug.

### 3. Quiet hours

*At 22:00 the bass goes down. At 07:00 the daytime sound is back, but silent until somebody presses Play.*

- In the evening it applies the built-in `late_night`: a low shelf of -4 dB on the mains and the sub, a sub trim of at most -4 dB, and a
  volume ceiling of 40 %. For more, save your own scene and enter its id.
- In the morning it applies the daytime scene, or the driveway scene when you chose a door sensor and the door is open.
- If Home Assistant starts during quiet hours, it applies the quiet scene after a minute.
- **The volume ceiling works once.** Somebody can turn it up again. For a ceiling that holds, see
  [quiet-hours rules](playback-schedules.md), and use one of the two, not both.

**The limiter is read, not set.** Its ceiling can be from -12.0 to -0.1 dBFS, and the default is -1.0. It is in the tuning policy of the owner on the
audio host ([audio configuration](audio-configuration.md)), and it is the same by day and by night. If you want a lower one, the owner sets it
there. Enter your limit in the blueprint, and you get a notification in the evening when the limiter is higher or cannot be read.

### 4. The empty garage and the play cap

*You went in for dinner. After 30 minutes without motion, the sound stops.*

- **Before the cap:** 15 minutes before the audio worker stops by itself, you get a notification. You can add the notify action of your phone.
- **No motion:** when the motion sensor has been off for 30 minutes and something plays or is paused, it sends `audio.stop`. It does not do so
  during a measurement, because people leave the garage for that.
- For several motion sensors, make a group helper and choose the group.
- A party on the driveway looks like an empty garage. Add a sensor outside to the group, or switch the automation off for the evening.
- The state is polled once a minute, so both can be a minute late. A restart of Home Assistant starts the 30 minutes again at the next motion.

## Check the blueprints

From the root of the repository:

```sh
python3 examples/home-assistant-automations/validate_automations.py
```

The output:

```text
ok   01-garage-door-scene-switch.yaml: YAML, structure, secrets, limits
ok   02-shop-tool-auto-duck.yaml: YAML, structure, secrets, limits
ok   03-quiet-hours-neighbor-mode.yaml: YAML, structure, secrets, limits
ok   04-idle-and-playcap-guard.yaml: YAML, structure, secrets, limits
All 4 blueprints passed: cuts -12 to 0 dB, limiter -12 to -0.1 dBFS, times up to 240 min.
```

It exits with 0 when everything is right and with 1 when not. It checks the structure, the inputs, the allowed actions, addresses and secrets,
and the limits. It uses a small YAML reader of its own, and compares with PyYAML when that is installed. It does not know your entities or your
version of Home Assistant.

## Why the limits stay on

Home Assistant is outside the safety system of Garage Audio, and that is intended. An automation can have a wrong sensor, an old state or a
mistake in a template. So the server and the audio worker keep their own limits, whoever sends the command:

- **The 4-hour play cap** is in the audio worker. It ends playback 240 minutes after it started, also when Home Assistant is down. It limits how
  long forgotten music can heat voice coils and annoy a street. No operation extends it. After any stop, also the one of blueprint 4, a
  person can press Play and a new run begins. None of these blueprints does that.
- **Cut only.** EQ and trims are from -12 to 0 dB. A boost costs amplifier headroom and cone excursion, so it is refused, not reduced.
- **The limiter is always on**, as the last step on every output. No scene can reach it.
- **No start from Home Assistant.** An automation does not know who has an ear at the speaker. An operator session *could* start playback with
  Music Assistant, so do not add that: read [what Home Assistant may do](guides/home-assistant-and-webhooks.md#what-home-assistant-may-do).
- **The session is powerful.** Everybody who can read the Home Assistant configuration or its backups can use it. Keep the dashboard on a LAN
  that you trust or on a tailnet, never on the internet.

In an emergency use the switch of the amplifier, not an automation. More in the [safety invariants](guides/safety-invariants.md).

## Help make it better

These blueprints need people with real garages. If you try one, you are ahead of us, and your report is worth a lot:

- **It works?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with your Home Assistant version and the kind of sensor.
  The first confirmed reports let us remove the "not tested" note above.
- **It does not work?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the trace of the automation. Remove
  addresses, cookies and tokens first.
- **You have a fifth automation?** [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls). Keep it cut-only, without secrets
  and without starting playback, and add it to the validator. [Contributing](../CONTRIBUTING.md) explains the rest.
- **It is useful to you?** Star the [repository](https://github.com/blankenshipz/garage-audio), so other garages find it.
