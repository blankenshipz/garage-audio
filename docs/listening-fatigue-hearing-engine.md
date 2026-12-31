# Listening fatigue and hearing engine

A dust collector, a table saw and four hours of music all draw on one noise budget: your ears. This engine adds the day up, says how much music
is left, finds what makes a system tiring to listen to, and writes a protective CamillaDSP configuration that can only cut, never boost.

Your first answer is one command away, with no hardware and nothing to install beyond Python and this repository:

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine analyze --preset morning-workshop-background
```

**It is read-only.** It opens no audio device, writes no file and applies no setting. **It is not a measurement and not medical advice:** it
calculates with the levels that you state. If your ears ring or sound feels dull, stop and rest them. If it does not go away, see a doctor.

## What it finds

| Question | How it is judged |
|---|---|
| Is the day too loud? | NIOSH and OSHA dose of all segments together, music and tools added as energy |
| How much music is left? | Minutes at your target level and the highest safe level, never above 240 min of music a day |
| Is the sound harsh? | How far 2 to 5 kHz is above the target slope: WARN from 3 dB, FAIL from 6 dB |
| Is the music too dense? | Crest factor, peak minus RMS: WARN below 8 dB, FAIL below 3 dB |
| Does the bass hide the real level? | dBC minus dBA: WARN from 10 dB, FAIL above 15 dB |
| What would protect me? | A volume cut, a lower limiter and EQ cuts, as a linted CamillaDSP configuration |

The dose formulas come from the standards. The limits for harshness, crest factor and bass are practical values of this engine. The
fatigue index, 0 to 100, is only for comparisons and never changes the verdict.

## Quick start

Run everything from the root of the repository. First see which days are built in:

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine presets
```

```text
PASS  morning-workshop-background   Quiet background music at the bench
WARN  woodshop-dust-collector-day   Woodworking with a dust collector, saw and router
WARN  high-spl-garage-party         Party with subwoofer
WARN  harsh-horn-tweeter-fatigue    Bi-amped horn speakers with a hot upper midrange
WARN  home-gym-hiit-session         Loud and compressed workout playlist
PASS  driveway-open-door-session    Open garage door, listening in the driveway
PASS  late-night-low-level          Low level after the neighbors went to bed
PASS  biamp-critical-listening      Active two-way speakers, short critical session
FAIL  unsafe-overdose-violation     Counterexample: far too loud for far too long

Ambient presets (dBA): quiet_garage 45, fan_hvac 62, open_door_street 60, shop_vac 82, dust_collector 85, drill_press 86, air_compressor 88, random_orbit_sander 90, router 97, table_saw 98, miter_saw 100, planer 101, impact_wrench 102, angle_grinder 104
```

**Try the preset that is closest to your garage.** This is the quiet one:

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine analyze --preset morning-workshop-background
```

```text
PASS: Quiet background music at the bench
Checks:
  PASS    niosh_dose          0.92 %    within
  PASS    osha_pel_dose       0.00 %    within
  PASS    osha_al_dose        0.00 %    within
  PASS    spl                68.97 dBA  low
  PASS    bass_ratio          6.00 dB   moderate_bass
  PASS    harshness           0.01 dB   smooth
  PASS    crest_factor       14.00 dB   dynamic
  PASS    driver_heat        68.00 dBA  low
Segments:
  bench work: 180 min at 69.0 dBA, NIOSH 0.92 %, OSHA PEL 0.00 %, OSHA AL 0.00 %
Music: 180 of 240 min
More music at 80 dBA: 60.0 min (below 100 %), 60.0 min (below 50 %)
Highest music level: 89.20 dBA (below 100 %), 86.20 dBA (below 50 %)
Fatigue index: 1.6 of 100
Protection: limiter -1 dBFS, volume 0.0 dB
Read-only: nothing was changed. Stated values are judged; this is no measurement and no medical advice. If your ears ring or sound feels dull, stop and rest them.
```

`More music` counts the minutes that can be added to the day at the target level, in a quiet garage. `Highest music level` is one level for
all music of the day. Both are limits, not targets.

## Walkthroughs

### A woodshop day

An hour of dust collector, 6 minutes at the table saw, 3 minutes with the router and an afternoon of assembly with music:

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine budget --preset woodshop-dust-collector-day
```

