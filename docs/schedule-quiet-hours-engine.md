# Schedule and quiet hours engine

A garage has hours when music is welcome, hours when it must be softer, and hours when it must be off. This engine takes a weekly schedule,
checks every minute of it, and answers one question: may it play now, how loud, and for how much longer?

**It decides and reports, nothing more.** It never starts or stops playback, opens no device, writes no file and applies no setting. You, or the
tool that calls it, must act on `playback_allowed`. To run music at set times, see [playback schedules](playback-schedules.md); to change
scenes at set times, see the [scene scheduler](scene-scheduler.md).

It needs only Python and this repository. Run the commands from the root of the repository.

## Quick start

A Friday evening, the garage door open, 45 minutes of music so far:

```sh
python3 -m garage_audio.schedule_quiet_hours_engine --preset evening_door_open_interlock_active
```

```text
Schedule: Friday evening with the garage door open
Audit: OK, 10080 of 10080 minutes covered, 0 overlapping, 0 uncovered
Query: fri 19:30, door open, 45 min played
Slot: weekday_evening
Playback: allowed
Master trim: -12 dB (-6 dB slot, -6 dB door)
Bass shelf: -4 dB, Q 0.7
Limiter: -3 dBFS
Play cap: 135 of 180 min left
Neighbor limit: 50 dBA (advisory)
```

Exit code 0.

## Write a schedule

Save this as `week.json`, or pipe it to `--input -`:

```json
{"label": "My garage", "slots": [
  {"name": "day", "days": "mon..sun", "start_hhmm": "07:00", "end_hhmm": "22:00", "playback_allowed": true,
   "master_trim_db": -3.0, "door_open_extra_trim_db": -6.0, "play_cap_minutes": 180},
  {"name": "night", "days": "mon..sun", "start_hhmm": "22:00", "end_hhmm": "07:00", "playback_allowed": false}
]}
```

Then ask about a minute with
`python3 -m garage_audio.schedule_quiet_hours_engine --input week.json --day mon --time 21:30 --door-open --elapsed-minutes 60`.

| Slot field | Allowed | Default |
|---|---|---|
| `name` | 1 to 80 printable characters, each name once | required |
| `days` | days on which the slot starts: a list such as `["sat", "sun"]`, or a range such as `"mon..fri"` | required |
| `start_hhmm` | `00:00` to `23:59` | required |
| `end_hhmm` | `00:00` to `23:59`, or `24:00` for the end of the day | required |
| `playback_allowed` | `true` or `false` | required |
| `master_trim_db` | -60 to 0 dB | 0 |
| `bass_shelf_cut_db` | -24 to 0 dB, a low shelf at 100 Hz | 0 |
| `bass_shelf_q` | 0.1 to 0.7071 | 0.7071 |
| `limiter_dbfs` | -12.0 to -0.1 dBFS | -1.0 |
| `play_cap_minutes` | above 0, up to 240 | 240 |
| `door_open_extra_trim_db` | -60 to 0 dB | 0 |
| `neighbor_limit_dba` | above 0, up to 140; advisory, shown but never calculated with | none |

Beside `slots`, the file may have a `label` and a `query` with `day`, `time`, `door_open` and `elapsed_play_minutes`. Options on the command line
replace fields of the query, and `--door-closed` undoes an open door. With both `--preset` and `--input`, the fields of the file replace those of the preset,
so the query of the preset stays unless the file has one. An unknown field or an empty slot list is refused.

## Midnight and the end of the week

- A slot covers its start but not its end. At 22:00 exactly, a slot that ends at 22:00 is over and the next one counts.
- An end at or before the start is on the next day. `22:00` to `07:00` on `fri` runs until Saturday 07:00, and does **not** cover early Friday.
- The week is a circle: Sunday 22:00 to 07:00 runs into Monday morning.
- An equal start and end is a full 24 hours.
- A range of days may pass Sunday too: `sun..thu` is the five nights before a working day.

Monday 02:30 belongs to the slot that started on Sunday:

```sh
python3 -m garage_audio.schedule_quiet_hours_engine --preset late_night_quiet_hours_blocked
```

```text
Schedule: Quiet hours from Sunday night into Monday
Audit: OK, 10080 of 10080 minutes covered, 0 overlapping, 0 uncovered
Query: mon 02:30, door closed, 0 min played
Slot: late_night_quiet
Playback: STOP, QUIET_HOURS_BLOCKED
Master trim: -24 dB (-24 dB slot, 0 dB door)
Bass shelf: -12 dB, Q 0.7
Limiter: -12 dBFS
Play cap: 30 of 30 min left
Neighbor limit: 40 dBA (advisory)
```

Exit code 0: blocked playback is a valid answer, not an error. The minutes left are only the cap minus the elapsed time.

## Audit the week

The audit looks at all 7 x 24 x 60 = 10,080 minutes. `OVERLAP_CONFLICT` is a time with two or more slots, `UNCOVERED_GAP` a time without any. Either
one makes the status `WARNING`.

```sh
python3 -m garage_audio.schedule_quiet_hours_engine --preset overlapping_schedule_audit_warning --audit
```

