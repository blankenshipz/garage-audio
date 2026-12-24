# Source-aware routing rules

A routing rule says which listening scene, volume limits, play time and level cut suit a source at a time of the
week: "Spotify after 22:00: the Late Night scene, at most 35%, 90 minutes". The rules are data in one private file,
`source-routing.json` in the state directory. The code is in `garage_audio/source_routing.py` (standard
library only).

What it does not do:

- **It changes stored rules only.** No command plays sound, sets a volume, applies a scene or changes the sound
  configuration in use.
- **Nothing applies the rules yet.** `evaluate` says what a rule leads to; acting on that is a separate step with its
  own checks. A stored volume limit does not limit a speaker by itself.
- **It does not detect the source.** You name the source; nothing looks at what is playing.

## Quick start

```sh
garage-audio routing templates
garage-audio routing add --template late-night-spotify --state-dir ./state
garage-audio routing conflicts --state-dir ./state
garage-audio routing simulate --day fri --state-dir ./state                         # writes nothing
garage-audio routing evaluate --source spotify --time 23:30 --day fri --state-dir ./state
```

## Sources

| Source | Meaning |
|---|---|
| `spotify` | Spotify |
| `airplay` | AirPlay |
| `music_assistant` | Music Assistant |
| `line_in` | The analog line input |
| `optical` | The optical input |
| `bluetooth` | Bluetooth |
| `any` | In a rule: every source |

These are names for rules, not a promise that an installation has the input. Evaluating a specific source uses its
own rules and those for `any`. Evaluating `any` uses only the rules for `any`.

## A rule

```json
{
  "id": "quiet-hours",
  "name": "Quiet hours",
  "enabled": true,
  "priority": 30,
  "source": "any",
  "window": {"start_hhmm": "21:00", "end_hhmm": "08:00", "days": ["fri", "sat"]},
  "actions": {"max_volume_pct": 25, "notes": "Weekend nights"}
}
```

