# Scene scheduler

**Decide what your garage may do at 22:30 with the door open before it happens, not after the neighbor has knocked.**

A garage rig is a bad neighbor by construction: big woofers, a thin metal door that is often open, and somebody's bedroom a few metres
away. "Remember to turn it down at nine" fails on the one evening that matters. So does a pile of automations in which each one sets the
volume and the last one wins.

The scene scheduler replaces that with one policy file and one answer. Give it a time and what you know about the garage. It names the
[listening scene](listening-scenes.md), the limiter ceiling, the bass cut, the volume ceiling and the play time that apply, **and which rule set
each of them**. The same input always gives the same answer, so you can test next Saturday night today.

Try it now. It needs no hardware, no configuration and no packages beyond Python:

```sh
python3 -m garage_audio.scene_scheduler --preset suburban-quiet-hours --at 2026-07-11T22:30:00
```

Then do three things: pick the [preset](#pick-a-preset) closest to your garage, [make it yours](#make-it-yours), and
[simulate a week](#see-the-whole-day-first) before anything depends on it.

The code is in `garage_audio/scene_scheduler.py` (standard library only). It is **read-only towards your system**: it plays nothing, sets no
volume and contacts no device. The one file it can write is the policy you name with `--save-policy`. Read the
[engine limits](#engine-limits) before you connect it to anything.

## Pick a preset

| Your garage | Start with | What it does |
|---|---|---|
| Attached garage, bedrooms next door | `suburban-quiet-hours` | Quiet 21:00-07:00 every night, calm music on workdays, a party only on weekend afternoons |
| Weekend work with the door up | `weekend-shop-door-guard` | The party scene gives way to a quieter one with less bass as soon as the door opens |
| Wrenching after the kids are asleep | `late-night-wrenching` | Never above -6 dBFS, speech first, a deeper cut from 23:00 |
| Garage and patio on different sources | `multi-zone-auto-idle` | A scene for each source, and a mute when nobody is listening |
| Measuring by day | `daytime-reference-calibration` | Flat sound only while the door is closed and the garage is quiet |

`--list-presets` prints all eight. The other three, `tight-suburban-warn`, `fail-quiet-hours-bypass` and `fail-play-cap-exceeded`, are wrong on
purpose. Run every command on this page from the root of the checkout, in `bash`. The outputs are unchanged, and complete unless the command
itself picks lines with `grep`.

## Four evenings, worked through

### Quiet hours in the suburbs

It is Saturday 22:30. The party ended at 20:00, but somebody presses Play again:

```sh
python3 -m garage_audio.scene_scheduler --preset suburban-quiet-hours --at 2026-07-11T22:30:00; echo "exit $?"
```

```text
Scene schedule: PASS (suburban-quiet-hours)
  At         sat 2026-07-11T22:30:00
  Scene      late_night, from quiet_hours:night (quiet_hours)
  Limits     limiter -6 dBFS, bass -6 dB, volume at most 35 %, play cap 240 min, idle mute 30 min
  Remaining  240 min of play time
  Actions    QUIET_HOURS_ACTIVE
Set by:
  limiter         quiet_hours:night
  bass_cut        quiet_hours:night
  max_volume      quiet_hours:night
  play_cap        policy:default
  auto_idle_mute  policy:default
Rules, in the order in which they win:
  - builtin:emergency_override (emergency_override): no emergency override
  * quiet_hours:night (quiet_hours): inside its time 21:00-07:00 starting mon,tue,wed,thu,fri,sat,sun
  - builtin:door_open_spill (door_open_spill): the garage door is closed
  - weekday-evening (scheduled_scene): outside its time 18:00-21:00 starting mon,tue,wed,thu,fri
  - weekday-workshop (scheduled_scene): outside its time 08:00-18:00 starting mon,tue,wed,thu,fri
  - weekend-party (scheduled_scene): outside its time 13:00-20:00 starting sat,sun
  + policy:default (default_fallback): always applies
Checks:
  [PASS] SAFETY_BOUNDS_OK: All limiters, gains and play caps are within the hard bounds.
Read-only: nothing was changed on a device. Check any snippet before you load it.
exit 0
```

How to read it:

- **Limits** is what a caller has to respect. **Set by** names the window or rule behind each limit, so "why is it so quiet?" has an answer.
- In the list of rules, `*` won the scene, `+` matched and only tightens limits, and `-` did not match, with the reason.
- **Actions** are flags for the caller, not something that was done.

### Weekend shop with the door open

Saturday 14:00, `garage_party` is scheduled, and the garage door goes up. Bass leaves through an open door almost unhindered, so the policy
trades it away:

```sh
python3 -m garage_audio.scene_scheduler --preset weekend-shop-door-guard --at 2026-07-11T14:00:00 --door-open; echo "exit $?"
```

```text
Scene schedule: PASS (weekend-shop-door-guard)
  At         sat 2026-07-11T14:00:00
  Scene      background_ambient, from door-open-ambient (door_open_spill)
  Limits     limiter -5 dBFS, bass -6 dB, volume at most 45 %, play cap 240 min, idle mute 45 min
  Remaining  240 min of play time
  Actions    DOOR_OPEN_SPILL_GUARD
Set by:
  limiter         door-open-ambient, builtin:door_open_spill
  bass_cut        door-open-ambient, builtin:door_open_spill
  max_volume      door-open-ambient
  play_cap        policy:default
  auto_idle_mute  policy:default
Rules, in the order in which they win:
  - builtin:emergency_override (emergency_override): no emergency override
  - quiet_hours:night (quiet_hours): outside its time 21:00-08:00 starting mon,tue,wed,thu,fri,sat,sun
  * door-open-ambient (door_open_spill): all conditions hold
  + builtin:door_open_spill (door_open_spill): the garage door is open; adds limits and no scene
  + weekend-wrenching (scheduled_scene): all conditions hold
  + policy:default (default_fallback): always applies
Checks:
  [PASS] SAFETY_BOUNDS_OK: All limiters, gains and play caps are within the hard bounds.
Read-only: nothing was changed on a device. Check any snippet before you load it.
exit 0
```

Without `--door-open` the same moment gives `garage_party` at -2 dBFS and at most 70 %. The rule itself allows 80 %, but the default of
the policy is 70 %, and the strictest limit wins. If a rule seems to have no effect, look for a stricter default first.

How much bass your neighbor gets is a different question. The [open door advisor](open-door-advisor.md) estimates it, and
[neighbor noise and the open garage door](guides/neighbor-noise-and-open-door.md) shows how to measure your own door.

### Late-night wrenching

Half past midnight, one car on the stands, the door open for fresh air. Quiet hours ask for -8 dB of bass and the open door for -9 dB. The
result is **-9 dB, not -17 dB**: cuts are never added up. This time the answer is a CamillaDSP snippet:

```sh
python3 -m garage_audio.scene_scheduler --preset late-night-wrenching --at 2026-07-11T00:30:00 --door-open --emit-yaml; echo "exit $?"
```

```text
# Scene schedule override: cut-only, not applied. Merge it as the last steps of the output channels.
# policy: "late-night-wrenching"
# at: "2026-07-11T00:30:00"
# verdict: PASS
# scene_id: late_night
# rule_id: "quiet_hours:deep-night"
# volume_ceiling_pct: 25
# mute: false
# playback_allowed: true
# remaining_play_cap_min: 180.0
# actions: [DOOR_OPEN_SPILL_GUARD, QUIET_HOURS_ACTIVE]
filters:
  scene_bass_trim:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 100.0
      q: 0.7
      gain: -9.0
  scene_limiter:
    type: Limiter
    parameters:
      clip_limit: -9.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [scene_bass_trim, scene_limiter]
exit 0
```

### Several zones, and nobody listening

The patio guests have left and the Bluetooth stream has been silent for 12 minutes:

```sh
python3 -m garage_audio.scene_scheduler --preset multi-zone-auto-idle --at 2026-07-11T15:00:00 --source bluetooth --idle-min 12 | grep -E 'Scene |Limits|Remaining|Actions'
```

```text
Scene schedule: PASS (multi-zone-auto-idle)
  Scene      background_ambient, from patio-bluetooth (scheduled_scene)
  Limits     limiter -2 dBFS, bass 0 dB, volume at most 40 %, play cap 120 min, idle mute 10 min
  Remaining  120 min of play time; muted
  Actions    AUTO_IDLE_MUTE
```

`patio-bluetooth` mutes after 10 minutes. The turntable (`--source line_in`) falls under the policy default of 15 minutes and would still play. One
call judges one source; for two zones that play at once, call it twice. Keeping zones in step is the subject of [zone sync](zone-sync.md).

## How a decision is made

Two questions are answered separately. This is the most important idea on this page:

1. **Which scene?** One winner, by tier.
2. **Which limits?** The strictest value of *everything* that matches, whoever won.

### Who wins the scene

| Rank | Tier | Matches when | Sets the scene |
|---|---|---|---|
| 1 | `emergency_override` | The caller sets `emergency_override` | Your rule, or else `speech_podcast` |
| 2 | `quiet_hours` | The time is inside a quiet-hours window | The `scene_id` of the window, by default `late_night` |
| 3 | `door_open_spill` | The caller says that the door is open | Only if a rule of this tier exists |
| 4 | `scheduled_scene` | Time, days, source, door and noise of the rule all fit | The rule |
| 5 | `default_fallback` | Always | `default_scene_id`, or a rule of this tier |

Within a tier the lowest `priority` number wins (1 to 1000, default 100), then the id in alphabetical order. A `priority` never lifts a rule into
a higher tier. Two rules that can tie give the warning `PRIORITY_TIE`.

### Which limits apply

| Limit | Combined by | Taken from |
|---|---|---|
| Limiter | Lowest dBFS | Policy default, matching windows and rules, `door_open_limiter_dbfs` |
| Bass cut | Deepest cut, never the sum | Matching windows and rules, `door_open_bass_cut_db` |
| Bass shelf frequency | Highest of all that cut | Matching rules; 100 Hz for windows and the door |
| Volume ceiling | Lowest percentage | Policy default, matching windows and rules |
| Play cap | Shortest | Policy default, matching rules |
| Idle mute | Shortest | Policy default, matching rules |

So **no rule can loosen anything**. An emergency override at 22:00 brings clear voices, still with the limiter, the bass cut and the volume ceiling
of the night. If an announcement must be loud, use a separate alarm. A music system under a quiet-hours policy is the wrong tool.

### Bounds that no policy can move

| Bound | Value | If the policy breaks it |
|---|---|---|
| Limiter | -12.0 to -0.1 dBFS | FAIL; the decision uses the nearest allowed value |
| Every gain | At most 0 dB | FAIL; a boost is ignored. `assert_cut_only()` checks each decision and patch |
| Play cap | 1 to 240 minutes | FAIL; the decision uses the nearest allowed value. At the cap: `AUTO_STOP_PLAY_CAP` and `playback_allowed: false` |
| Idle mute | 1 to 1440 minutes, or off | Refused. At the limit: `AUTO_IDLE_MUTE` and `muted: true` |

A FAIL still reports limits inside the bounds, so that a caller who ignores the verdict is not handed a boost. Treat it as "do not use this policy".
The [safety invariants](guides/safety-invariants.md) list the limits that the live system enforces by itself.

### Nights belong to the day on which they start

A window whose end is before its start runs past midnight, and `days` names the day on which it **starts**. The start is included, the end is not.
For 21:00-07:00 with `"days": ["fri"]`:

| Moment | Quiet? | Why |
|---|---|---|
| Friday 03:00 | No | That night started on Thursday |
| Friday 20:59 | No | One minute early |
| Friday 21:00 | Yes | The start is included |
| Saturday 06:59 | Yes | Still the night of Friday |
| Saturday 07:00 | No | The end is not included |

For quiet school nights use `sun` to `thu`, not `weekday`: Sunday night is the one before Monday morning.

### Time zones and clock changes

- With `"timezone": "local"` the clock time counts as written, **also if the timestamp has an offset**. `22:30-04:00` is 22:30. Nothing depends on
  the zone of the host, except "now" when you leave out `--at`.
- With a zone name (`America/New_York`), `UTC` or an offset (`-04:00`), a timestamp with an offset is converted first. Use this if the caller
  sends UTC, as containers often do.
- Windows follow the wall clock. When daylight saving time changes, the quiet night is an hour shorter or longer, and 07:00 stays 07:00.
- Simulations count clock minutes and ignore that change.
- `--at` needs a date **and** a time. `2026-07-11-04:00`, a date with an offset, is refused and not read as four in the morning.

## See the whole day first

`--simulate 24h` and `--simulate 7d` evaluate every minute at which something opens or closes, so a one-minute window is not missed. Saturday, from
midnight to midnight:

```sh
python3 -m garage_audio.scene_scheduler --preset suburban-quiet-hours --simulate 24h --at 2026-07-11T00:00:00; echo "exit $?"
```

```text
Scene schedule simulation: PASS (suburban-quiet-hours)
  24h from 2026-07-11T00:00:00: 4 transitions, quiet hours 600 min, only the default 420 min
Timeline:
  sat 00:00    420 min  late_night (quiet_hours:night): limiter -6 dBFS, bass -6 dB, volume at most 35 %, play cap 240 min, idle mute 30 min
  sat 07:00    360 min  reference (policy:default): limiter -1.5 dBFS, bass 0 dB, volume at most 70 %, play cap 240 min, idle mute 30 min
  sat 13:00    420 min  garage_party (weekend-party): limiter -2 dBFS, bass 0 dB, volume at most 70 %, play cap 240 min, idle mute 30 min
  sat 20:00     60 min  reference (policy:default): limiter -1.5 dBFS, bass 0 dB, volume at most 70 %, play cap 240 min, idle mute 30 min
  sat 21:00    180 min  late_night (quiet_hours:night): limiter -6 dBFS, bass -6 dB, volume at most 35 %, play cap 240 min, idle mute 30 min
Checks:
  [PASS] SAFETY_BOUNDS_OK: All limiters, gains and play caps are within the hard bounds.
  [PASS] COVERAGE_GAPS: Only the default scene reference applies for 420 of 1440 min, in 2 parts. This is for information.
Read-only: nothing was changed on a device. Check any snippet before you load it.
exit 0
```

What a simulation looks for:

| Code | Severity | Meaning |
|---|---|---|
| `QUIET_HOURS_LEAK` | FAIL | A loud scene wins during quiet hours |
| `QUIET_HOURS_LIMITER_LEAK` | FAIL | The limiter ends up above that of the window, because the window asks for less than -12 dBFS |
| `FLAPPING` | WARN | More than 4 transitions within an hour |
| `RAPID_ALTERNATION` | WARN | Another scene is interrupted for less than 10 minutes |
| `COVERAGE_GAPS` | PASS | How long only the default applies; for information |

Loud means `garage_party`, or a scene of your own with a volume ceiling of 80 % or more. The tool does not know how loud your scene really is.

Without `--at` a simulation starts on Monday 2026-01-05 at 00:00, so results can be compared. Signals such as `--door-open` hold for the whole
simulation: run it twice, with the door closed and open.

### What a bad policy looks like

"But it is a party" is the classic mistake: a loud scene in the emergency tier, with a bass boost on top.

```sh
python3 -m garage_audio.scene_scheduler --preset fail-quiet-hours-bypass --at 2026-07-11T22:30:00 --emergency-override | grep -E 'Scene |Limits|FAIL'; echo "exit ${PIPESTATUS[0]}"
```

```text
Scene schedule: FAIL (fail-quiet-hours-bypass)
  Scene      garage_party, from party-override (emergency_override)
  Limits     limiter -6 dBFS, bass -6 dB, volume at most 35 %, play cap 240 min, idle mute off
  [FAIL] LIMITER_OUT_OF_BOUNDS: party-override: a limiter ceiling of 0 dBFS is outside -12 to -0.1 dBFS.
  [FAIL] POSITIVE_GAIN: party-override: a bass gain of +3 dB is a boost.
  [FAIL] QUIET_HOURS_BYPASS: party-override: the loud scene garage_party has the tier emergency_override and so competes with the quiet hours.
  [FAIL] QUIET_HOURS_LEAK: party-override: the loud scene garage_party wins during quiet_hours:night.
exit 1
```

The scene leaks, and the exit status says so. The limits hold nevertheless: -6 dBFS, -6 dB of bass, 35 %.

## Make it yours

Fields that you leave out get their default. This is a complete policy for a garage with quiet school nights:

```sh
POLICY="${TMPDIR:-/tmp}/my-garage.json"
cat > "$POLICY" <<'JSON'
{
  "schema": 1,
  "name": "my-garage",
  "default_limiter_dbfs": -2.0,
  "auto_idle_mute_min": 30,
  "door_open_bass_cut_db": -5.0,
  "door_open_limiter_dbfs": -7.0,
  "quiet_hours": [
    {"name": "school-night", "start_hhmm": "21:00", "end_hhmm": "07:00", "days": ["sun", "mon", "tue", "wed", "thu"],
     "limiter_dbfs": -6.0, "bass_cut_db": -6.0, "max_volume_pct": 30},
    {"name": "weekend-night", "start_hhmm": "22:30", "end_hhmm": "08:00", "days": ["fri", "sat"]}
  ],
  "rules": [
    {"id": "saturday-party", "name": "Saturday party", "priority_tier": "scheduled_scene", "scene_id": "garage_party",
     "start_hhmm": "15:00", "end_hhmm": "21:00", "days": ["sat"], "limiter_dbfs": -3.0}
  ]
}
JSON
```

Check it, and save the full form with every default written out:

```sh
python3 -m garage_audio.scene_scheduler --policy "$POLICY" --at 2026-07-12T21:15:00 --door-open --save-policy "${POLICY%.json}-full.json"; echo "exit $?"
```

```text
Scene schedule: PASS (my-garage)
  At         sun 2026-07-12T21:15:00
  Scene      late_night, from quiet_hours:school-night (quiet_hours)
  Limits     limiter -7 dBFS, bass -6 dB, volume at most 30 %, play cap 240 min, idle mute 30 min
  Remaining  240 min of play time
  Actions    DOOR_OPEN_SPILL_GUARD, QUIET_HOURS_ACTIVE
Set by:
  limiter         builtin:door_open_spill
  bass_cut        quiet_hours:school-night
  max_volume      quiet_hours:school-night
  play_cap        policy:default
  auto_idle_mute  policy:default
Rules, in the order in which they win:
  - builtin:emergency_override (emergency_override): no emergency override
  * quiet_hours:school-night (quiet_hours): inside its time 21:00-07:00 starting mon,tue,wed,thu,sun
  - quiet_hours:weekend-night (quiet_hours): outside its time 22:30-08:00 starting fri,sat
  + builtin:door_open_spill (door_open_spill): the garage door is open; adds limits and no scene
  - saturday-party (scheduled_scene): outside its time 15:00-21:00 starting sat
  + policy:default (default_fallback): always applies
Checks:
  [PASS] SAFETY_BOUNDS_OK: All limiters, gains and play caps are within the hard bounds.
Read-only: nothing was changed on a device. Check any snippet before you load it.
exit 0
```

Sunday 21:15 is a school night, and the open door tightens the limiter further than the window does. The saved file loads again to the same policy.
It is private (mode 0600), and it is replaced as a whole or not at all.

The loader is strict on purpose. Unknown or repeated fields, NaN, files above 256 KiB and JSON nested deeper than 16 levels are refused with
exit status 2 and one line on stderr:

```sh
DEEP="${TMPDIR:-/tmp}/deep.json"
printf '[%.0s' {1..5000} > "$DEEP"
python3 -m garage_audio.scene_scheduler --policy "$DEEP"; echo "exit $?"
```

```text
error: policy: is nested deeper than 16 levels
exit 2
```

So is a wrong argument:

```sh
python3 -m garage_audio.scene_scheduler --preset suburban-quiet-hours --at 2026-07-11-04:00; echo "exit $?"
```

```text
error: at: must be an ISO 8601 date and time such as 2026-07-11T22:30:00, not '2026-07-11-04:00'
exit 2
```

### Fields of a rule

| Field | Meaning |
|---|---|
| `id`, `name`, `priority_tier`, `scene_id` | Required. `scene_id` is not looked up, so check the spelling |
| `priority` | 1 to 1000, lowest first |
| `start_hhmm`, `end_hhmm`, `days` | Both times or none. Days: `mon` to `sun`, `weekday`, `weekend`, `daily` |
| `sources` | For example `["spotify", "line_in"]`; the names are those of [source routing](source-routing.md#sources) |
| `require_door_open`, `min_ambient_db`, `max_ambient_db` | Conditions. A rule with a noise condition does not match while the noise is unknown |
| `limiter_dbfs`, `bass_cut_db`, `bass_shelf_hz`, `max_volume_pct`, `play_cap_min`, `auto_idle_mute_min` | Limits; each can only tighten |
| `enabled` | `false` switches the rule off. Its bounds are still checked |

A quiet-hours window has `name`, `start_hhmm`, `end_hhmm`, `days`, `limiter_dbfs`, `bass_cut_db`, `max_volume_pct` and `scene_id`.

## For agents and routines

| Exit status | Meaning | What a routine should do |
|---|---|---|
| 0 | PASS or WARN | Use the decision; show the warnings to a person |
| 1 | FAIL | Do not act on it. Report the findings |
| 2 | Wrong arguments or an unreadable policy | Do not act on it. Report the line on stderr |

The status is the same if the reader of the output stops early, as with `| head`. For machines add `--json`. It has the decision, `bound_sources`, all
findings and always `"applied": false`. With `--emit-yaml` it also has the snippet, as `camilladsp_yaml`. A useful prompt for an agent:

> Simulate my policy for 7 days, once with the door closed and once open. List every finding that is not PASS, name the rule behind it, and
> propose the smallest change. Do not apply anything.

From Python, with signals from your own sensors:

```python
from garage_audio.scene_scheduler import ContextSignals, evaluate_policy, get_preset

signals = ContextSignals(garage_door_open=True, active_source='spotify', session_elapsed_min=200)
decision = evaluate_policy(get_preset('suburban-quiet-hours'), '2026-07-11T15:00:00', signals)
limits = decision.safety_envelope
print(decision.verdict, decision.winning_scene_id, decision.actions)
print(limits.effective_limiter_dbfs, limits.effective_bass_cut_db, limits.effective_max_volume_pct)
print(limits.remaining_play_cap_min, limits.playback_allowed, decision.bound_sources['limiter'])
```

```text
PASS garage_party ('DOOR_OPEN_SPILL_GUARD',)
-3.0 -4.0 70
40.0 True ['builtin:door_open_spill']
```

### From a decision to the speakers

The scheduler decides, and **your bridge acts**. The audio worker of this project builds its CamillaDSP configuration itself and accepts none from a
client, so the snippet cannot be sent to it. Map the decision to the tools that exist:

| In the decision | With the worker of this project | With a CamillaDSP of your own |
|---|---|---|
| `playback_allowed: false` | `playback_stop` | Stop the player |
| `muted: true` | `playback_pause` | `scene_mute` in the snippet |
| `effective_max_volume_pct` | `audio_volume_set`, only to **lower** a higher volume | The volume of your player; it is a comment in the snippet |
| `winning_scene_id` | `scene_preview`, then `scene_apply` | Your own configuration for the scene |
| Bass cut | A scene or EQ of your own. EQ gains there end at -12 dB | `scene_bass_trim` in the snippet |
| Limiter | No agent tool changes it. The worker keeps its own, whatever the policy says | `scene_limiter` in the snippet |

- **Apply a scene only when it changes.** `scene_apply` can stop the music, so do not call it every minute.
- **A ceiling is not a target.** Never raise the volume to it, also not when quiet hours end.
- **A scene brings its own EQ and ceiling.** `late_night` already cuts bass, and a snippet cuts in addition. The scheduler does not see that.
- **If a sensor fails, assume the noisy case**: door open. A signal that is left out counts as a closed door, no idle time and a new session.

For a CamillaDSP of your own, merge the snippet as the last steps of the output channels and adjust `channels`, which are `[0, 1]`. Then check the
**merged** configuration with the [DSP linter](dsp-linter.md) before you load it. The snippet has only a low shelf, a mute if needed, and the limiter
at the end. It knows nothing about your crossover or tweeter protection, so never let it replace them.

If you only need a volume ceiling and a scene at night, [quiet hours and the stored sleep timer](playback-schedules.md) are already connected to the player.
[Scenes and automation recipes](guides/scenes-and-automation-recipes.md#automation-patterns) shows how to call things regularly.

## Engine limits

What it does:

- It evaluates a policy offline and deterministically, explains every decision, and simulates 24 hours or 7 days.
- It refuses malformed input, and keeps every reported limit inside the hard bounds.

What it does not do:

- **It does not act.** It opens no ALSA device and no CamillaDSP socket, starts and stops nothing and runs no timer. Without a caller, nothing happens.
- **It senses nothing.** Door switch, noise level, source, idle time and session length come from the caller as `ContextSignals`. A wrong signal gives
  a wrong decision with a PASS.
- **It has no memory.** It does not know the last decision, so it cannot smooth a door that opens and closes every minute. Debounce that in the bridge.
- **It does not enforce the play cap.** It compares the session length that you report. The audio worker has its own 4-hour cap, which counts by itself.
- **It does not measure or predict loudness.** dBFS and percent are not dBA. -6 dBFS into a big amplifier can still wake a neighbor. Measure at the
  property line, and look up your local rules; no preset knows them.
- **It does not check that a scene exists**, or what is inside it.
- **A simulation is not a recording of the future.** Signals stay constant, sessions do not grow, and clock changes are ignored.
- **It has been tested in software only.** No preset has been confirmed on real speakers or with a real neighbor.

## Check it yourself

```sh
python3 -m unittest tests/scene_scheduler.py
```

The tests compare the windows with a walk through real dates, and the simulations of all presets with an evaluation of every minute. Is your garage not among the
presets? Send the policy that works for you, without names or addresses: [contributing](../CONTRIBUTING.md) says how.