```text
WARN: Woodworking with a dust collector, saw and router
Checks:
  WARN    niosh_dose         51.76 %    elevated
  PASS    osha_pel_dose       5.44 %    within
  PASS    osha_al_dose       23.38 %    within
  WARN    spl                98.00 dBA  high
Segments:
  dust collector: 60 min at 85.0 dBA, NIOSH 12.50 %, OSHA PEL 0.00 %, OSHA AL 12.50 %
  table saw cuts: 6 min at 98.0 dBA, NIOSH 25.20 %, OSHA PEL 3.79 %, OSHA AL 7.58 %
  router pass: 3 min at 97.0 dBA, NIOSH 10.00 %, OSHA PEL 1.65 %, OSHA AL 3.30 %
  assembly with music: 150 min at 76.2 dBA, NIOSH 4.06 %, OSHA PEL 0.00 %, OSHA AL 0.00 %
Music: 150 of 240 min
More music at 80 dBA: 90.0 min (below 100 %), 0.0 min (below 50 %)
Highest music level: 87.20 dBA (below 100 %), 73.40 dBA (below 50 %)
Advice: For half of the NIOSH dose, keep the music at 73.4 dBA or less.
Advice: Wear hearing protection at tools above 85 dBA; it is not counted here.
Read-only: nothing was changed. Stated values are judged; this is no measurement and no medical advice. If your ears ring or sound feels dull, stop and rest them.
```

Six minutes at the saw cost twice as much as an hour of dust collector and six times as much as the whole afternoon of music. Turning the
music down hardly helps here; hearing protection at the saw does. The engine does not count its effect. The
[hearing safety advisor](hearing-safety-advisor.md) does.

**Now run your own day.** Save it as `my-day.json`:

```json
{
  "label": "Saturday in the shop",
  "target_dba": 78,
  "segments": [
    {"label": "table saw", "duration_min": 10, "ambient_preset": "table_saw"},
    {"label": "sanding", "duration_min": 20, "ambient_spl_dba": 88},
    {"label": "finishing with music", "duration_min": 120, "music_spl_dba": 76, "ambient_preset": "fan_hvac"}
  ]
}
```

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine budget --input my-day.json
```

```text
WARN: Saturday in the shop
Checks:
  WARN    niosh_dose         53.58 %    elevated
  PASS    osha_pel_dose       6.32 %    within
  PASS    osha_al_dose       18.95 %    within
  WARN    spl                98.00 dBA  high
Segments:
  table saw: 10 min at 98.0 dBA, NIOSH 42.00 %, OSHA PEL 6.32 %, OSHA AL 12.63 %
  sanding: 20 min at 88.0 dBA, NIOSH 8.33 %, OSHA PEL 0.00 %, OSHA AL 6.32 %
  finishing with music: 120 min at 76.2 dBA, NIOSH 3.25 %, OSHA PEL 0.00 %, OSHA AL 0.00 %
Music: 120 of 240 min
More music at 78 dBA: 120.0 min (below 100 %), 0.0 min (below 50 %)
Highest music level: 87.90 dBA (below 100 %), - dBA (below 50 %)
Advice: Wear hearing protection at tools above 85 dBA; it is not counted here.
Read-only: nothing was changed. Stated values are judged; this is no measurement and no medical advice. If your ears ring or sound feels dull, stop and rest them.
```

Without a file, give the segments as options:

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine budget --segment "table saw,duration_min=10,ambient_preset=table_saw" --segment "finishing,duration_min=120,music_spl_dba=76"
```

### A home-gym HIIT session