```text
Schedule: Party slot over quiet hours, and uncovered weekend hours
Audit: WARNING, 9600 of 10080 minutes covered, 600 overlapping, 480 uncovered
  OVERLAP_CONFLICT weekday_evening + party: fri 20:00-fri 22:00; weekday_evening wins
  OVERLAP_CONFLICT party + quiet_hours: fri 22:00-sat 02:00, sat 22:00-sun 02:00; quiet_hours wins
  UNCOVERED_GAP sat 17:00-sat 20:00 (180 min)
  UNCOVERED_GAP sun 17:00-sun 22:00 (300 min)
```

Exit code 0: a warning is not a refusal. Scripts should read `audit.status` from `--json`.

**In an overlap the most restrictive slot wins**, and all its settings are used. Blocked beats allowed; then the lowest effective master trim, the lowest
limiter, the shortest play cap, the deepest bass cut and last the name decide. An open door changes the trims, so it can change the winner; the audit
shows both when they differ.

**In a gap nothing may play.** The stop reason is `NO_SCHEDULE_COVERAGE`:

```sh
python3 -m garage_audio.schedule_quiet_hours_engine --preset overlapping_schedule_audit_warning --day sat --time 18:00
```

```text
...
Query: sat 18:00, door closed, 0 min played
Slot: none
Playback: STOP, NO_SCHEDULE_COVERAGE
```

Exit code 0.

## Garage door interlock

An open door lets sound out, so `door_open_extra_trim_db` is added to `master_trim_db` while the door is open. In the quick start, -6 dB and -6 dB
make -12 dB. The extra can only cut. It never unblocks a quiet slot. The engine has no door sensor: the caller says whether the door is open.

## Four-hour play cap

No slot can allow more than 240 minutes of continuous playback, and nothing can override that. A slot may have a shorter cap. When the elapsed time
reaches the cap, playback is no longer allowed:

```sh
python3 -m garage_audio.schedule_quiet_hours_engine --preset suburban_weekday_and_weekend --elapsed-minutes 240
```

```text
...
Query: wed 10:00, door closed, 240 min played
Slot: weekday_day
Playback: STOP, PLAY_CAP_REACHED
Master trim: -3 dB (-3 dB slot, 0 dB door)
Bass shelf: -2 dB, Q 0.7
Limiter: -1 dBFS
Play cap: 0 of 240 min left
Neighbor limit: 55 dBA (advisory)
```

Exit code 0.

The caller counts the elapsed minutes, also across slots. The minutes left do not know when the slot ends, so ask again when the time, the slot or the
door changes.

| `stop_reason` | Meaning, in order of priority |
|---|---|
| `null` | Playback is allowed |
| `QUIET_HOURS_BLOCKED` | The slot has `playback_allowed` false |
| `NO_SCHEDULE_COVERAGE` | No slot covers this minute |
| `PLAY_CAP_REACHED` | The elapsed time has reached the cap |

## CamillaDSP configuration

`--yaml` prints a stereo configuration for the resolved slot: master trim, bass shelf and, last, the limiter. A filter of 0 dB is left out. The
[DSP linter](dsp-linter.md) must pass it without a violation or a warning.

```sh
python3 -m garage_audio.schedule_quiet_hours_engine --preset evening_door_open_interlock_active --yaml
```

```yaml
...
filters:
  master_trim:
    type: "Gain"
    parameters:
      gain: -12.0
      scale: "dB"
  bass_shelf:
    type: "Biquad"
    parameters:
      type: "Lowshelf"
      freq: 100.0
      q: 0.7
      gain: -4.0
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -3.0
      soft_clip: true
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["master_trim", "bass_shelf", "output_limiter"]
```

Exit code 0.

Replace both placeholder device names before you use it. A blocked slot also gives a configuration, marked `playback_allowed: false` in its comment and in
the report: **a configuration does not stop music**. A gap has no settings, so there `--yaml` is refused.

## Presets

| Preset | Shows | Exit code |
|---|---|---|
| `suburban_weekday_and_weekend` | A full week without overlaps or gaps | 0 |
| `evening_door_open_interlock_active` | Friday 19:30 with the door open: 6 dB more cut | 0 |
| `late_night_quiet_hours_blocked` | Monday 02:30 in the quiet slot of Sunday | 0 |
| `overlapping_schedule_audit_warning` | Overlaps and gaps, audit `WARNING` | 0 |
| `unsafe_play_cap_300min` | Refused: a cap of 300 minutes | 2 |
| `unsafe_positive_evening_boost` | Refused: a trim of +3 dB | 2 |

## Safety bounds and exit codes

```sh
python3 -m garage_audio.schedule_quiet_hours_engine --preset unsafe_play_cap_300min --json
```

```json
{
  "schema_version": 1,
  "engine": "schedule_quiet_hours_engine",
  "ok": false,
  "error": {
    "code": "unsafe_value",
    "message": "slots[0].play_cap_minutes: must be above 0 and 240 or less, not 300.0"
  }
}
```

Exit code 2: the whole schedule is refused, not corrected.

Refused are any value outside the slot table, any gain above 0 dB, a shelf Q above 0.7071, a limiter outside -12.0 to -0.1 dBFS, a cap above 240 minutes,
`allow_play_cap_override: true`, negative elapsed time, invalid days and times, duplicate names, and texts, booleans, NaN or infinities as numbers.

| Exit code | Meaning |
|---|---|
| 0 | The report was made, also with audit status `WARNING` or blocked playback |
| 2 | Refused input or wrong usage |

An error is a JSON object, on stdout with `--json` and otherwise on stderr. Reports have no timestamps: the same input gives the same output.
