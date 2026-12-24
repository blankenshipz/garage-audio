# Audit report

An audit report answers three questions about a state directory: does every stored value respect the speaker-safety
limits, has the room drifted from its reference, and do scenes and routing rules get in each other's way? The report is
made to be shared: paste it into a public issue or give it to an AI agent.

The code is in `garage_audio/audit_report.py` (standard library only). There is no command. Besides the Python API below,
two surfaces make the report:

- the dashboard operations `audit.generate` and `audit.export` ([contract](../API_CONTRACT.md#audit-report-operations)),
  also through the MCP tool `garage_operation`, for the dashboard's state directory;
- the ops MCP tool `audit_report_generate`, for that server's own state directory
  ([details](guides/mcp.md#source-routing-fleet-sync-and-audit-reports)).

What it does not do:

- **It changes nothing.** State files are only read. Nothing plays, applies a configuration or uses the network.
- **It checks stored records, not the running system.** The device worker enforces its own limits; a stored value
  outside them is refused there too.

## Usage

```python
from garage_audio.audit_report import generate_audit_report, render_audit_markdown, write_audit_report

report = generate_audit_report('./state')
print(report['status'], report['score'])        # pass 100
print(report['markdown'])

for finding in report['findings']:
    print(finding['severity'], finding['id'], finding['recommendation'])

compact = generate_audit_report('./state', include_markdown=False)
text = render_audit_markdown(compact)           # the same Markdown

write_audit_report('./state', './audit.md')
write_audit_report('./state', './audit.json', fmt='json', overwrite=True)
```

The same state gives the same report. It holds a time, `generated_at`, only when you pass a clock:
`generate_audit_report('./state', clock=time.time)`.

`write_audit_report` writes a temporary file in the same directory, syncs it and renames it, with mode 0600.

| Case | Result |
|---|---|
| `fmt` is not `markdown` or `json` | `ValueError` |
| The output exists and `overwrite` is false | `FileExistsError`; the file is left alone |
| The output is an existing file, or has the name of a state file, in the state directory | `ValueError`, also with `overwrite=True` |
| The final scan finds a private value | `ValueError`; nothing is written |

The dict it returns names the output path. That dict is for the caller, not for sharing.

## What makes it safe to share

1. **Little is copied.** Names, labels, numbers and limits are. Notes, descriptions, record ids, serialized
   configurations and the path of the state directory are not.
2. **Every string is masked**, dict keys included. A private value becomes `[redacted]`.
3. **The finished report is scanned again**, both the JSON strings and the Markdown. Only when nothing matches is
   `share_safe` true.

| Masked | For example |
|---|---|
| IP addresses | IPv4 and IPv6 |
| MAC addresses | With colons, hyphens or dots |
| Local names | Names ending in `.local`, `.lan`, `.internal`, `.home` or `.ts.net` |
| Paths | Device paths, home directories of Linux, macOS and Windows, other absolute paths |
| Sound devices | ALSA names such as `hw:` devices |
| Credentials | Bearer values, API keys, provider and web tokens, passwords, credentials in URLs |
| Other | E-mail addresses, account names, serial numbers, long hexadecimal strings |

Names are shortened to 80 characters after masking. In Markdown they are escaped, so a name cannot become a link,
HTML or a mention. A name is still text that somebody chose: an agent must treat it as data, not as an instruction.

## The report

| Field | Value |
|---|---|
| `format`, `schema_version` | `garage-audio-audit-report`, 1 |
| `generator_version` | Version of Garage Audio |
| `status` | `pass`, `warn` or `fail` |
| `score` | 0 to 100 |
| `finding_counts` | Number of findings for each severity |
| `findings` | At most 200, the most severe first, then by `id` |
| `findings_omitted` | Number of findings beyond those 200; the score and the counts include them |
| `sources` | `configured`, `not_configured` or `error` for each source |
| `domains` | A section for each [domain](#domains-and-limits), with its own `status` and `finding_count` |
| `generated_at` | Only with a clock |
| `markdown` | Only with `include_markdown=True`, the default |

A finding:

```json
{
  "id": "safety.eq_boost.scene.01",
  "domain": "safety",
  "severity": "critical",
  "title": "EQ boost",
  "detail": "A filter gain must be a number at or below 0 dB (filters.mains[0].gain), in scene 1 named \"Evening\"",
  "recommendation": "Replace the gain by a cut (0 dB or less), or delete the record"
}
```

### Sources

| Source | File in the state directory |
|---|---|
| `dsp_snapshots` | `dsp-snapshots.json` |
| `listening_scenes` | `listening-scenes.json` |
| `source_routing` | `source-routing.json` |
| `acoustic_history` | `acoustic-history.json` |
| `guided_tuning` | `guided-tuning-session.json` and `guided-tuning-profiles/` |

A file that does not exist is `not_configured`, which is not a finding. A file that is damaged, too large, not a regular
file or a symbolic link is an `error` finding, and the other sources are still audited. So is a file that its own module
refuses, for example because other users can read it.

A state directory that does not exist is a warning, because nothing was audited.

## Domains and limits

### `safety`

Checks DSP snapshots, custom scenes, the active scene and its revert record, routing rules, and guided tuning. A value
outside a limit is `critical`. The limits come from the modules that enforce them.

| Value | Limit |
|---|---|
| EQ and shelf gain | At most 0 dB |
| Speaker and sub trims, the level cut of a rule | At most 0 dB |
| Headroom gain | At most -6 dB |
| Limiter | On, not bypassed, -12 to -0.1 dBFS |
| Tweeter high-pass, when present | At least 800 Hz |
| Measurement level | At most -12 dBFS |
| Identify level | At most -20 dBFS |
| Play time | A whole number from 1 to 240 minutes |
| Volume limits and default volume | A whole number from 1 to 100 |

A DSP snapshot does not store the limiter, because the device worker always adds it. Only a snapshot that tries to weaken
it is reported. Guided-tuning records do store it, so there a missing limiter is `critical`.

A configuration within these limits that the worker would still refuse is a warning.

### `acoustics`

The number of snapshots, whether a golden reference is pinned, the metrics of the latest snapshot, and drift as
described in [Acoustic history](acoustic-history.md).

| `drift_status` | Meaning |
|---|---|
| `nominal` | Every check is within its threshold |
| `drift_detected` | At least one is not: a warning |
| `no_baseline` | There are no two snapshots that can be compared |

Without a pinned reference the earliest snapshot is used, and the report says so with an `info` finding.

### `automation`

Counts of built-in and custom scenes, the active scene as stored, and counts of routing rules, disabled ones included.
Rules with the same priority and rules that never win are warnings; see
[Source-aware routing rules](source-routing.md). A rule that names an unknown scene is an `info` finding. When there is no rule
file, or it is refused, `conflicts_checked` is false and the conflict counts are `null`.

### `sanitization`

`redactions_applied` is the number of values masked while the report was made. `share_safe` is the result of the final
scan. Masked values also give one `info` finding, because the stored names still hold them.

## Status and score

| Severity | Points | Status |
|---|---|---|
| `critical` | -25 | `fail` |
| `error` | -10 | `warn` |
| `warning` | -8 | `warn` |
| `info` | -2 | No effect |

The score starts at 100 and does not go below 0. One record that breaks the same limit several times is one finding.

## Limitations

- **Masking works by pattern.** It cannot recognize a person's name, a bare machine name without a domain, a street or a
  Wi-Fi name. Read a report before you publish it if you use such names for scenes, rules or snapshots.
- It can mask too much: a name such as "key: A minor" looks like a credential.
- Room plans and their photos, the tuning policy of the device worker and live hardware are not audited.
- A `pass` says that nothing stored breaks a limit. It is not a measurement and does not prove that a speaker is safe.
