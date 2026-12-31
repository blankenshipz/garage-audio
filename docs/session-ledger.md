# Session ledger

One loud afternoon is easy to notice. Four medium ones, or a limiter that works hard every Friday, are not. The session ledger keeps one line
for each listening session and judges the last days together: hearing dose, limiter, clips, xruns and the 4-hour play cap. The code is in
`garage_audio/session_ledger.py` (standard library only) and is used as a [command](#quick-start) or [from Python](#record-sessions).

It plays, stops and configures nothing and does not use the network. The command only reads the ledger; the one file it can write is a new
[bundle](#share-a-sanitized-bundle).

- **Nothing in Garage Audio fills the ledger by itself.** You or a script of yours [record the sessions](#record-sessions).
- **It judges sessions that are over.** It finds a pattern early enough to act on it, but it does not protect anything while music plays.
- **It is not a dosimeter, no OSHA compliance instrument and gives no medical advice.** For one day with tools and hearing protection, use the
  [hearing safety advisor](hearing-safety-advisor.md).

## Quick start

Run the commands from the root of the repository. The examples need no hardware:

```sh
python3 -m garage_audio.session_ledger --list-presets; echo "exit $?"
```

```text
Presets:
  healthy-week                PASS  an hour or two on five evenings at a moderate level
  moderate-weekend-shop       PASS  long shop days on Saturday and Sunday below 80 dBA
  busy-saturday-niosh-warn    WARN  three loud sessions on one Saturday, about 85 % of the NIOSH dose
  chronic-limiter-duty-warn   WARN  three sessions that work the limiter for 17 to 21 % of the time
  daily-niosh-exceeded-fail   FAIL  two and a half hours at 91 dBA, 125 % of the NIOSH dose
  play-cap-violation-fail     FAIL  a quiet session of 270 min, past the play cap of 4 hours
  digital-clips-xruns-fail    FAIL  digital clips together with a burst of xruns
  tampered-hash-chain-fail    FAIL  a level that was lowered in the file afterwards
exit 0
```

A week without problems:

```sh
python3 -m garage_audio.session_ledger --preset healthy-week; echo "exit $?"
```

```text
Session ledger: PASS
  Window    2026-01-04 to 2026-01-10 (7 days)
  Sessions  5 in the window, 0 before it, 390.0 min
  Level     average 75.0 dBA, peak 92.0 dBA
  Chain     valid, 5 entries, head 8c7e5125cd3a96233549d96d4f77ec77586444654e028d25d3fccce139ef4d70
  NIOSH     8.1 % in the window, 1.2 % a day on average
  OSHA      10.0 % in the window, 1.4 % a day on average
  Day         sessions      min   NIOSH %    OSHA %
  2026-01-05         1     60.0       1.0       1.4  PASS
  2026-01-06         1     90.0       1.0       1.7  PASS
  2026-01-07         1     45.0       1.2       1.3  PASS
  2026-01-08         1     75.0       1.0       1.5  PASS
  2026-01-10         1    120.0       3.9       4.1  PASS
Sources:
  line-in: 1 sessions, 75.0 min, 73.0 dBA
  music-assistant: 1 sessions, 90.0 min, 72.5 dBA
  spotify: 3 sessions, 225.0 min, 76.2 dBA
Scenes:
  evening: 3 sessions, 225.0 min, 73.1 dBA
  workshop: 2 sessions, 165.0 min, 76.7 dBA
Checks:
  [PASS] CHAIN_OK: All 5 entries are linked and unchanged.
  [PASS] PLAY_CAP_OK: No session ran longer than 240 min.
  [PASS] LIMITER_OK: Every limiter was from -12 to -0.1 dBFS.
  [PASS] LIMITER_DUTY_OK: The limiter worked for at most 2 % of a session.
  [PASS] CLIPS_OK: No digital clips.
  [PASS] XRUNS_OK: 1 xrun(s) in 1 session(s).
  [PASS] NIOSH_DOSE_OK: Every day is below 80 % of the daily NIOSH dose, at most 3.94 %.
  [PASS] OSHA_DOSE_OK: Every day is below 80 % of the daily OSHA dose, at most 4.12 %.
exit 0
```

Judge your own file with `--ledger shop.jsonl` in place of `--preset NAME`.

## Hearing dose over a shop day

Each session on this Saturday is within the limits. Together they use 85 % of the daily NIOSH dose:

```sh
python3 -m garage_audio.session_ledger --preset busy-saturday-niosh-warn; echo "exit $?"
```

```text
Session ledger: WARN
  Window    2026-01-04 to 2026-01-10 (7 days)
  Sessions  4 in the window, 0 before it, 456.0 min
  Level     average 84.6 dBA, peak 101.0 dBA
  Chain     valid, 4 entries, head 9177fd3601cb4e47a282673c325efb3edc505def68e5721c63cb760bf43954a4
  NIOSH     85.9 % in the window, 12.3 % a day on average
  OSHA      43.2 % in the window, 6.2 % a day on average
  Day         sessions      min   NIOSH %    OSHA %
  2026-01-09         1     60.0       1.0       1.4  PASS
  2026-01-10         3    396.0      84.9      41.8  WARN
Sources:
  line-in: 1 sessions, 96.0 min, 84.0 dBA
  music-assistant: 1 sessions, 120.0 min, 86.0 dBA
  spotify: 2 sessions, 240.0 min, 83.9 dBA
Scenes:
  evening: 1 sessions, 60.0 min, 74.0 dBA
  open-door: 1 sessions, 120.0 min, 86.0 dBA
  workshop: 2 sessions, 276.0 min, 84.7 dBA
Checks:
  [PASS] CHAIN_OK: All 4 entries are linked and unchanged.
  [PASS] PLAY_CAP_OK: No session ran longer than 240 min.
  [PASS] LIMITER_OK: Every limiter was from -12 to -0.1 dBFS.
  [PASS] LIMITER_DUTY_OK: The limiter worked for at most 9 % of a session.
  [PASS] CLIPS_OK: No digital clips.
  [PASS] XRUNS_OK: 0 xrun(s) in 0 session(s).
  [WARN] NIOSH_DOSE_HIGH: 84.87 % of the daily NIOSH dose on 2026-01-10. Sessions: 20260110-0900, 20260110-1300, 20260110-1630.
  [PASS] OSHA_DOSE_OK: Every day is below 80 % of the daily OSHA dose, at most 41.81 %.
exit 0
```

`L` is the average level of a session. The doses of all sessions that started on the same day are added:

```text
allowed minutes = 480 / 2^((L - criterion) / exchange rate)
dose in %       = 100 * duration / allowed minutes
```

| Limit | Criterion | Exchange rate | Allowed at 85 dBA | At 91 dBA | At 100 dBA |
|---|---:|---:|---:|---:|---:|
| NIOSH REL | 85 dBA | 3 dB | 480 min | 120 min | 15 min |
| OSHA PEL | 90 dBA | 5 dB | 960 min | 418 min | 120 min |

A day gets `WARN` from 80 % and `FAIL` above 100 %, for each limit by itself. The totals of the window are for information and are not judged.

## What is checked

| Check | `WARN` | `FAIL` |
|---|---|---|
| Daily NIOSH or OSHA dose | from 80 % | above 100 % |
| Time in the limiter | 2 or more sessions above 15 % | any session above 25 % |
| Limiter ceiling | below -12 dBFS | above -0.1 dBFS |
| Digital clips | | any |
| Xruns in the window | 5 in total, or 2 sessions with any | 20 in total, or 10 in one session |
| Play cap | | longer than 240 min; the timestamps may be 1 min over |
| Timestamps | the stated duration is over 1 min longer than start to end | |
| Hash chain | | broken |
| Sessions | the ledger is empty | |

The verdict is the worst result. What to do about it:

- **Limiter duty:** turn the level down, or see the [limiter advisor](limiter-advisor.md). Constant limiting means more heat in the voice coils.
- **Clips:** look for too much gain before the limiter, with the [gain staging guide](gain-staging.md).
- **Xruns:** look at the load of the computer and the buffers.
- **Play cap:** find out why playback was not stopped, before the next long session.

## Record sessions

Append a session when it is over. Save this as `record.py` and put in your own values:

```python
from pathlib import Path
from garage_audio.session_ledger import SessionLedger

path = Path('shop.jsonl')
ledger = SessionLedger.load_jsonl(path) if path.exists() else SessionLedger()
common = {'source': 'spotify', 'scene': 'workshop', 'zone': 'garage', 'limiter_dbfs': -1.0,
          'clip_count': 0, 'xrun_count': 0, 'stop_reason': 'user_stop'}
ledger.append(**common, session_id='sat-1', started_at='2026-01-10T09:00:00-05:00',
              ended_at='2026-01-10T11:00:00-05:00', duration_min=120, avg_spl_dba=84.0,
              peak_spl_dba=98.0, limiter_duty_pct=4.0)
ledger.append(**common, session_id='sat-2', started_at='2026-01-10T13:00:00-05:00',
              ended_at='2026-01-10T14:30:00-05:00', duration_min=90, avg_spl_dba=88.0,
              peak_spl_dba=102.0, limiter_duty_pct=9.0)
ledger.save_jsonl(path)
print(len(ledger), 'sessions, head', ledger.head_hash)
```

```sh
PYTHONPATH=. python3 record.py
```

```text
2 sessions, head 75696fe6b84ce0309ecd48c209ff8f74336eaed507ad02015ea539b5f5ac51bc
```

- Every field is required except `notes`. The timestamps need a UTC offset or `Z`.
- `stop_reason` is `user_stop`, `play_cap_4h`, `idle_mute`, `policy_stop` or `dac_fault`.
- `append` calculates the hashes and refuses a `session_id` that is already in the ledger.
- `save_jsonl` replaces the file at once, so a crash does not leave half a ledger. Let only one program write at a time: there is no lock.

## Verify the hash chain

Each line has the SHA-256 of its own fields and of the line before. `--verify-chain` checks only that and does not judge the sessions:

```sh
python3 -m garage_audio.session_ledger --ledger shop.jsonl --verify-chain; echo "exit $?"
```

```text
Hash chain: valid
  Entries  2
  Reason   every hash and link fits
  Head     75696fe6b84ce0309ecd48c209ff8f74336eaed507ad02015ea539b5f5ac51bc
exit 0
```

Now somebody lowers a level in the file:

```sh
sed -i 's/"avg_spl_dba":88.0/"avg_spl_dba":78.0/' shop.jsonl; python3 -m garage_audio.session_ledger --ledger shop.jsonl --verify-chain; echo "exit $?"
```

```text
Hash chain: BROKEN at entry 1
  Entries  2
  Reason   entry_hash does not fit the fields: the entry was changed
  Head     75696fe6b84ce0309ecd48c209ff8f74336eaed507ad02015ea539b5f5ac51bc
exit 1
```

Entries count from 0. The full report shows the same as `CHAIN_BROKEN`. In this example a session of 200 min at 92 dBA was changed to 78 dBA, so
the doses look harmless and only the chain tells:

```sh
python3 -m garage_audio.session_ledger --preset tampered-hash-chain-fail; echo "exit $?"
```

```text
Session ledger: FAIL
  Window    2026-01-04 to 2026-01-10 (7 days)
  Sessions  3 in the window, 0 before it, 350.0 min
  Level     average 77.0 dBA, peak 93.0 dBA
  Chain     BROKEN, 3 entries, head 447c062a7cf802a46be0b7d24fcee5a1e285cda3f0a1cd4d9ba21a5e6573854f
  NIOSH     11.6 % in the window, 1.7 % a day on average
  OSHA      11.9 % in the window, 1.7 % a day on average
  Day         sessions      min   NIOSH %    OSHA %
  2026-01-08         1     60.0       1.0       1.4  PASS
  2026-01-09         1    200.0       8.3       7.9  PASS
  2026-01-10         1     90.0       2.3       2.7  PASS
Sources:
  line-in: 1 sessions, 90.0 min, 76.0 dBA
  spotify: 2 sessions, 260.0 min, 77.4 dBA
Scenes:
  evening: 1 sessions, 60.0 min, 74.0 dBA
  party: 1 sessions, 200.0 min, 78.0 dBA
  workshop: 1 sessions, 90.0 min, 76.0 dBA
Checks:
  [FAIL] CHAIN_BROKEN: The hash chain breaks at entry 1: entry_hash does not fit the fields: the entry was changed. Do not rely on the other numbers.
  [PASS] PLAY_CAP_OK: No session ran longer than 240 min.
  [PASS] LIMITER_OK: Every limiter was from -12 to -0.1 dBFS.
  [PASS] LIMITER_DUTY_OK: The limiter worked for at most 10 % of a session.
  [PASS] CLIPS_OK: No digital clips.
  [PASS] XRUNS_OK: 0 xrun(s) in 0 session(s).
  [PASS] NIOSH_DOSE_OK: Every day is below 80 % of the daily NIOSH dose, at most 8.27 %.
  [PASS] OSHA_DOSE_OK: Every day is below 80 % of the daily OSHA dose, at most 7.89 %.
exit 1
```

**The chain alone cannot show that the last entries are missing.** Keep the head hash somewhere else, such as in a log on another machine, and
compare it from Python. The command has no option for this:

```python
from garage_audio.session_ledger import SessionLedger, get_preset

full = get_preset('healthy-week')
kept_elsewhere = full.head_hash
shorter = SessionLedger(full.entries[:-1])
print(shorter.verify_chain().valid)
print(shorter.verify_chain(expected_head=kept_elsewhere).valid)
```

```sh
PYTHONPATH=. python3 truncated.py
```

```text
True
False
```

## Share a sanitized bundle

`--sanitize-out` also writes the judgement as JSON for a GitHub issue:

```sh
python3 -m garage_audio.session_ledger --ledger issue.jsonl --sanitize-out bundle.json; echo "exit $?"
```

```text
Session ledger: FAIL
  Window    2026-01-04 to 2026-01-10 (7 days)
  Sessions  1 in the window, 0 before it, 90.0 min
  Level     average 79.0 dBA, peak 95.0 dBA
  Chain     valid, 1 entries, head 480949644a372d626bf715dd5ee9430fc1bc928c8741fa57d1dd980f9c25373f
  NIOSH     4.7 % in the window, 0.7 % a day on average
  OSHA      4.1 % in the window, 0.6 % a day on average
  Day         sessions      min   NIOSH %    OSHA %
  2026-01-10         1     90.0       4.7       4.1  PASS
Sources:
  nas.example.org: 1 sessions, 90.0 min, 79.0 dBA
Scenes:
  workshop: 1 sessions, 90.0 min, 79.0 dBA
Checks:
  [PASS] CHAIN_OK: All 1 entries are linked and unchanged.
  [PASS] PLAY_CAP_OK: No session ran longer than 240 min.
  [PASS] LIMITER_OK: Every limiter was from -12 to -0.1 dBFS.
  [PASS] LIMITER_DUTY_OK: The limiter worked for at most 8 % of a session.
  [FAIL] DIGITAL_CLIPS: 14 digital clips in 1 session(s). Sessions: sat-1.
  [FAIL] XRUNS_SEVERE: 12 xrun(s) in 1 session(s). Sessions: sat-1.
  [PASS] NIOSH_DOSE_OK: Every day is below 80 % of the daily NIOSH dose, at most 4.69 %.
  [PASS] OSHA_DOSE_OK: Every day is below 80 % of the daily OSHA dose, at most 4.08 %.
Wrote bundle.json. Read it before you publish it.
exit 1
```

The ledger had the source `nas.example.org` and a note with an account and a path. In the bundle:

```sh
python3 -c "import json; b = json.load(open('bundle.json')); print(b['verdict'], b['sources'], b['chain'], sep='\n')"
```

```text
FAIL
[{'name': '<host>', 'session_count': 1, 'duration_min': 90.0, 'avg_spl_dba': 79.0}]
{'valid': True, 'entry_count': 1, 'broken_index': None, 'reason': 'every hash and link fits'}
```

```sh
grep -cE 'example|operator|192\.0\.2' bundle.json
```

```text
0
```

| Left out | Redacted | Kept |
|---|---|---|
| Session ids, zones, notes, all hashes | In the names of sources and scenes: addresses, host names, accounts, paths, URLs, tokens, and the user and host name of this computer | Verdict, findings, levels, doses, counts, and the dates of the days |

- **Read the bundle before you attach it.** The [sanitizer has limits](#engine-limits).
- **Attach only the bundle.** The normal output, also with `--json` or `--emit-markdown`, is not redacted.
- The file is new and readable only by you. A file or link that exists is never replaced or followed.
- If the finished bundle still matches a redaction rule, nothing is written and the exit status is 2.
- From Python, `export_sanitized_bundle(ledger, extra_metadata={...})` also takes and redacts facts of your own.

## Options and exit status

| Option | Meaning |
|---|---|
| `--ledger JSONL` | Judge this file |
| `--preset NAME` | Judge an example |
| `--all` | Judge every example. Exits with 1, because some are meant to fail |
| `--list-presets` | Print the examples and exit |
| `--verify-chain` | Verify only the hash chain |
| `--sanitize-out PATH` | Also write a redacted bundle to a new file. Needs `--ledger` or `--preset` |
| `--window-days N` | Days to judge, 1 to 3660, default 7 |
| `--json`, `--emit-markdown` | Print JSON or Markdown |

One of the first four is required, and only one of them.

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`, or a valid chain with `--verify-chain` |
| 1 | `FAIL`, or a broken chain |
| 2 | Invalid ledger or arguments, or output that cannot be written: one `error:` line on stderr |

**A `WARN` also exits with 0**, and so does an empty ledger. To stop on warnings too, look at `verdict` in the JSON report. A closed pipe, such as
`| head`, does not change the exit status of the command.

## Preset reference

| Preset | Verdict | Exit status | Reason | With `--verify-chain` |
|---|---|---:|---|---:|
| `healthy-week` | `PASS` | 0 | no findings | 0 |
| `moderate-weekend-shop` | `PASS` | 0 | no findings | 0 |
| `busy-saturday-niosh-warn` | `WARN` | 0 | `NIOSH_DOSE_HIGH` | 0 |
| `chronic-limiter-duty-warn` | `WARN` | 0 | `LIMITER_DUTY_CHRONIC` | 0 |
| `daily-niosh-exceeded-fail` | `FAIL` | 1 | `NIOSH_DOSE_EXCEEDED` | 0 |
| `play-cap-violation-fail` | `FAIL` | 1 | `PLAY_CAP_EXCEEDED` | 0 |
| `digital-clips-xruns-fail` | `FAIL` | 1 | `DIGITAL_CLIPS`, `XRUNS_SEVERE` | 0 |
| `tampered-hash-chain-fail` | `FAIL` | 1 | `CHAIN_BROKEN` | 1 |

## Engine limits

- **Missing entries at the end are invisible without the head.** The same is true for a file that somebody rewrote with new hashes. Both need
  an `expected_head` that was kept elsewhere. The chain shows changes; it does not prevent them or tell who made them.
- **The levels must be calibrated.** `avg_spl_dba` has to be the average A-weighted level at the ear, from a calibrated meter. The ledger
  believes what it is given. 3 dB too low halves the NIOSH dose.
- **Only recorded sessions count.** Saws, compressors and hearing protection are not in the dose, unless they are part of the level you enter.
- **There is no threshold.** The formula is continuous, so quiet sessions add a little dose too. Many dosimeters ignore what is below 80 dBA, and
  the OSHA PEL what is below 90 dBA. The numbers here can therefore be higher than theirs, most of all for OSHA.
- **A session counts for one day only.** It is the day of `started_at` in its own UTC offset. A session past midnight is not split, so two late
  sessions can look like one loud day and one quiet one.
- **The window ends at the newest entry, not today.** An old ledger is judged by its own last days. Problems before the window are not reported;
  use a larger `--window-days` for them. The chain is always verified as a whole.
- **The sanitizer knows patterns, not people.** It cannot recognise a bare first name that nothing marks as a name, such as the scene
  `Robin party`. A short host name with a port (`nas:8096`), part of an address and a phone number can stay as well. The dates show when you
  were in the shop. Always read the bundle before you attach it.

## Related

- [Hearing safety advisor](hearing-safety-advisor.md): one day with tools, music and hearing protection
- [Limiter advisor](limiter-advisor.md) and [thermal compression advisor](thermal-compression-advisor.md): what constant limiting does to a speaker
- [Smart diagnostics](smart-diagnostics.md): when something is wrong right now