Workout playlists are often loud and heavily compressed. The dose of 45 minutes is modest, but the sound still tires:

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine analyze --preset home-gym-hiit-session
```

```text
WARN: Loud and compressed workout playlist
Checks:
  PASS    niosh_dose         18.80 %    within
  PASS    osha_pel_dose       0.00 %    within
  PASS    osha_al_dose       14.23 %    within
  WARN    spl                88.01 dBA  high
  PASS    bass_ratio          9.00 dB   moderate_bass
  WARN    harshness           3.50 dB   forward
  WARN    crest_factor        5.50 dB   heavily_compressed
  PASS    driver_heat        88.00 dBA  low
Segments:
  intervals: 45 min at 88.0 dBA, NIOSH 18.80 %, OSHA PEL 0.00 %, OSHA AL 14.23 %
Music: 45 of 240 min
More music at 80 dBA: 195.0 min (below 100 %), 195.0 min (below 50 %)
Highest music level: 95.20 dBA (below 100 %), 92.20 dBA (below 50 %)
Fatigue index: 42.7 of 100
Protection: limiter -2 dBFS, volume 0.0 dB
  EQ Peaking 3200 Hz, Q 1, -3.5 dB
  EQ Highshelf 8000 Hz, Q 0.7, -1.5 dB
Advice: Cut 2 to 5 kHz as in relief_eq; never boost the rest instead.
Advice: Choose less compressed tracks or take breaks; dense music never pauses.
Read-only: nothing was changed. Stated values are judged; this is no measurement and no medical advice. If your ears ring or sound feels dull, stop and rest them.
```

The crest factor of 5.5 dB means that the music never pauses. Try less compressed tracks before you turn anything up, and keep the coach or
timer audible at a lower level.

### A garage party with a subwoofer

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine analyze --preset high-spl-garage-party
```

```text
WARN: Party with subwoofer
Checks:
  WARN    niosh_dose         84.63 %    elevated
  PASS    osha_pel_dose      16.65 %    within
  PASS    osha_al_dose       55.58 %    within
  WARN    spl                92.07 dBA  high
  WARN    bass_ratio         13.00 dB   heavy_sub_bass
  PASS    harshness           2.00 dB   smooth
  WARN    crest_factor        7.50 dB   compressed
  PASS    driver_heat        92.00 dBA  low
Segments:
  warm-up: 120 min at 84.2 dBA, NIOSH 20.64 %, OSHA PEL 0.00 %, OSHA AL 22.28 %
  peak hour: 60 min at 92.1 dBA, NIOSH 64.00 %, OSHA PEL 16.65 %, OSHA AL 33.30 %
Music: 180 of 240 min
More music at 80 dBA: 60.0 min (below 100 %), 0.0 min (below 50 %)
Highest music level: 89.10 dBA (below 100 %), 86.00 dBA (below 50 %)
Fatigue index: 66.2 of 100
Protection: limiter -3 dBFS, volume 0.0 dB
  EQ Highshelf 8000 Hz, Q 0.7, -1.5 dB
  EQ Lowshelf 100 Hz, Q 0.7, -3 dB
Advice: For half of the NIOSH dose, keep the music at 86.0 dBA or less.
Advice: Turn the subwoofer down: dBA hides how much bass there is.
Advice: Choose less compressed tracks or take breaks; dense music never pauses.
Read-only: nothing was changed. Stated values are judged; this is no measurement and no medical advice. If your ears ring or sound feels dull, stop and rest them.
```

dBC is 13 dB above dBA here. A phone app that shows only dBA hides that much bass. One more hour like the peak hour would end above the
daily NIOSH limit, so plan a quiet corner and a quieter last hour. Compare the party with a calm evening:

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine compare --preset high-spl-garage-party --preset late-night-low-level
```

```text
PASS: Party with subwoofer -> Low level after the neighbors went to bed
Result: safer (WARN -> PASS)
  niosh_dose         84.63 ->      0.02 %   (-84.61)
  osha_pel_dose      16.65 ->      0.00 %   (-16.65)
  osha_al_dose       55.58 ->      0.00 %   (-55.58)
  spl                92.07 ->     55.04 dBA (-37.03)
  bass_ratio         13.00 ->      4.00 dB  (-9.00)
  harshness           2.00 ->     -1.00 dB  (-3.00)
  crest_factor        7.50 ->     15.00 dB  (+7.50)
  fatigue_index      66.20 ->      0.00     (-66.20)
