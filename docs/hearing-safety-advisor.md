# Hearing safety advisor

Half an hour at the table saw and an evening of music are one dose for your ears. The hearing safety advisor adds up a day of tools and music
and compares it with the limits of NIOSH and OSHA. It says how loud and how long the music may still be, how much to turn down, and what
hearing protection changes. The code is in `garage_audio/hearing_safety_advisor.py` (standard library only) and is used
[from Python](#python) or as a [command](#command-line).

It is read-only: it opens no file or device, does not use the network, plays nothing, writes nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

## Scope and disclaimer

**This is an informational estimator for acoustic planning and hearing conservation.** It calculates with the levels that you type in.

- **It is not a certified sound level meter and not a personal noise dosimeter.** It measures nothing.
- **It is not an OSHA compliance instrument.** An employer needs real measurements and a hearing conservation program.
- **It is not a medical device and gives no medical advice.** If your ears ring, hurt or sound feels dull, stop and rest them. If it does not
  go away, see a doctor.
- **A dose below 100 % does not protect everyone.** The limits accept some hearing loss in some people over a working life. Children and
  people with hearing damage need lower levels.

Read the [limitations](#limitations) too.

## Command line

```sh
python3 -m garage_audio.hearing_safety_advisor --music-spl 78 --ambient-preset fan_hvac --duration 180; echo "exit $?"
```

```text
Hearing safety: PASS
Segments:
  session: 180 min, 78.1 dBA, 78.1 dBA at the ear, NIOSH dose 7.6 %
Day:
  NIOSH dose         7.6 %, TWA-8h 73.9 dBA
  OSHA PEL dose      0.0 %
  OSHA action level  0.0 %
  WHO week           4.8 % per day like this, 20.6 of them fit into a week's allowance
  Playback           180 min, at most 240 min
  Music below 100 %  89.2 dBA, cut 0.0 dB, limiter -1 dBFS
  Music below 50 %   86.2 dBA, cut 0.0 dB, limiter -1 dBFS
Checks:
  [pass] niosh_dose: The NIOSH dose of the day is 7.6 %, or 73.9 dBA over 8 hours.
  [pass] osha_pel: The OSHA permissible exposure is used to 0.0 %.
  [pass] osha_action_level: The OSHA action level is used to 0.0 %.
  [pass] sustained_level: The loudest segment has 78.1 dBA at the ear.
  [pass] peak: The highest known peak is 80.0 dB, well below the impulse ceiling of 140 dB. The peaks of the music were not given.
  [pass] play_cap: 180 min of playback is inside the 4-hour play cap of Garage Audio (240 min).
Recommendations:
  - Keep the volume where it is. Unused dose is no reason to turn it up.
Assumptions:
  - All levels are steady averages (LAeq) at the ear of the listener, and nothing else is loud during the rest of the day.
  - Hearing protection is worn for the whole time of its segment. Even a few minutes without it undo most of the effect. Other people in the garage are not covered.
  - The niosh derating multiplies the NRR, which is meant for dBC levels. For dBA levels NIOSH takes off 7 dB more, so the real attenuation can be up to 7 dB less. The osha derating includes these 7 dB.
  - The levels of the ambient presets are typical values. Real tools differ by 5 dB and more.
  - A lower limiter ceiling holds down the peaks and not the average, so the cut belongs on the volume first.
Read-only: nothing was changed. This judges stated values, is no measurement and is no medical advice. A dose below 100 % does not protect everyone. If your ears ring or sound feels dull, stop and rest them.
exit 0
```

| Option | Python name | Meaning |
|---|---|---|
| `--music-spl` | `music_spl_dba` | Level of the music in dBA at the ear |
| `--ambient-spl` | `ambient_spl_dba` | Level of the noise in dBA at the ear |
| `--ambient-preset` | `ambient_preset` | A [preset](#ambient-presets), instead of `--ambient-spl` |
| `--duration` | `duration_min` | Duration in minutes, required |
| `--peak` | `peak_spl_db` | Highest peak in dBC or dBZ. It replaces the peak of the preset |
| `--nrr` | `nrr` | Noise reduction rating on the label of the [hearing protection](#hearing-protection) |
| `--hpd-type` | `hpd_type` | `earmuff`, `formable_earplug`, `premolded_earplug` or `dual` |
| `--nrr-earplug` | `nrr_earplug` | Rating of the earplug under the earmuff, only for `dual` |
| `--derating` | `derating` | `osha` (default) or `niosh`, which needs `--hpd-type` |
| `--limiter` | `limiter_dbfs` | Present ceiling of the limiter in dBFS, default -1. Also allowed with `--segment` |
| `--segment` | `segments` | One part of the day as `key=value,...`. Repeat it for more |
| `--json` | | Print the whole [report](#report) as JSON |
| `--list-presets` | | Print the presets and exit |

At least one of music, noise and preset is required. The keys of `--segment` are `label`, `duration`, `music`, `ambient`, `preset`, `peak`,
`nrr`, `hpd`, `derating` and `earplug_nrr`. **`--segment` replaces the options of the single session**; both together are refused.

| Exit status | Meaning |
|---|---|
| 0 | `pass` or `warn`, and for `--list-presets` |
| 1 | `fail` |
| 2 | A [refused value](#input-limits-and-errors) or wrong arguments |

**A `warn` also exits with 0.** To stop on warnings too, look at `status` in the JSON report.

## Standards and formulas

`L` is the level in dBA at the ear, `T` the time in hours and `T_max` the allowed time. The doses of all segments are added:

```text
dose  = 100 * (T_1 / T_max_1 + T_2 / T_max_2 + ...)     in %
```

| Limit | Allowed time | Counts from |
|---|---|---|
| **NIOSH REL**, the recommended limit: 85 dBA for 8 h, 3 dB exchange rate | `T_max = 8 / 2^((L - 85) / 3)` | Every level |
| **OSHA PEL**, the legal limit at work in the US (29 CFR 1910.95): 90 dBA for 8 h, 5 dB exchange rate | `T_max = 8 / 2^((L - 90) / 5)` | 90 dBA |
| **OSHA action level**, where a hearing conservation program has to start: 85 dBA for 8 h, 5 dB exchange rate | `T_max = 8 / 2^((L - 85) / 5)` | 80 dBA |
| **WHO** weekly allowance for recreational listening: 80 dBA for 40 h a week, 3 dB exchange rate | `T_max = 40 / 2^((L - 80) / 3)` | Every level |

- **The exchange rate** is how many dB halve the allowed time. 3 dB is twice the sound energy, so NIOSH and WHO count energy.
- **The action level is often written differently**, as 50 % of a dose with the 90 dBA criterion. That is the same limit: 100 % here is 50 %
  there.
- **The WHO share is only reported and never judged.** 100 % is a whole week, not a day.

The time-weighted average (TWA) is the steady level that gives the same dose in 8 hours. It is never stated below 0 dBA:

```text
NIOSH              TWA = 85 + 3 * log2(dose / 100)
OSHA PEL           TWA = 90 + 5 * log2(dose / 100)
OSHA action level  TWA = 85 + 5 * log2(dose / 100)
```

### Adding levels

Music and noise of a segment are added as energy:

```text
L_total = 10 * log10(sum(10^(L_i / 10)))
```

Two equal levels give 3 dB more: 80 and 80 dBA make 83 dBA. A source that is 10 dB quieter adds only 0.4 dB. Turning the music up until it
drowns out a tool therefore always raises the dose.

### Hearing protection

```text
level at the ear = max(0, L_total - attenuation)
```

The NRR on the label is a laboratory value. In practice it is much less, so it is derated:

| Derating | Type | Attenuation | With NRR 25 |
|---|---|---|---|
| `osha` (default) | Any | `max(0, (NRR - 7) / 2)` | 9 dB |
| `niosh` | `earmuff` | 25 % off: `NRR * 0.75` | 18.75 dB |
| `niosh` | `formable_earplug` | 50 % off: `NRR * 0.50` | 12.5 dB |
| `niosh` | `premolded_earplug` | 70 % off: `NRR * 0.30` | 7.5 dB |
| Both | `dual`, an earplug under an earmuff | The higher derated value of the two, plus 5 dB | 14 dB `osha`, 23.75 dB `niosh` |

- **With `osha`, an NRR of 7 or less counts as nothing.** The 7 dB are for the difference between dBC and dBA.
- **`niosh` can promise up to 7 dB too much here.** Its factors are for levels in dBC, and for dBA NIOSH takes off another 7 dB. The advisor
  does not. Stay with `osha` if you are not sure.
- **For `dual`, `--nrr` is the earmuff and `--nrr-earplug` the formable earplug.** Without the second, only the earmuff and the 5 dB count. If
  both derate to 0 dB, the 5 dB do not count either.
- **It only works while you wear it.** Without it for 5 minutes of an hour, even perfect protection cuts the dose by no more than 11 dB.

### Peaks

A hammer blow or a nail gun can damage hearing at once, whatever the dose:

| Peak | Status |
|---|---|
| Below 130 dB | `pass` |
| From 130 dB | `warn` |
| From 140 dB | `fail` |

**Peaks get no credit for hearing protection.** Without `--peak`, the typical peak of the preset counts. Without a preset too, peaks are not
judged, and the report says so.

## NIOSH and OSHA compared

| | NIOSH REL | OSHA PEL | OSHA action level |
|---|---|---|---|
| Criterion for 8 h | 85 dBA | 90 dBA | 85 dBA |
| Exchange rate | 3 dB | 5 dB | 5 dB |
| Integration threshold | None here | 90 dBA | 80 dBA |
| 100 % of the dose is a | `fail` | `fail` | `warn` |
| Allowed at 85 dBA | 8 h | No limit | 8 h |
| Allowed at 88 dBA | 4 h | No limit | 5 h 16 min |
| Allowed at 90 dBA | 2 h 31 min | 8 h | 4 h |
| Allowed at 91 dBA | 2 h | 6 h 57 min | 3 h 28 min |
| Allowed at 94 dBA | 1 h | 4 h 35 min | 2 h 17 min |
| Allowed at 95 dBA | 47.6 min | 4 h | 2 h |
| Allowed at 100 dBA | 15 min | 2 h | 1 h |

**NIOSH is the stricter one, and the advice follows it.** At 100 dBA it allows 15 minutes where the OSHA PEL allows 2 hours. "No limit" only
means that the level does not count for that standard, not that it is safe.

NIOSH dosimeters are usually set to a threshold of 80 dBA. The advisor counts quieter levels too, which gives a slightly higher dose.

## Hard safety bounds

These are fixed in the code, and no option changes them:

| Bound | Value | What the advisor does |
|---|---|---|
| Play cap | 4 hours, `<= 240` min for all music of the day | Warns above it, and never recommends more |
| EQ and attenuation | Cut only, `<= 0 dB` | Every change of volume is a cut or 0. `assert_cut_only` refuses a boost |
| Limiter ceiling | `-12.0` to `-0.1 dBFS` | Another ceiling is refused, and none that is higher than the present one is recommended |

They are the same as in the rest of the project; see the [safety invariants](guides/safety-invariants.md). The advisor recommends and switches
nothing.

- **The recommended level** is for the loudest segment with music, and all others move by the same dB. It keeps the NIOSH dose of the day
  below 100 % (`dose_100`) or 50 % (`dose_50`) and the level at the ear at 100 dBA or less.
- **The limiter goes down by the same dB.** It holds down peaks, not the average, so turn down the volume first. If -12 dBFS is not enough,
  `sufficient` is `false`, and `remaining_cut_db` has to come from the amplifier.
- **If the noise alone is too much**, no cut can help. Then `achievable` is `false`, `recommended_duration_min` is 0, and the advice is to
  leave the music off until there is less noise.

## Ambient presets

```sh
python3 -m garage_audio.hearing_safety_advisor --list-presets; echo "exit $?"
```

```text
Ambient presets:
  quiet_garage            45 dBA, peak  65 dB  closed garage, nothing running
  fan_hvac                62 dBA, peak  80 dB  fan, heater or air conditioner
  shop_vac                82 dBA, peak  98 dB  shop vacuum
  dust_collector          85 dBA, peak 100 dB  dust collector
  air_compressor          88 dBA, peak 106 dB  piston air compressor
  drill_press             86 dBA, peak 103 dB  drill press
  random_orbit_sander     90 dBA, peak 105 dB  random orbit sander
  router                  97 dBA, peak 113 dB  hand-held router
  table_saw               98 dBA, peak 115 dB  table saw while cutting
  miter_saw              100 dBA, peak 118 dB  miter saw while cutting
  planer                 101 dBA, peak 117 dB  thickness planer while cutting
  impact_wrench          102 dBA, peak 125 dB  pneumatic impact wrench
  angle_grinder          104 dBA, peak 122 dB  angle grinder on steel
  framing_nailer          99 dBA, peak 133 dB  pneumatic framing nailer
exit 0
```

The same with the time after which 100 % of the NIOSH dose is reached without hearing protection:

| Preset | Noise | Level | Peak | NIOSH limit reached after about |
|---|---|---|---|---|
| `quiet_garage` | Closed garage, nothing running | 45 dBA | 65 dB | More than a day |
| `fan_hvac` | Fan, heater or air conditioner | 62 dBA | 80 dB | More than a day |
| `shop_vac` | Shop vacuum | 82 dBA | 98 dB | 16 h |
| `dust_collector` | Dust collector | 85 dBA | 100 dB | 8 h |
| `air_compressor` | Piston air compressor | 88 dBA | 106 dB | 4 h |
| `drill_press` | Drill press | 86 dBA | 103 dB | 6 h 20 min |
| `random_orbit_sander` | Random orbit sander | 90 dBA | 105 dB | 2 h 31 min |
| `router` | Hand-held router | 97 dBA | 113 dB | 30 min |
| `table_saw` | Table saw while cutting | 98 dBA | 115 dB | 23.8 min |
| `miter_saw` | Miter saw while cutting | 100 dBA | 118 dB | 15 min |
| `planer` | Thickness planer while cutting | 101 dBA | 117 dB | 11.9 min |
| `impact_wrench` | Pneumatic impact wrench | 102 dBA | 125 dB | 9.4 min |
| `angle_grinder` | Angle grinder on steel | 104 dBA | 122 dB | 6 min |
| `framing_nailer` | Pneumatic framing nailer | 99 dBA | 133 dB | 18.9 min |

**These are typical values at the operator.** Real tools differ by 5 dB and more. A meter at your ear is better; then use `--ambient-spl` and
`--peak`.

## Examples

From here on, the assumptions and the safety note at the end of the output are left out. They are the same each time.

### Four hours of music at 86 dBA

```sh
python3 -m garage_audio.hearing_safety_advisor --music-spl 86 --duration 240; echo "exit $?"
```

```text
Hearing safety: WARN
Segments:
  session: 240 min, 86.0 dBA, 86.0 dBA at the ear, NIOSH dose 63.0 %
Day:
  NIOSH dose         63.0 %, TWA-8h 83.0 dBA
  OSHA PEL dose      0.0 %
  OSHA action level  57.4 %
  WHO week           40.0 % per day like this, 2.5 of them fit into a week's allowance
  Playback           240 min, at most 240 min
  Music below 100 %  87.9 dBA, cut 0.0 dB, limiter -1 dBFS
  Music below 50 %   84.9 dBA, cut -1.1 dB, limiter -2.1 dBFS
Checks:
  [warn] niosh_dose: The NIOSH dose of the day is 63.0 %, or 83.0 dBA over 8 hours.
  [pass] osha_pel: The OSHA permissible exposure is used to 0.0 %.
  [pass] osha_action_level: The OSHA action level is used to 57.4 %.
  [warn] sustained_level: The loudest segment has 86.0 dBA at the ear.
  [pass] peak: No peak level was given, so impulses are not judged.
  [pass] play_cap: 240 min of playback is inside the 4-hour play cap of Garage Audio (240 min).
Recommendations:
  - Turn the volume or a DSP gain down by at least 1.1 dB, to 84.9 dBA of music at the loudest. Then the dose of the day is below 50 % and the music is not above 100 dBA at the ear.
  - Without a cut, stop the music after 190 min instead.
  - With the cut, lower the limiter ceiling from -1 to -2.1 dBFS, so that peaks stay down too.
  - For long listening keep music and noise together at or below 85 dBA at the ear.
exit 0
```

One dB above the criterion for 4 hours is more than half of a day's dose. The exit status is 0, because it is only a warning.

### Four hours of music at 95 dBA

```sh
python3 -m garage_audio.hearing_safety_advisor --music-spl 95 --duration 240; echo "exit $?"
```

```text
Hearing safety: FAIL
Segments:
  session: 240 min, 95.0 dBA, 95.0 dBA at the ear, NIOSH dose 504.0 %
Day:
  NIOSH dose         504.0 %, TWA-8h 92.0 dBA
  OSHA PEL dose      100.0 %
  OSHA action level  200.0 %
  WHO week           320.0 % per day like this, 0.3 of them fit into a week's allowance
  Playback           240 min, at most 240 min
  Music below 100 %  87.9 dBA, cut -7.1 dB, limiter -8.1 dBFS
  Music below 50 %   84.9 dBA, cut -10.1 dB, limiter -11.1 dBFS
Checks:
  [fail] niosh_dose: The NIOSH dose of the day is 504.0 %, or 92.0 dBA over 8 hours.
  [fail] osha_pel: The OSHA permissible exposure is used to 100.0 %.
  [warn] osha_action_level: The OSHA action level is used to 200.0 %.
  [warn] sustained_level: The loudest segment has 95.0 dBA at the ear.
  [pass] peak: No peak level was given, so impulses are not judged.
  [pass] play_cap: 240 min of playback is inside the 4-hour play cap of Garage Audio (240 min).
Recommendations:
  - Turn the volume or a DSP gain down by at least 7.1 dB, to 87.9 dBA of music at the loudest. Then the dose of the day is below 100 % and the music is not above 100 dBA at the ear. For the careful target of 50 % it takes 10.1 dB.
  - Without a cut, stop the music after 47 min instead.
  - With the cut, lower the limiter ceiling from -1 to -8.1 dBFS, so that peaks stay down too.
  - For long listening keep music and noise together at or below 85 dBA at the ear.
exit 1
```

That is five daily doses. The OSHA PEL is just reached at the same time, which shows how far the two are apart.

### Table saw, then music

45 minutes at the table saw without hearing protection, then 3 hours of music with the fan on:

```sh
python3 -m garage_audio.hearing_safety_advisor --segment label=saw,duration=45,preset=table_saw --segment label=music,duration=180,music=82,preset=fan_hvac; echo "exit $?"
```

```text
Hearing safety: FAIL
Segments:
  saw: 45 min, 98.0 dBA, 98.0 dBA at the ear, NIOSH dose 189.0 %
  music: 180 min, 82.0 dBA, 82.0 dBA at the ear, NIOSH dose 18.9 %
Day:
  NIOSH dose         207.9 %, TWA-8h 88.2 dBA
  OSHA PEL dose      28.4 %
  OSHA action level  81.7 %
  WHO week           132.0 % per day like this, 0.8 of them fit into a week's allowance
  Playback           180 min, at most 240 min
  Music below 100 %  not possible, the noise alone is too much
  Music below 50 %   not possible, the noise alone is too much
Checks:
  [fail] niosh_dose: The NIOSH dose of the day is 207.9 %, or 88.2 dBA over 8 hours.
  [pass] osha_pel: The OSHA permissible exposure is used to 28.4 %.
  [pass] osha_action_level: The OSHA action level is used to 81.7 %.
  [warn] sustained_level: The loudest segment has 98.0 dBA at the ear.
  [pass] peak: The highest known peak is 115.0 dB, well below the impulse ceiling of 140 dB. The peaks of the music were not given.
  [pass] play_cap: 180 min of playback is inside the 4-hour play cap of Garage Audio (240 min).
Recommendations:
  - Wear hearing protection during: saw.
  - The noise without any music already makes 189.2 % of the daily NIOSH dose. Shorten it, quieten its source or wear hearing protection; do not drown it out with music.
  - No volume cut brings the day below 100 %. Less noise has to come first. Leave the music off until then, and never play for more than 240 min.
exit 1
```

The saw alone uses up almost two days, so no volume is low enough for the music. The same day with an earmuff of NRR 25 at the saw:

```sh
python3 -m garage_audio.hearing_safety_advisor --segment label=saw,duration=45,preset=table_saw,nrr=25,hpd=earmuff --segment label=music,duration=180,music=82,preset=fan_hvac; echo "exit $?"
```

```text
Hearing safety: WARN
Segments:
  saw: 45 min, 98.0 dBA, 89.0 dBA at the ear, NIOSH dose 23.6 %
  music: 180 min, 82.0 dBA, 82.0 dBA at the ear, NIOSH dose 18.9 %
Day:
  NIOSH dose         42.6 %, TWA-8h 81.3 dBA
  OSHA PEL dose      0.0 %
  OSHA action level  41.2 %
  WHO week           27.0 % per day like this, 3.7 of them fit into a week's allowance
  Playback           180 min, at most 240 min
  Music below 100 %  88.0 dBA, cut 0.0 dB, limiter -1 dBFS
  Music below 50 %   83.4 dBA, cut 0.0 dB, limiter -1 dBFS
Checks:
  [pass] niosh_dose: The NIOSH dose of the day is 42.6 %, or 81.3 dBA over 8 hours.
  [pass] osha_pel: The OSHA permissible exposure is used to 0.0 %.
  [pass] osha_action_level: The OSHA action level is used to 41.2 %.
  [warn] sustained_level: The loudest segment has 89.0 dBA at the ear.
  [pass] peak: The highest known peak is 115.0 dB, well below the impulse ceiling of 140 dB. The peaks of the music were not given.
  [pass] play_cap: 180 min of playback is inside the 4-hour play cap of Garage Audio (240 min).
Recommendations:
  - The protection still leaves more than 85 dBA during: saw. Check the fit, wear earplugs under earmuffs, or keep further away.
exit 0
```

Now the day is below 50 %, and the music can stay as it is. The warning is left because 89 dBA at the ear is still loud.

### JSON

The report is long, so this prints only a part of it:

```sh
python3 -m garage_audio.hearing_safety_advisor --music-spl 95 --duration 240 --json | python3 -c 'import json, sys; report = json.load(sys.stdin); print(json.dumps({"status": report["status"], "totals": report["totals"], "dose_100": report["playback"]["dose_100"]}, indent=2))'
```

```text
{
  "status": "fail",
  "totals": {
    "duration_min": 240.0,
    "max_effective_spl_dba": 95.0,
    "max_peak_spl_db": null,
    "niosh_dose_pct": 503.96842,
    "niosh_twa_dba": 92.0,
    "osha_pel_dose_pct": 100.0,
    "osha_pel_twa_dba": 90.0,
    "osha_al_dose_pct": 200.0,
    "osha_al_twa_dba": 90.0
  },
  "dose_100": {
    "target_dose_pct": 100.0,
    "achievable": true,
    "exact_max_music_spl_dba": 88.0,
    "max_music_spl_dba": 87.9,
    "exact_cut_db": -7.0,
    "cut_db": -7.1,
    "limiter": {
      "current_dbfs": -1.0,
      "wanted_dbfs": -8.1,
      "recommended_dbfs": -8.1,
      "sufficient": true,
      "remaining_cut_db": 0.0
    },
    "max_playback_min": 47.0
  }
}
```

### An invalid value

```sh
python3 -m garage_audio.hearing_safety_advisor --music-spl nan --duration 60; echo "exit $?"
python3 -m garage_audio.hearing_safety_advisor --segment music=80,duration=0 --json 2>/dev/null; echo "exit $?"
```

```text
error: music_spl_dba: must be a finite number from 0 to 140 dBA
exit 2
{
  "code": "invalid_argument",
  "message": "segments[0].duration_min: must be a finite number from 0.01 to 1440 min"
}
exit 2
```

## Python

Run the example from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after it is its output.

```python
from garage_audio import hearing_safety_advisor as advisor

report = advisor.audit_hearing_safety(segments=[
    {'label': 'router', 'duration_min': 20, 'ambient_preset': 'router', 'nrr': 27},
    {'label': 'music', 'duration_min': 240, 'music_spl_dba': 88, 'ambient_spl_dba': 62},
], limiter_dbfs=-1).to_dict()
plan = report['playback']['dose_100']
print(report['status'], report['totals']['niosh_dose_pct'], '%')
print('cut', plan['cut_db'], 'dB, limiter', plan['limiter']['recommended_dbfs'], 'dBFS')
for text in report['recommendations']:
    print('*', text)

print(advisor.niosh_allowed_hours(94), advisor.osha_pel_allowed_hours(95), advisor.osha_pel_allowed_hours(85))
print(round(advisor.combine_spl_db(80, 80), 2), advisor.derate_nrr(25), advisor.derate_nrr(25, 'osha', 'dual', 33))
for call in (lambda: advisor.assert_cut_only(3), lambda: advisor.niosh_dose_pct(True, 8)):
    try:
        call()
    except advisor.HearingSafetyAdvisorError as error:
        print(advisor.error_payload(error))
```

```text
fail 106.866216 %
cut -0.4 dB, limiter -1.4 dBFS
* The protection still leaves more than 85 dBA during: router. Check the fit, wear earplugs under earmuffs, or keep further away.
* Turn the volume or a DSP gain down by at least 0.4 dB, to 87.6 dBA of music at the loudest. Then the dose of the day is below 100 % and the music is not above 100 dBA at the ear. For the careful target of 50 % it takes 3.7 dB.
* Without a cut, stop the music after 223 min instead.
* With the cut, lower the limiter ceiling from -1 to -1.4 dBFS, so that peaks stay down too.
* For long listening keep music and noise together at or below 85 dBA at the ear.
1.0 4.0 None
83.01 9.0 18.0
{'code': 'unsafe_gain', 'message': 'cut_db: must be a finite cut of 0 dB or less'}
{'code': 'invalid_argument', 'message': 'level_dba: must be a finite number from -300 to 300 dBA'}
```

| Function | What it does |
|---|---|
| `audit_hearing_safety(...)` | Judges a day and returns a frozen `HearingSafetyReport`. Its `to_dict()` is the [report](#report) |
| `make_segment(...)` | A `NoiseSegment` from the Python names [above](#command-line). `segments` takes these or plain dicts |
| `niosh_allowed_hours(level_dba)` | T_max in hours. Also `osha_pel_allowed_hours` and `osha_al_allowed_hours`, which return `None` below their threshold |
| `niosh_dose_pct(level_dba, hours)` | The dose in %. Also `osha_pel_dose_pct`, `osha_al_dose_pct` and `who_weekly_pct` |
| `niosh_twa_dba(dose_pct)` | The TWA in dBA. Also `osha_pel_twa_dba` and `osha_al_twa_dba` |
| `combine_spl_db(*levels)` | The [sum](#adding-levels) of levels |
| `derate_nrr(nrr, derating='osha', hpd_type=None, nrr_earplug=None)` | The [attenuation](#hearing-protection) in dB |
| `plan_limiter(limiter_dbfs, cut_db)` | The ceiling that follows a cut |
| `clamp_limiter(limiter_dbfs)` | The nearest ceiling from -12.0 to -0.1 dBFS |
| `assert_cut_only(cut_db)` | Returns the cut, or raises if it is above 0 dB |
| `list_presets()` | The [presets](#ambient-presets) |
| `error_payload(error)` | Turns a refusal into `{"code", "message"}` |

## Report

| Field | Meaning |
|---|---|
| `schema_version`, `kind` | 1 and `hearing_safety_audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `status`, `ok` | `pass`, `warn` or `fail`. `ok` is `false` only for `fail` |
| `inputs` | `limiter_dbfs` as used |
| `segments` | Each with its inputs, levels, protection, peak and doses |
| `totals` | Duration, highest level at the ear, highest peak, and the doses and TWAs of the day |
| `who` | `weekly_pct`, the share of a week's allowance, and `sessions_per_week`, how many such days fit into it |
| `playback` | The music: duration, [play cap](#hard-safety-bounds), and the plans `dose_100` and `dose_50`. `null` without music |
| `checks` | Each with `name`, `status` and `message` |
| `recommendations` | What to do |
| `warnings`, `violations` | The messages that warn or fail |
| `assumptions`, `safety_note` | What the numbers rest on, and what the report is not |

`recommended_duration_min` in `playback` is the time **after the cut** of `dose_100`. `max_playback_min` in each plan is the time without a cut.

### Status rules

| Check | Fails | Warns |
|---|---|---|
| `niosh_dose` | From 100 % | From 50 % |
| `osha_pel` | From 100 % | |
| `osha_action_level` | | From 100 % |
| `sustained_level`, at the ear | Above 100 dBA | Above 85 dBA |
| `peak` | From 140 dB | From 130 dB |
| `play_cap`, only with music | | Above 240 min |

The worst check decides the status. Values are rounded to 6 decimals and judged as reported.

## Input limits and errors

All limits are inclusive:

| Value | From | To |
|---|---|---|
| `music_spl_dba`, `ambient_spl_dba` | 0 dBA | 140 dBA |
| `peak_spl_db` | 0 dB | 194 dB |
| `duration_min`, also of the whole day | 0.01 min | 1440 min |
| `nrr`, `nrr_earplug` | 0 dB | 40 dB |
| `limiter_dbfs` | -12.0 dBFS | -0.1 dBFS |
| `segments` | 1 | 100 |
| `label` | 1 character | 80 characters |

Whatever is invalid raises `HearingSafetyAdvisorError`, a `ValueError` with a `message` and a `code`. The message starts with the name of the
value. NaN, infinities, `True` and `"85"` are not numbers. A session of 0 minutes is refused, while the dose functions take 0 hours and
return 0.

| `code` | When |
|---|---|
| `invalid_argument` | A wrong type, NaN, an infinity, a value outside the table or an unknown name |
| `missing_field` | A required value is missing |
| `conflict` | Two values that exclude each other, such as `segments` and a single session, or a preset and an ambient level |
| `unknown_field` | An unknown argument or field of a segment |
| `unsafe_gain` | Only for a cut: a value above 0 dB, or no finite number |

The command prints the message to the standard error, and with `--json` also the code and the message to the standard output. An option that
argparse itself refuses, such as `--music-spl abc`, gives only the line on the standard error.

## Limitations

- **The levels are what you state.** Phone apps are often off by several dB. Measure at the ear, in dBA, as an average (LAeq).
- **The rest of the day counts as silent.** Add work, traffic, concerts and headphones as segments.
- **The dose is for one day of a working life of 5 days a week.** Seven such days a week are more than the limits assume.
- **Hearing protection is only an estimate.** The fit matters more than the label.
- **The peaks of the music are unknown** unless you give them.
- **OSHA rules are more than the dose.** The advisor does not check them, and other countries have other limits.
- **It judges ears, not whether you hear warnings.** The [noise floor advisor](noise-floor-advisor.md) asks for the music to be paused from
  80 dBA of workshop noise. Follow that, even if the dose here is a `pass`.

## Tests

```sh
PYTHONPATH=. python3 -B -m unittest tests/hearing_safety_advisor.py
```

260 tests have to pass.

The tests are synthetic: they open no device and no network connection.

## Related pages

- [Noise floor advisor](noise-floor-advisor.md): workshop noise, and when to pause the music
- [Limiter advisor](limiter-advisor.md) and [gain staging](gain-staging.md): where the cut and the ceiling belong
- [Loudness planner](loudness-planner.md): sound that stays balanced at a lower volume
- [Listening test advisor](listening-test-advisor.md): level and duration of comparisons
- [Headphone and workbench monitoring](guides/headphone-and-workbench-monitoring.md): music close to the ear
- [Safety invariants](guides/safety-invariants.md): the rules that every part of this project keeps