| Field | Value | Default |
|---|---|---|
| `id` | 1 to 64 lower-case letters, digits, `_` or `-`, starting with a letter or digit | Required |
| `name` | 1 to 120 characters, not blank | Required |
| `enabled` | `true` or `false` | `true` |
| `priority` | A whole number from 1 to 1000; the lowest wins | 100 |
| `source` | One of the [sources](#sources) | Required |
| `window` | A [time window](#time-windows), or `null` | `null`: the rule always applies |
| `actions` | An object with at least one of the actions below | Required |

| Action | Value |
|---|---|
| `scene_id` | Id of a [listening scene](listening-scenes.md), at most 40 characters |
| `max_volume_pct` | Volume limit, a whole number from 1 to 100 |
| `default_volume_pct` | Volume to start with, a whole number from 1 to 100, not above `max_volume_pct` |
| `max_play_minutes` | Play time, a whole number from 1 to 240 |
| `cut_only_trim_db` | Level cut, a number from -24.0 to 0.0 dB |
| `notes` | 1 to 240 characters, not blank |

An action that is `null` counts as left out. Other fields are refused. A scene that does not exist gives an
`unknown_scene` warning, not a refusal: you can create or import it later.

### Priority

Matching rules are ordered by `priority`, lowest number first. The same number is decided by `id`, ascending. The
first rule wins. A specific source does not go before `any`: only the number counts, so give general rules
a higher one.

### Time windows

- `start_hhmm` is included and `end_hhmm` is not: 08:00-18:00 ends with the minute 17:59. Both are required, as
  `HH:MM` from 00:00 to 23:59, and they must differ.
- **Overnight:** an end before the start means the next day. 22:00-07:00 covers 22:00-23:59 and 00:00-06:59.
- `days` holds `mon`, `tue`, `wed`, `thu`, `fri`, `sat` or `sun`: the days on which the window *starts*. With
  `["fri"]`, 22:00-07:00 covers Friday night up to Saturday 06:59, but not the early hours of Friday. Without `days`,
  or with `null`, it starts every day.
- Times are local time. The default for `evaluate` is the clock and day of the computer that runs it.

## Safety limits

A rule that breaks a limit is refused as a whole; nothing is corrected.

| Limit | Value |
|---|---|
| Play time | 1 to 240 minutes, the 4-hour play cap of the device worker |
| Level trim | -24.0 to 0.0 dB: a rule can cut, never boost |
| Volume limit and default volume | 1 to 100, and the default is not above the limit |
| Rules in the store | 32 |

A limit that is left out is not set: a rule without `max_volume_pct` limits no volume.

**The strictest limit wins.** When several rules match, the first one gives the scene, default volume and notes. For
`max_volume_pct`, `max_play_minutes` and `cut_only_trim_db`, the lowest value of *all* matching rules applies, also
if the winner does not set that limit. A default volume above the resulting limit is lowered to it. Each change is
listed in `safety_clamps`. `--no-merge-safety-caps` shows the winning rule alone, for comparison.

Limits inside a scene are not part of this. The scene `background_ambient`, for example, has its own lower volume
ceiling, which `evaluate` does not show.

### Private values

Rules should be safe to share, so `id`, `name`, `scene_id` and `notes` are refused if they contain something that
looks host-specific or secret: IP and MAC addresses, file and `/dev` paths, ALSA devices, e-mail addresses, tailnet
names, names such as those ending in `.local`, tokens, keys and long random text. The message names the kind, never
the value. A plain word is not recognised as a host name, so do not name a rule after a machine.

## Templates

Each template is a complete rule. Its id is also the id of the saved rule, unless you give another with `--id`.

| Template | Priority | Source | Window | Scene | Default / limit | Play time | Cut |
|---|---|---|---|---|---|---|---|
| `late-night-spotify` | 20 | `spotify` | 22:00-07:00, every day | `late_night` | 20% / 35% | 90 min | -6 dB |
| `tv-speech-clarity` | 40 | `optical` | Always | `speech_podcast` | 35% / 60% | 240 min | -3 dB |
| `vinyl-reference` | 50 | `line_in` | Always | `reference` | 40% / 70% | 180 min | Not set |
| `daytime-workshop` | 100 | `any` | 08:00-18:00, Monday to Friday | `background_ambient` | 30% / 55% | 240 min | Not set |

Other options change the template before it is saved:

```sh
garage-audio routing add --template late-night-spotify --id later-spotify \
  --window-start 23:00 --max-volume 30 --state-dir ./state
```

An option cannot remove a window or an action of a template. For that, save the whole rule with `--file`.

## Commands

`garage-audio routing ACTION`:

| Action | What it does | Writes |
|---|---|---|
| `list` | Shows the rules in the order in which they are tried | Nothing |
| `templates` | Shows the built-in templates | Nothing |
| `add`, or its alias `upsert` | Saves a rule. One with the same id is **replaced as a whole** | The rule file |
| `remove ID` | Deletes a rule | The rule file |
| `enable ID` | Uses a rule again | The rule file |
| `disable ID` | Keeps a rule but does not use it | The rule file |
| `evaluate --source SOURCE` | Shows which rule applies, and with what limits | Nothing |
| `conflicts` | Finds rules that tie or can never win | Nothing |
| `simulate` | Shows the result for several sources and times of one day | Nothing |

Options go after the action. Every action accepts `--json`, which prints the result as JSON, also for a refusal
(but not for a usage error). Every action except `templates` accepts `--state-dir DIR`, the directory with the
rules. The default is `GARAGE_DASHBOARD_DATA_DIR`, otherwise `./state`.

### Options of `add`

| Option | Field |
|---|---|
| `--file PATH` | A JSON file with one whole rule, at most 256 KiB. Not with `--template` or an option below |
| `--template ID` | Start from a built-in template |
| `--id ID`, `--name NAME`, `--source SOURCE` | The same fields. Required without `--file` or `--template` |
| `--priority N` | `priority` |
| `--disabled` | `enabled: false`: save the rule without using it |
| `--window-start HH:MM`, `--window-end HH:MM` | `window.start_hhmm`, `window.end_hhmm` |
| `--days DAYS` | `window.days`, separated by commas: `fri,sat` |
| `--scene ID` | `actions.scene_id` |
| `--max-volume PCT`, `--default-volume PCT` | `actions.max_volume_pct`, `actions.default_volume_pct` |
| `--max-play-minutes MIN` | `actions.max_play_minutes` |
| `--cut-only-trim-db DB` | `actions.cut_only_trim_db` |
| `--notes TEXT` | `actions.notes` |

```sh
garage-audio routing add --id quiet-hours --name "Quiet hours" --source any --priority 30 \
  --window-start 21:00 --window-end 08:00 --days fri,sat --max-volume 25 --state-dir ./state
garage-audio routing upsert --file ./rule.json --state-dir ./state
garage-audio routing disable quiet-hours --state-dir ./state
garage-audio routing enable quiet-hours --state-dir ./state
garage-audio routing remove quiet-hours --state-dir ./state
```

### Options of `evaluate` and `simulate`

| Option | Action | Default |
|---|---|---|
| `--source SOURCE` | `evaluate` | Required |
| `--time HH:MM` | `evaluate` | Now |
| `--sources LIST` | `simulate` | Every source except `any` |
| `--times LIST` | `simulate` | `08:00,13:00,19:00,23:00` |
| `--day DAY` | Both | Today |
| `--no-merge-safety-caps` | Both | Off: the strictest limits are merged |

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | Success. Conflicts, warnings and "no rule matches" are a success too |
| 1 | A rule, a value, a file or the state directory is refused, or a rule or template is not found |
| 2 | Usage error: an unknown or missing option, a value that is not a number, or `--file` with other rule options |

## Evaluation

The same rules, source, time and day always give the same answer. With `late-night-spotify` and `quiet-hours` stored:

```console
$ garage-audio routing evaluate --source spotify --time 23:30 --day fri --state-dir ./state
Rule late-night-spotify (priority 20) applies to spotify on fri at 23:30, first of 2 matching rules. max_volume_pct is 25 instead of 35 because of quiet-hours.
  scene late_night, volume 20%, at most 25%, 90 min, -6 dB
```

With `--json`, the result has `matched_rules` in order, `winning_rule` as stored, `effective_actions` after merging,
`safety_clamps` and `explanation`, next to the `source`, `at_time`, `day` and `merge_safety_caps` that were used.
Without a matching rule, `winning_rule` is `null` and `effective_actions` is empty. That means "no rule", not
"no limit": the other limits of the installation still apply.

## Conflicts

`conflicts` compares the enabled rules in pairs. Two rules can conflict if their windows overlap and they have the
same source or one of them is for `any`.

| Kind | Meaning | Severity |
|---|---|---|
| `priority_tie` | Both have the same priority, so only the id decides | `warning`, or `info` if their actions are the same |
| `shadowed_rule` | The second rule never wins: the first always applies when it does | `warning` |

A shadowed rule still adds its limits when they are merged. Each conflict has a `summary` and a `recommendation`.
An overlap with different priorities in which both rules can win is normal and is not reported. Neither is a rule
that is shadowed only by several others together; `simulate` can show that one.

## Dry run

`simulate` evaluates every source at every time of one day. With `late-night-spotify`, `quiet-hours` and
`daytime-workshop` stored:

```console
$ garage-audio routing simulate --day fri --sources spotify,airplay --times 08:00,23:00 --state-dir ./state
Dry run for fri. Nothing was changed.
  spotify         08:00  daytime-workshop: scene background_ambient, volume 30%, at most 55%, 240 min
  spotify         23:00  late-night-spotify: scene late_night, volume 20%, at most 25%, 90 min, -6 dB (limited by other rules)
  airplay         08:00  daytime-workshop: scene background_ambient, volume 30%, at most 55%, 240 min
  airplay         23:00  quiet-hours: at most 25%
```

With `--json`, `matrix` has one entry for each line: `source`, `time`, `winning_rule_id`, `winning_rule_name`, the
effective actions without the notes, and `safety_clamps`. It shows only the times you ask for: include the minutes
just before and at the edge of a window.

## Storage

- `source-routing.json` is a private file (mode 600) with `schema` (1) and `rules`, at most 256 KiB.
- **Changes are atomic.** The new file is written and synced under a temporary name, then renamed. A lock keeps other
  writers out; one that waits for about two seconds gets `state_busy`.
- A missing state directory is created by `add` with mode 700. The mode of an existing one is not changed. It must
  not be a symbolic link.
- **A file that is not valid is never overwritten.** Every action that needs it answers `rules_unreadable` until you
  repair it or move it away. Every rule is checked again each time the file is read.
- There is no backup or undo. `remove --json` prints the deleted rule in `removed`; that object can be saved again with
  `add --file`.
  Rules are not in [profile bundles](profile-bundles.md).

## Refusals

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`. Otherwise the message and the code go to
standard error.

| Code | Meaning |
|---|---|
| `invalid_rule` | A field or value is not allowed, also a source, time or day of `evaluate` and `simulate` |
| `rule_not_found` | There is no rule or template with this id |
| `rule_limit` | There are already 32 rules. Replacing one is still possible |
| `file_unreadable` | The file of `--file` cannot be opened, is too large or is not valid JSON |
| `rules_unreadable` | The rule file is damaged, not valid or not private; it was left as it is |
| `state_busy` | Another program is using the state directory; nothing was changed. Try again |
| `storage_failed` | The state directory cannot be used |

## For agents

1. Run `list --json` before `add`: a rule with the same id is replaced without a question.
2. Show the user the rule, save it, then run `conflicts --json` and `simulate --json` and report what changed.
3. Use `effective_actions`, not the actions of `winning_rule`: only the first has the strictest limits.
4. If a rule is refused, report the message. Do not widen a limit or reword a private value to get it accepted.
5. Applying a scene or setting a volume is a separate step with its own permission.

Where agents reach the rules:

- **Dashboard operations** `routing.*` ([contract](../API_CONTRACT.md#source-routing-operations)), with an operator
  session or through the MCP tool `garage_operation`. They use the rules in the dashboard's state directory.
- **Ops MCP server:** `routing_rules_list`, `routing_rule_save`, `routing_rule_delete` and `routing_simulate`, on the
  rules in that server's own state directory ([details](guides/mcp.md#source-routing-fleet-sync-and-audit-reports)).
- The on-platform agent has no tool for them.