Read-only: nothing was changed. Stated values are judged; this is no measurement and no medical advice. If your ears ring or sound feels dull, stop and rest them.
```

### Late at night

At 55 dBA the dose is close to zero, and the preset keeps the limiter at its lowest value, -12 dBFS, so that a wrong setting in the player
gets less loud. The amplifier can still make it loud:

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine analyze --preset late-night-low-level
```

Quiet music sounds thin because the ear hears less bass at low levels. Do not answer with a boost: the
[loudness planner](loudness-planner.md) shows how to balance quiet sound without one.

### A harsh horn tweeter in a bi-amped system

This system is not loud, 82 dBA, but 2 to 5 kHz is 4.6 dB above the target slope. That is the "I want to turn it off after an hour" sound.
The engine cuts at the highest point, 3150 Hz, and keeps the tweeter behind its high-pass and a limiter:

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine dsp-config --preset harsh-horn-tweeter-fatigue
```

```yaml
# Made by garage_audio.listening_fatigue_hearing_engine. It was not applied.
# Replace both device names, keep every gain at 0 dB or below and keep the limiter last.
# Start with the amplifiers turned down.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 4
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  relief_1:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 3150.0
      q: 1.0
      gain: -4.6
  tweeter_highpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyHighpass"
      freq: 1500.0
      order: 4
  woofer_lowpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyLowpass"
      freq: 1500.0
      order: 4
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
mixers:
  outputs:
    channels:
      in: 2
      out: 4
    labels: ["tweeter_left", "tweeter_right", "woofer_left", "woofer_right"]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: 0.0
      - dest: 3
        sources:
          - channel: 1
            gain: 0.0
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["relief_1"]
  - type: "Mixer"
    name: "outputs"
  - type: "Filter"
    channels: [0, 1]
    names: ["tweeter_highpass", "output_limiter"]
  - type: "Filter"
    channels: [2, 3]
    names: ["woofer_lowpass", "output_limiter"]
```

**Generate one for your system and check it before you use it:**

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine dsp-config --preset harsh-horn-tweeter-fatigue --tweeter-hpf-hz 1800 > protection.yml
camilladsp --check protection.yml
```

1. Set the tweeter high-pass to what the maker of the driver allows. 800 Hz is only the lowest value that the engine accepts.
2. Replace both device names.
3. Start with the amplifiers turned down, and check with a quiet signal that each output feeds the right driver.
4. Listen for a few days, then run `analyze` again with a new spectrum.

The engine has already linted the configuration with the [DSP linter](dsp-linter.md), and refuses to print one that does not pass without
warnings. `Limiter` clips peaks in the digital signal. It does not know the sound level at your ear.

## NIOSH and OSHA

| | NIOSH REL | OSHA PEL | OSHA action level |
|---|---|---|---|
| Criterion level for 8 hours | 85 dBA | 90 dBA | 85 dBA |
| Exchange rate, which halves the time | 3 dB | 5 dB | 5 dB |
| Levels that count | all | 90 dBA and more | 80 dBA and more |
| Allowed hours | 8 / 2^((L - 85) / 3) | 8 / 2^((L - 90) / 5) | 8 / 2^((L - 85) / 5) |
| Verdict | WARN from 50 %, FAIL from 100 % | FAIL from 100 % | WARN from 100 % |

100 % of the action level here is the same exposure as the 50 % dose in 29 CFR 1910.95. Allowed minutes per day at one level:

| Level | NIOSH REL | OSHA PEL | OSHA action level |
|---|---|---|---|
| 80 dBA | 1523.9 | not counted | 960.0 |
| 82 dBA | 960.0 | not counted | 727.5 |
| 85 dBA | 480.0 | not counted | 480.0 |
| 88 dBA | 240.0 | not counted | 316.7 |
| 90 dBA | 151.2 | 480.0 | 240.0 |
| 91 dBA | 120.0 | 417.9 | 208.9 |
| 94 dBA | 60.0 | 275.7 | 137.8 |
| 95 dBA | 47.6 | 240.0 | 120.0 |
| 97 dBA | 30.0 | 181.9 | 90.9 |
| 100 dBA | 15.0 | 120.0 | 60.0 |
| 105 dBA | 4.7 | 60.0 | 30.0 |
| 110 dBA | 1.5 | 30.0 | 15.0 |

