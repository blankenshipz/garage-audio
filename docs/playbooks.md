# Safety-bounded agent playbooks

A playbook is a step plan for an agent: which tools to use, in which order, with which arguments, and how to undo each
step. "Late-night taming" reads the volume, previews and applies a scene, caps the volume and sets a sleep timer. You
choose the parameters; the limits that protect speakers are fixed.

- **For any installation.** A playbook names tools, not hosts, addresses or devices.
- **For agents that act directly.** A brief has exact arguments, so an agent that may use the tools can follow it
  step by step. Every value in it is already within the [hard limits](#hard-limits), including the 4-hour play cap.
- **Data, not code.** Rendering a playbook runs no step, plays nothing and changes no setting. Each tool still applies
  its own limits and permissions when the agent calls it.

The code is in `garage_audio/playbooks.py` (standard library only).

## Quick start

```sh
garage-audio playbook list
garage-audio playbook show late-night-taming
garage-audio playbook render late-night-taming --param volume_pct=15 --param sleep_minutes=45
```

The last command prints a brief in Markdown. [Give it to an agent](#giving-a-brief-to-an-agent).

## Built-in playbooks

| Id | Category | Purpose | Parameters (default) |
|---|---|---|---|
| `first-time-room-setup` | `setup` | Measure the room, pin that as the reference and prepare a first cut-only correction | `measurement_level_dbfs` (-30), `reference_label`, `profile_name`, `snapshot_name` |
| `late-night-taming` | `listening` | Less bass, a low volume and an optional sleep timer | `volume_pct` (20, at most 40), `sleep_minutes` (60; 0 for no timer) |
| `subwoofer-integration-check` | `acoustics` | Find out whether the subwoofer is too loud or badly joined to the mains | `measurement_level_dbfs` (-30), `sub_trim_db` (-3), `check_label` |
| `party-safe-prep` | `safety` | Verify the protection, save a way back, set a volume ceiling and an end time | `max_volume_pct` (80), `play_minutes` (240), `snapshot_name` |
| `drift-recovery-audit` | `maintenance` | Find out whether the room or the system moved away from its reference. Only reads | `max_band_shift_db` (3), `include_logs` (true) |
| `multi-room-bundle-rollout` | `fleet` | Export a [profile bundle](profile-bundles.md), verify it, show the plan, then import it | `bundle_name`, `bundle_file`, `import_mode` (`merge` or `replace`) |

Every parameter has a default. `playbook show ID` lists all of them with their ranges. Built-in playbooks cannot be
changed or deleted; to adapt one, [save your version](#your-own-playbooks) under another id.

## Hard limits

These are checked when a playbook is validated, saved or read from the store, and again when it is rendered, on the
parameters and on the filled-in arguments. A value outside them is refused, never corrected. A playbook can be
stricter, not looser.

| Limit | Value |
|---|---|
| Duration, sleep timer, play time | 1 to 240 minutes, the 4-hour play cap; 0 cancels a timer |
| Volume and volume ceilings | 1 to 100 |
| EQ, shelf and trim gain | At most 0 dB: cut, never boost |
| Limiter and protection | On. Switching off or bypassing is refused; a limiter level is -12 to -0.1 dBFS |
| Tweeter high-pass | At least 800 Hz. A high-pass named for the mains, woofer or subwoofer is exempt |
| Measurement signals | At most -12 dBFS |
| Speaker identification tones | At most -20 dBFS |

A limit is found by the *name* of a field, such as `sleep_minutes`, `gain_db` or `limiter_enabled`, also inside nested
objects. Use clear names: a value called `x` has no limit of its own until it fills an argument that has one. A
high-pass that does not say which driver it is for counts as a tweeter's.

Also refused, in a playbook and in parameter values:

- **Values that belong to one host:** IPv4 and IPv6 addresses, `.local`, `.lan` and `.ts.net` names, device paths and
  other absolute paths.
- **Secrets:** API keys, access tokens, passwords, private keys, and fields named for them. The message does not repeat
  the value.
- **A tool that writes in a step marked `read`.**

This finds common forms, not every possible one. Read a playbook from someone else before you use it.

## Your own playbooks

Save this as `quiet-reading.json`:

```json
{
  "id": "quiet-reading",
  "name": "Quiet reading",
  "description": "A low volume that ends by itself.",
  "category": "listening",
  "parameters": {
    "volume_pct": {"type": "int", "description": "Volume in percent", "default": 15, "min": 1, "max": 30},
    "minutes": {"type": "int", "description": "Stop after this many minutes", "default": 90, "min": 1, "max": 240}
  },
  "required_capabilities": ["audio_volume_get", "audio_volume_set", "playback_sleep_timer_set"],
  "safety_invariants": ["Only lower the volume."],
  "steps": [
    {
      "step_id": "read-volume",
      "title": "Note the present volume",
      "tool": "audio_volume_get",
      "mode": "read",
      "args_template": {},
      "rollback_hint": ""
    },
    {
      "step_id": "lower-volume",
      "title": "Set the volume; skip this step if it is already lower",
      "tool": "audio_volume_set",
      "mode": "write",
      "args_template": {"level": "{{volume_pct}}"},
      "rollback_hint": "audio_volume_set with the volume from read-volume, only if the user asks."
    },
    {
      "step_id": "set-timer",
      "title": "Set the sleep timer",
      "tool": "playback_sleep_timer_set",
      "mode": "write",
      "args_template": {"minutes": "{{minutes}}"},
      "rollback_hint": "playback_sleep_timer_set with 0 minutes."
    }
  ]
}
```

```sh
garage-audio playbook validate quiet-reading.json                      # writes nothing
garage-audio playbook save quiet-reading.json --state-dir ./state
garage-audio playbook render quiet-reading --param minutes=30 --state-dir ./state
garage-audio playbook delete quiet-reading --state-dir ./state
```

### Fields

All fields are required except `builtin`, and other fields are refused. A playbook is at most 64 KiB.

| Field | Value |
|---|---|
| `id` | 3 to 64 lower-case letters, digits or `-`, starting with a letter and not ending with `-` |
| `name`, `description` | At most 120 and 600 characters, not blank |
| `category` | `setup`, `listening`, `acoustics`, `safety`, `maintenance` or `fleet` |
| `builtin` | Always stored as `false` |
| `parameters` | An object with at most 32 [parameters](#parameters) by name; may be empty |
| `required_capabilities` | The tools the agent needs. A tool of a step that is missing here gives a warning |
| `safety_invariants` | Rules for the agent, added to the hard limits in the brief |
| `steps` | 1 to 32 steps |

Each step has all six fields: `step_id` (unique), `title`, `tool`, `mode` (`read` or `write`), `args_template` (an object)
and `rollback_hint`. An unknown tool, or a step that writes without a `rollback_hint`, gives a warning, not a refusal.

### Parameters

| Field | Value |
|---|---|
| `type` | `int`, `float`, `str`, `bool` or `enum` |
| `description` | Required |
| `default` | Required, unless `required` is `true` |
| `required` | `true` if the user must give a value |
| `min`, `max` | For `int` and `float` |
| `enum` (or `choices`) | For `enum`: the list of allowed texts or numbers |

### Placeholders

`{{name}}` or `{name}` in `args_template` stands for a declared parameter. If it is the whole value, a number or a
boolean keeps its type: `"{{minutes}}"` becomes `90`. Inside a longer text it becomes text.

There are no expressions, attributes or indexes: `{{a.b}}`, `{{a[0]}}`, unknown names and stray braces are refused. A
parameter value is never expanded again. In text values, line breaks and control or invisible characters become
spaces, and braces are refused.

For a value that only an earlier step can supply, write a hint in angle brackets, such as `<id from save-backup>`. The
agent fills it in, so the limits above cannot be checked for it here.

### Storage

- Custom playbooks are in `playbooks.json` in the state directory, a private file (mode 600), at most 32.
- **Changes are atomic**: the new file is written under a temporary name, then renamed. A lock keeps other writers out.
- Saving a custom playbook with an id that exists replaces it, also when there are already 32.
- An entry that is not valid, or that has the id of a built-in playbook, is ignored but kept in the file; `list` reports
  how many there are. It counts towards the 32.
- A file that is not valid as a whole, not private or a symbolic link is never overwritten. Repair it or move it away.
- There is no backup or undo. `show ID --json` prints a playbook in a form that `save` accepts.

## Giving a brief to an agent

`render` returns the brief as text. With `--json`, or from Python, it is an object:

```python
from garage_audio.playbooks import render_playbook

brief = render_playbook('./state', 'party-safe-prep', {'max_volume_pct': 70, 'play_minutes': 180})
print(brief['prompt'])
```

| Field | Content |
|---|---|
| `playbook_id`, `name`, `category`, `builtin` | Which playbook it is |
| `parameters` | Every parameter with its checked value |
| `required_capabilities`, `safety_invariants` | As in the playbook |
| `resolved_steps` | The steps in order, with `args` in place of `args_template` |
| `prompt` | The brief in Markdown: safety rules, parameters, required tools, steps with their undo, and how to finish |

The `prompt` always starts with the hard limits, also if a custom playbook lists no rules of its own.

- **Dashboard agent:** paste the prompt into the chat.
- **External MCP client:** paste the prompt, or let your own program pass on `prompt` or `resolved_steps`. See
  [the MCP guide](guides/mcp.md) for connecting a client.

Agents differ in the tools they have. The brief tells the agent to stop before the first step that writes if a
required one is missing. Names with a dot, such as `acoustic.record`, are dashboard operations; `garage-audio ...` is a
command on the audio host.

Playbooks are not in the dashboard or in the tool list of the MCP servers yet: you render a brief with the command or
from Python.

## Command reference

| Command | What it does | Writes |
|---|---|---|
| `garage-audio playbook list [--category CATEGORY]` | Lists the built-in and custom playbooks | No |
| `garage-audio playbook show ID` | Shows the parameters, rules and steps | No |
| `garage-audio playbook render ID [--param KEY=VALUE ...]` | Prints the brief; parameters left out get their default | No |
| `garage-audio playbook validate FILE` | Checks a file and lists every problem | No |
| `garage-audio playbook save FILE` | Stores a custom playbook, replacing one with the same id | `playbooks.json` |
| `garage-audio playbook delete ID` | Deletes a custom playbook | `playbooks.json` |

| Option | Meaning |
|---|---|
| `--state-dir DIR` | Directory with the custom playbooks. Default: `GARAGE_DASHBOARD_DATA_DIR`, otherwise `./state` |
| `--json` | Prints JSON, also for a refusal |

```sh
garage-audio playbook list --category safety --json
garage-audio playbook render party-safe-prep --param max_volume_pct=70 --param "snapshot_name=Before Saturday" --json
```

| Exit status | Meaning |
|---|---|
| 0 | Success |
| 1 | A playbook, parameter or file is refused, or not found |
| 2 | Usage error: an unknown option or category, a missing argument, or a `--param` that is repeated or not `KEY=VALUE` |

### Refusals

With `--json`, a refusal is `{"ok": false, "error": {"code", "message", "errors"}}`; `errors` lists every reason if there
are several. Otherwise the message and the code go to standard error. For a file that can be read, `validate --json`
always prints its report instead: `ok`, `errors`, `warnings` and `safety_summary`.

| Code | Meaning |
|---|---|
| `invalid_playbook` | The playbook breaks a rule on this page |
| `invalid_parameters` | A parameter is unknown, missing or not allowed |
| `playbook_builtin` | A built-in playbook cannot be replaced or deleted |
| `playbook_not_found` | There is no playbook with this id |
| `playbook_limit` | There are already 32 custom playbooks, or they take too much space |
| `file_unreadable` | The file cannot be opened, is too large or is not valid JSON |
| `playbooks_unreadable` | The store is damaged or not private; it was left as it is |
| `state_busy` | Another program is using the state directory; nothing was changed. Try again |
| `storage_failed` | The state directory cannot be used |
