# Scenes and automation recipes

Five listening scenes for a garage that is a workshop by day and a listening room in the evening, the quiet-hours rules that go with
them, and ways to automate them without losing control of the volume. All of it is in one example file, which a script checks against the
limits of the code.

**Status:** the scenes are example values, not measured corrections. The file, the validator and every command in an `sh` block
on this page were run in software. Nothing here was confirmed on real speakers ([status](../../README.md#status)).

| File | What it is |
|---|---|
| [shop-workday-scenes.example.json](../../examples/scenes/shop-workday-scenes.example.json) | The pack: 5 scenes and 5 quiet-hours rules |
| [validate_scene_packs.py](../../examples/scenes/validate_scene_packs.py) | Checks a pack. Plays, writes and applies nothing |
| [test_scene_packs.py](../../examples/scenes/test_scene_packs.py) | Tests of both |

You need Python 3.13 or newer and a checkout. Run the commands from its root; no audio hardware is needed.

## Three things to know first

- **Nothing runs by itself.** A quiet-hours rule acts only when something calls `schedule_evaluate` with `apply: true`. The duration of a
  scene is information: nothing stops or reverts when it is over.
- **Nothing here starts playback or raises the volume.** A volume ceiling lowers a higher volume once, when the scene or the rule is
  applied. Somebody can turn it up again afterwards.
- **A scene has no limiter field.** The limiter is always on, and a scene cannot change it. `protection.limiter_db` in the pack is the
  level that you *expect* your system to have. The validator checks that it is a possible level, not that your system uses it.

## The five scenes

| Scene | For | Sound | Sub trim | Ceiling | Duration |
|---|---|---|---|---|---|
| `morning-coffee-low-level` | Quiet listening at about 55 dB | Loudness curve at strength 0.5 | -1.5 dB | 35 | 90 min |
| `woodworking-shop-focus` | Music for hand work | Low shelf -3 dB, -2 dB around 400 Hz, high shelf -3 dB | -4 dB | 45 | 120 min |
| `evening-critical-listening` | Sitting down at about 75 dB | Light loudness curve, at most 3.4 dB | -0.5 dB | 70 | 180 min |
| `open-door-driveway` | Bay door open | Low shelf -4 dB on mains and sub | -6 dB | 55 | 180 min |
| `quiet-hours-neighbor-safe` | Late, with neighbors | Low shelf -8 dB on mains and sub, high shelf -2 dB | -12 dB | 25 | 90 min |

The ceiling is a volume setting in percent, **not a loudness**. What 35 means in dB depends on your amplifier and speakers, so set the
ceilings with a sound level meter.

## Validate a pack

```sh
python3 examples/scenes/validate_scene_packs.py examples/scenes/shop-workday-scenes.example.json
python3 examples/scenes/validate_scene_packs.py examples/scenes/shop-workday-scenes.example.json --json
python3 -m unittest examples/scenes/test_scene_packs.py
```

The first command prints:

```text
PASS examples/scenes/shop-workday-scenes.example.json: 5 scenes, 5 quiet-hours rules
```

A pack that breaks a limit gets `FAIL` and one line per problem, for example:

```text
FAIL my-pack.json: 1 problem(s)
  * scenes[0].scene: duration_minutes: a whole number from 1 to 240
```

| Exit status | Meaning |
|---|---|
| 0 | PASS |
| 1 | FAIL, also for a file that is missing or is not JSON |
| 2 | Usage error |

To make your own pack, copy the example, change it and validate the copy.

## The pack format

This is an example format for sharing and checking. It is **not** `listening-scenes.json`, the private file of the dashboard: do not copy
a pack over that file. No tool imports a pack; you [save its scenes](#from-the-pack-to-a-saved-scene) one by one.

| Field | Value |
|---|---|
| `schema` | `1` |
| `name`, `description` | Text, not blank |
| `protection` | `{"limiter_db": -1.0}`: a number from -12.0 to -0.1 dBFS |
| `scenes` | 1 to 32 entries, see below |
| `quiet_hours` | 0 to 32 rules, see below |

Every field is required, and unknown ones are refused. An entry of `scenes` has:

| Field | Value |
|---|---|
| `scene` | Exactly the seven fields of a [listening scene](../listening-scenes.md#the-scene-model): `id`, `name`, `description`, `filters`, `sub_trim_db`, `max_volume_pct`, `duration_minutes`. The last three can be `null` |
| `notes` | Optional text |
| `loudness` | Optional: `listening_spl_db` (45 to 85), `reference_spl_db` (70 to 85), `strength` (0 to 1) and `max_cut_db` (-24 to 0), the settings behind the filters. For information: nobody computes the filters from them |

A rule in `quiet_hours` has exactly the nine fields of a [quiet-hours rule](../playback-schedules.md#rules): `id`, `name`, `enabled`,
`days`, `start_hhmm`, `end_hhmm`, `max_volume_pct`, `scene_id` and `action`. In a pack, `days` is a list in week order, from `mon` to
`sun`. `max_volume_pct` and `scene_id` can be `null`.

The validator calls the same checks as the tools that save scenes and rules, so a pack is held to the real limits: gains of -12 to 0 dB,
at most 6 filters per speaker, no high shelf and nothing above 300 Hz on a sub, at most 240 minutes. It also refuses:

- a scene id that occurs twice or belongs to a [built-in scene](../listening-scenes.md#built-in-scenes), and a rule id that occurs twice;
- a rule whose `scene_id` is neither in the pack nor built in;
- `true` or `false` in place of a number, `NaN` and `Infinity`;
- a key that occurs twice in one object, which most JSON readers accept silently.

## Recipes

### Morning, low volume

At a low level the ear loses bass first, so quiet music sounds thin. The [loudness planner](../loudness-planner.md) works out from
ISO 226 what to cut so that the balance is right again. It never boosts.

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli loudness contour --listening-spl 55 --strength 0.5
PYTHONPATH=. python3 -B -m garage_audio.cli loudness plan --preset late_night
```

**You cannot copy these filters into a scene.** The planner uses high shelves far below 1000 Hz and peaking cuts above it. The device
worker takes neither. `morning-coffee-low-level` follows the same curve with filters that it does take:

- Two wide cuts and a high shelf on the mains follow the curve from 80 Hz up, within 0.4 dB RMS. At 12.5 kHz the scene is 1.3 dB lower.
- The curve is about 1.5 dB down between 30 and 80 Hz. That is the subwoofer trim.
- This assumes a sub that takes over near 80 Hz. Without one, the sub trim is skipped.

The midrange gets 6.6 dB quieter. If you turn the volume up by as much, the bass gets it too, and the protection of the cuts is gone.

### Workshop, with noise in the background

Ask first whether music makes sense at all. In a quiet garage it does:

```sh
echo '{"preset": "idle_garage", "target_listening_dba": 70, "session_minutes": 120}' |
  PYTHONPATH=. python3 -B -m garage_audio.cli noise-floor floor -
```

With `"preset": "dust_collector"` the same command answers `FAIL`, ends with 1 and advises to pause the music.

- **Never turn the music up against a tool.** It does not remove the noise; it only adds to the dose of your ears.
- **Pause when tools run.** From 80 dBA of noise the [noise floor advisor](../noise-floor-advisor.md) says so, but it stops nothing. It
  works with the numbers you give it and hears nothing. Pause the music yourself, or ask the agent for `playback_pause`.
- **Wear hearing protection** with power tools, the compressor and the dust collector, with or without music.
- **After a break of 10 minutes** the worker ends the pause and stops. Press Play again.

`woodworking-shop-focus` is for the time between the cuts: layout, sanding by hand, glue-up. It takes out rumble and some treble, and
its ceiling keeps the music below a conversation level only if you have set that ceiling with a meter.

### Garage door open

An open bay loses bass and lets the rest out to the neighbors. `open-door-driveway` lowers the bass, which carries furthest, and does not
try to replace what the door loses. Estimate what arrives next door before the party, with your own numbers:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio.open_door_advisor import evaluate_driveway_spill

report = evaluate_driveway_spill(75, 20, time_of_day='evening')  # 75 dBA at 1 m outside, neighbor at 20 m
print(report['status'], round(report['neighbor_spl_dba'], 1), 'dBA, limit', report['compliance']['limit_dba'])
print(report['dsp_cuts'])
EOF
```

```text
warn 49.0 dBA, limit 55.0
{'master_trim_db': 0.0, 'sub_trim_db': 0.0, 'high_pass_hz': None}
```

The limit is a typical value, not your local law. Aim the speakers at the bay before you turn anything up, and close the door when the
quiet hours begin. More: [driveway etiquette](../open-door-advisor.md#driveway-etiquette).

### Evening, critical listening

`evening-critical-listening` is light on purpose: at 75 dB, against a reference of 83 dB, there is little to compensate.

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli loudness contour --listening-spl 75 --reference-spl 83
```

- **A scene replaces the correction EQ, also a measured one.** If you have tuned the room, that correction is worth more than this scene.
  The built-in scene `reference` has no EQ at all, so it removes the correction too. `scene_revert` brings it back.
- **Do not compare scenes by ear without matching the level.** The louder one usually wins. See the
  [listening test advisor](../listening-test-advisor.md#level-matching).
- **Watch the clock.** Playback stops after 4 hours, and no scene extends that.

### Quiet hours that respect the neighbors

`quiet-hours-neighbor-safe` has no loudness compensation. That would keep the bass, and bass is what passes through walls. The rules of
the pack:

| Rule | Days on which it starts | Time | Effect |
|---|---|---|---|
| `weekday-morning` | Monday to Friday | 07:00 to 09:00 | Ceiling 35, `morning-coffee-low-level` |
| `weeknight-wind-down` | Sunday to Thursday | 21:00 to 22:30 | Ceiling 25, `quiet-hours-neighbor-safe` |
| `weeknight-cutoff` | Sunday to Thursday | 22:30 to 07:00 | Stops playback |
| `weekend-wind-down` | Friday, Saturday | 22:00 to 23:30 | Ceiling 25, `quiet-hours-neighbor-safe` |
| `weekend-cutoff` | Friday, Saturday | 23:30 to 08:00 | Stops playback |

- A window past midnight belongs to the day on which it starts: the Friday cutoff lasts until Saturday 08:00.
- Applying a scene that changes the EQ stops the music. It is heard at the next Play, which somebody has to press. For a wind-down
  without that gap, set `scene_id` to `null` and keep the ceiling.
- When a window ends, nothing is restored. The volume stays low, and the scene stays until `scene_revert` or another scene.

See what the rules ask for at a given moment, without a dashboard:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
import json
from garage_audio.playback_schedules import evaluate, local_time

with open('examples/scenes/shop-workday-scenes.example.json') as file:
    rules = json.load(file)['quiet_hours']
for now in ('2026-03-06T20:00:00+00:00', '2026-03-06T22:30:00+00:00', '2026-03-07T07:30:00+00:00'):
    found = evaluate({'rules': rules, 'sleep_timer': None}, local_time(now, 'UTC'))
    print(now[:16], [rule['id'] for rule in found['active_rules']], found['playback_action'],
          found['volume_ceiling_pct'], found['scene_id'])
EOF
```

```text
2026-03-06T20:00 [] None None None
2026-03-06T22:30 ['weekend-wind-down'] None 25 quiet-hours-neighbor-safe
2026-03-07T07:30 ['weekend-cutoff'] stop 25 None
```

## From the pack to a saved scene

`scene_save` takes the fields of `scene` as its arguments: `id` and `name` are required; `description`, `filters`, `sub_trim_db`,
`max_volume_pct` and `duration_minutes` are optional. **Leave out a field that is `null`**: the tool wants a number or nothing.
`notes`, `loudness` and `protection` are not arguments. The same goes for `schedule_save` and the fields of a rule. This prints the calls
and sends nothing:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
import json

with open('examples/scenes/shop-workday-scenes.example.json') as file:
    pack = json.load(file)
calls = [('scene_save', entry['scene']) for entry in pack['scenes']]
calls += [('schedule_save', rule) for rule in pack['quiet_hours']]
for tool, fields in calls:
    print(tool, json.dumps({name: value for name, value in fields.items() if value is not None}))
EOF
```

1. Save the scenes first. `schedule_save` refuses a rule whose scene does not exist.
2. `scene_save` and `schedule_save` change no sound. They replace a scene or rule with the same id as a whole.
3. Look at `scene_preview` before `scene_apply`. `notes` says what your speaker layout skips.
4. `scene_apply` stops the music if it changes the EQ. `scene_revert` goes back once.

## Prompts for an agent

The tools are on two servers, and `schedule_*` is only on the first:

| Server | Tools used here |
|---|---|
| [Garage Audio MCP](mcp.md#garage-audio-mcp) | `scene_list`, `scene_preview`, `scene_save`, `scene_delete`, `scene_apply`, `scene_revert`, `schedule_list`, `schedule_save`, `schedule_delete`, `schedule_evaluate`, `sleep_timer_set` |
| [Ops MCP](mcp.md#ops-mcp) | The `scene_*` tools, and the planners `loudness_contour_plan`, `spl_headroom_budget`, `safe_listening_plan`, `loudness_plan_audit`, `noise_floor_assess` |

"Change nothing" in a prompt is a request, not a lock. What holds in any case is in the
[agent prompt library](agent-prompt-library.md#what-is-enforced-and-what-is-only-a-request).

Look first, with either server for the scenes and the first one for the rules:

```text
Use only scene_list, scene_preview, schedule_list and schedule_evaluate. Never set apply. Change nothing.

1. Which scenes do I have, which one is active, and can I go back?
2. Preview morning-coffee-low-level: what would change, what is skipped, and would it stop the music?
3. What would my quiet-hours rules do on [2026-03-06T22:30:00+01:00]? Name the rule behind each action.
4. Tell me whether anything calls schedule_evaluate regularly. If you cannot know, say so.
```

Plan a level, with the ops server:

```text
Use only loudness_contour_plan, spl_headroom_budget, safe_listening_plan, loudness_plan_audit and noise_floor_assess. Apply nothing.

I listen at about [55] dB. My speakers have [88] dB sensitivity, the amplifier [100] W per speaker, and I sit [3] m away.
Background noise: [48] dBA.
1. What does the ear lose at that level, and which cuts give it back?
2. Do I have the headroom? Audit the plan and show me every warning.
3. Is the noise low enough for music, or should I pause it?
Suggest cuts only. If a level is not reached, tell me to listen at a lower one.
```

Save, once you have read the preview:

```text
Save these scenes with scene_save and these rules with schedule_save, exactly as given: [paste the calls]
Read them back with scene_list and schedule_list and show me every difference. Do not apply a scene, and do not call
schedule_evaluate with apply.
```

Stop the music later tonight:

```text
Set a sleep timer of [60] minutes. Use the one that stops playback by itself, and tell me which tool you used.
```

The right one is `playback_sleep_timer_set`. `sleep_timer_set` stores a timer that acts only through `schedule_evaluate`; it survives a
restart, the other one does not.

## Automation patterns

A job scheduler can ask the system what the rules want. The patterns here only **read**: they show or log the answer, and enforce nothing.

**The files below are templates.** They need your own installation, and they were not run against one. There is no Home Assistant
integration in this repository.

### Ask for the evaluation over HTTP

The Garage Audio MCP server [over HTTP](mcp.md#over-http) answers a single request. Use the operation `schedule.evaluate` through
`garage_operation`: unlike the tool `schedule_evaluate`, it has no `apply` argument and is always a dry run. Save this as
`evaluate.json`:

```json
{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
 "params": {"name": "garage_operation", "arguments": {"operation": "schedule.evaluate", "args": {}}}}
```

The answer is in `result.structuredContent`. Its `ok` says whether the call worked, and its `result` has `active_rules`,
`playback_action`, `volume_ceiling_pct` and `scene_id`. `evaluated_at` shows the clock and the time zone in use. A container often runs
in UTC; then add `"timezone": "Europe/Berlin"`, with your own zone, to `args`.

**The token of this server controls the whole system**, not just this request. Keep it in a file that only its owner can read, and keep
the server on the loopback address.

### Cron

On the audio host, log every 15 minutes what the rules ask for. The file `headers` has mode 600 and holds the lines
`Authorization: Bearer <token>`, `Content-Type: application/json` and `Accept: application/json, text/event-stream`:

```text
*/15 * * * * cd /absolute/path/to/evaluate && curl -fsS -m 10 -H @headers --data @evaluate.json http://127.0.0.1:8770/mcp >> evaluate.log
```

Check a pack every night, so that a careless edit is noticed. Cron sends mail about output if the host is set up for it:

```text
30 3 * * * cd /absolute/path/to/garage-audio && python3 -B examples/scenes/validate_scene_packs.py /absolute/path/to/my-pack.json
```

### Home Assistant

A sensor for the ceiling that the rules ask for, if Home Assistant runs on the audio host and shares its network. `secrets.yaml` holds
`garage_audio_bearer`, the word `Bearer`, a space and the token:

```yaml
sensor:
  - platform: rest
    name: Garage quiet hours ceiling
    resource: http://127.0.0.1:8770/mcp
    method: POST
    headers:
      Authorization: !secret garage_audio_bearer
      Content-Type: application/json
      Accept: application/json, text/event-stream
    payload: >-
      {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "garage_operation",
      "arguments": {"operation": "schedule.evaluate", "args": {}}}}
    value_template: "{{ value_json.result.structuredContent.result.volume_ceiling_pct or 'none' }}"
    scan_interval: 300
```

Use it for a reminder, such as a light that turns on when the ceiling is not `none`. It shows what the rules want, not how loud it is.

### When you want the rules to act

Then something has to call the tool `schedule_evaluate` with `apply: true`, for example every minute. That is a decision of the owner,
so there is no template for it here. Before you do it:

- Run the dry run for a week and compare the log with what you expected.
- Know what it does: it stops or pauses playback, lowers the volume and applies scenes. It never starts playback or raises the volume.
- It repeats. A volume that somebody turned up is lowered again, and a scene that somebody reverted is applied again.
- If the scheduler stops, the quiet hours stop with it, and nothing tells you. Do not rely on it where the law or your neighbors do.

Details: [quiet hours and the stored sleep timer](../playback-schedules.md#evaluation).

[Routing rules](../source-routing.md) choose a scene and limits by source. The command only shows the answer, and nothing applies these
rules yet:

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli routing evaluate --source any --time 22:30 --day fri
```

## Safety invariants

| Limit | Value | More |
|---|---|---|
| EQ in a scene | Cuts only, -12 to 0 dB. A boost is refused, not lowered to 0 | [Limiter, headroom and cuts](safety-invariants.md#limiter-headroom-and-cuts) |
| Sub trim in a scene | -12 to 0 dB, and never above your own trim | [Scene safety](../listening-scenes.md#safety) |
| Limiter | Always on, -12 to -0.1 dBFS, default -1. Only the owner sets it, in the [tuning policy](../operations/install.md#10b-tuning-policy) | [The table](safety-invariants.md#the-table) |
| Playback | Stops after 240 minutes. No scene, rule or timer extends that | [Playback cap](safety-invariants.md#playback-cap) |
| Quiet-hours rules | Never start playback, never raise the volume | [Schedule safety](../playback-schedules.md#safety) |
| Workshop noise | From 80 dBA of noise: pause the music. Advice only, nothing stops it | [Thresholds](../noise-floor-advisor.md#thresholds) |

These limits hold for the digital signal. None of them knows how loud it is at your ear, or at the neighbor's window.

## Related

- [Listening scenes](../listening-scenes.md) and [quiet hours](../playback-schedules.md): the reference for every field and tool
- [Loudness planner](../loudness-planner.md), [noise floor advisor](../noise-floor-advisor.md) and [open door advisor](../open-door-advisor.md)
- [Real-world use cases](use-cases.md) and the [Python SDK cookbook](python-sdk-cookbook.md)
- [Connecting MCP clients](mcp.md)