NIOSH counts every level here, without a threshold, which is the cautious choice. It is the one to follow: no OSHA
limit is stricter from 85 dBA up. Independent of the dose, the level at the ear gives WARN above 85 dBA and FAIL above 100 dBA. OSHA rules for employers ask for more
than a dose; this page does not replace them.

## Safety bounds

All bounds are inclusive. A value outside is refused with exit code 2, not corrected.

| Value | Allowed |
|---|---|
| Limiter | -12.0 to -0.1 dBFS |
| Gain of every EQ filter and shelf | 0.0 dB or less |
| Q of a shelf | 0.7071 or less, because a steeper shelf boosts next to its corner even with a negative gain |
| Measurement sweep | -12.0 dBFS or less |
| Direct driver identification | -20.0 dBFS or less |
| Bi-amp tweeter high-pass | 800.0 Hz or more |
| Subwoofer delay | 0.0 to 20.0 ms |
| Music | 240 min or less, per segment and per day |
| Day | 1440 min or less, 1 to 100 segments |

The generated limiter is never above the one you stated. The same rules hold in the whole project, see
[Safety invariants](guides/safety-invariants.md).

## Command reference

```text
python3 -m garage_audio.listening_fatigue_hearing_engine COMMAND [options]
```

| Command | What it does | Base |
|---|---|---|
| `analyze` | Dose, level, bass, harshness, dynamics and the advised protection | `--preset NAME`, `--input FILE` or `--all` |
| `budget` | Only the dose, and the music that is left | the same |
| `dsp-config` | The CamillaDSP configuration as YAML | the same |
| `compare` | Two days next to each other | `--preset` twice, `--input FILE` with `before` and `after`, or `--all` |
| `presets` | The built-in days and tool levels | `--preset NAME` or `--all` for the full profiles |
| `thresholds` | Every limit and threshold | none |

Every command takes `--json` and `--help`. `--input -` reads from stdin. `--all` cannot be combined with other values.

| Option | Commands |
|---|---|
| `--segment LABEL,name=value,...`, repeatable | `analyze`, `budget`, `dsp-config` |
| `--music-spl-dba`, `--ambient-spl-dba` or `--ambient-preset`, and `--duration-min`, for a day with one segment | the same |
| `--target-dba`, 80 by default | the same |
| `--measured-dba` with `--measured-dbc` | `analyze`, `dsp-config` |
| `--crest-factor-db`, or `--peak-dbfs` with `--rms-dbfs` | `analyze`, `dsp-config` |
| `--harshness-excess-db`; a `spectrum` is only possible in the JSON | `analyze`, `dsp-config` |
| `--layout stereo`, `2.1` or `biamp`, and `--sample-rate-hz` | `analyze`, `dsp-config` |
| `--limiter-dbfs`, `--sweep-dbfs`, `--identify-dbfs`, `--peq TYPE:FREQ:Q:GAIN` (repeatable) | `analyze`, `dsp-config` |
| `--tweeter-hpf-hz`, only for `biamp` | `analyze`, `dsp-config` |
| `--sub-lpf-hz`, `--subsonic-hz`, `--sub-delay-ms`, only for `2.1` | `analyze`, `dsp-config` |

`--sweep-dbfs` and `--identify-dbfs` are only checked against their bounds. This engine plays nothing.

All limits at a glance:

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine thresholds
```

```text
dose:
  niosh_rel: criterion_dba=85, criterion_hours=8, exchange_db=3, threshold_dba=none, warn_pct=50, fail_pct=100
  osha_pel: criterion_dba=90, criterion_hours=8, exchange_db=5, threshold_dba=90, warn_pct=none, fail_pct=100
  osha_action_level: criterion_dba=85, criterion_hours=8, exchange_db=5, threshold_dba=80, warn_pct=100, fail_pct=none
spl_dba:
  warn_above: 85.0
  fail_above: 100.0
bass_ratio_db:
  moderate_from: 5.0
  warn_from: 10.0
  fail_above: 15.0
harshness_excess_db:
  warn_from: 3.0
  fail_from: 6.0
crest_factor_db:
  dynamic_from: 12.0
  warn_below: 8.0
  heavily_compressed_below: 6.0
  fail_below: 3.0
driver_heat_dba:
  warn_from: 100.0
  warn_from_if_compressed: 95.0
safety:
  limiter_min_dbfs: -12.0
  limiter_max_dbfs: -0.1
  eq_gain_max_db: 0.0
  shelf_q_max: 0.7071
  sweep_max_dbfs: -12.0
  identify_max_dbfs: -20.0
  tweeter_hpf_min_hz: 800.0
  sub_delay_min_ms: 0.0
  sub_delay_max_ms: 20.0
  playback_max_min: 240.0
input:
  max_bytes: 1048576
  max_depth: 32
  max_segments: 100
```

### Exit codes

| Code | Meaning |
|---|---|
| 0 | PASS or WARN; for `dsp-config`, the configuration was made |
| 1 | FAIL; for `compare`, of the second day; for `--all`, of any preset |
| 2 | Invalid input or wrong usage |
| 130 | Stopped with Ctrl-C |

A reader that stops early, such as `head`, changes no exit code and causes no message.

### Errors

A refused value gives one line on stderr that starts with the name of the value. With `--json` it is an object on stdout instead, and stderr
stays empty. Wrong usage, such as an unknown option or a text for a number, always is one line on stderr.

```sh
python3 -m garage_audio.listening_fatigue_hearing_engine analyze --preset late-night-low-level --limiter-dbfs 0 --json
```

```json
{
  "error": {
    "code": "invalid_argument",
    "message": "dsp.limiter_dbfs: must be a finite number from -12 to -0.1 dBFS"
  }
}
```

`code` is `invalid_argument`, `missing_field`, `unknown_field`, `conflict`, `invalid_input` (no valid JSON), `input_unreadable`,
`no_safe_level` (the tools alone are too loud, so there is no configuration), `lint_failed` or `output_failed`, which is always on stderr.
Input is UTF-8 JSON of at most 1 MiB and 32 levels. Names that are there twice, NaN, infinities, and booleans or texts in place of
numbers are refused.

### Python

```python
from garage_audio.listening_fatigue_hearing_engine import analyze, get_preset

report = analyze(get_preset('home-gym-hiit-session'))
print(report['verdict'], report['fatigue_index'])
```

`budget`, `compare` and `dsp_config` work the same way. An invalid value raises `FatigueEngineError`.

## Which hearing tool to use

The [hearing safety advisor](hearing-safety-advisor.md) and this engine share the dose formulas.

| You want | Use |
|---|---|
| The effect of earmuffs or plugs, peaks, or a weekly allowance | [Hearing safety advisor](hearing-safety-advisor.md) |
| Why a system is tiring: harshness, compression, bass ratio | This engine |
| A protective CamillaDSP configuration | This engine |

## Limits of this engine

- **The levels are what you state.** Phone apps are often off by several dB. Measure at the ear, as an average over some minutes.
- **The tool levels are typical values.** Your saw may be louder.
- **Time that you do not list counts as silent.** Add work, traffic and headphones.
- **A dose below 100 % does not protect everyone.** Children and people with hearing damage need lower levels.

## Contribute

**Try a preset, run `budget` on your own day, then generate and check a protection configuration.** Then tell us what you found:

- Is a tool level wrong, or your tool missing? Open an [issue](https://github.com/blankenshipz/garage-audio/issues) with the measured dBA,
  the distance and the meter.
- Do you have a preset for another kind of day? Send a [pull request](https://github.com/blankenshipz/garage-audio/pulls). Read
  [CONTRIBUTING](../CONTRIBUTING.md) first.

The outputs on this page are checked by the tests:

```sh
python3 -m unittest tests/listening_fatigue_hearing_engine.py
```
