# Real-world use-case cookbook

Six recipes for using Garage Audio with an AI agent and the offline `garage-audio` command, without putting speakers at
risk. Each one has a goal, a situation, commands you can copy, what the agent does, what stays with you, and safety notes.

These are intended uses, not reports of results. Most of this has been tested with fakes and synthetic data only
([status](../../README.md#status)). A plan is a prediction: measure again to see what the room really does.

**The planners play nothing and apply nothing.** They write nothing either, with these exceptions: `tune` stores its session
and profiles, `bundle export` writes one new file, and `bundle import` and `rollback` change stored records after a backup.
A file such as `plan.json` below exists only because the shell saves the output there.

| Recipe | Goal |
|---|---|
| [1. Set up a 2.1 garage or workshop system](#1-set-up-a-21-garage-or-workshop-system) | Safe levels, the right DAC channels, a checked crossover, cut-only EQ |
| [2. Even out the bass with several subs](#2-even-out-the-bass-with-several-subs) | Bass that is more alike at every seat |
| [3. Listen late at night without losing the bass](#3-listen-late-at-night-without-losing-the-bass) | Quiet, but not thin; and it stops by itself |
| [4. Play two rooms in step](#4-play-two-rooms-in-step) | No echo between the garage and the kitchen |
| [5. Check the microphone and the sweeps before any EQ](#5-check-the-microphone-and-the-sweeps-before-any-eq) | No correction built on a bad measurement |
| [6. Move settings between rooms or shops](#6-move-settings-between-rooms-or-shops) | One tuning, several systems, and a way back |

[Rules that hold in every recipe](#rules-that-hold-in-every-recipe) are at the end.

## Before you start

You need a checkout and Python 3.13 or newer, but no audio hardware. If `garage-audio` is
[not installed](cli.md#getting-the-command), write `PYTHONPATH=. python3 -B -m garage_audio.cli` in its place. Or run this
once in the checkout. It defines the command for this terminal and moves to a practice directory, so that the example files
stay out of the repository:

```sh
export PYTHONPATH="$PWD"
garage-audio() { python3 -B -m garage_audio.cli "$@"; }
mkdir -p ../garage-audio-practice
cd ../garage-audio-practice
```

- **Every block works on its own** and creates the files it needs. The numbers in those files are made up: replace them with
  your own.
- **A failed check or audit exits with 1. That is intended**, so that a script or an agent stops there.
- Add `--json` to any command for output that an agent can read.

"What the agent does" names tools of two servers: the [Garage Audio MCP server](mcp.md#garage-audio-mcp), where names with
a dot, such as `sync.plan`, are operations of the tool `garage_operation`, and the [ops MCP server](mcp.md#ops-mcp). An
agent with a shell can also run the commands themselves.

## 1. Set up a 2.1 garage or workshop system

**Goal:** a stereo pair and a subwoofer that play at safe levels, from the right outputs, with a checked crossover.

**Situation:** a DAC with four outputs, a power amplifier, two passive speakers and a ported sub. The bass booms near
50 Hz.

### Match the DAC to the amplifier

```sh
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.4
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.4 --analog-pad-db -4
```

The first line finds a problem, the second shows that a 4 dB pad solves it:

```text
  Amplifier input  1.400 Vrms (+5.14 dBu) for full power: CLIPS from -3.10 dBFS up (3.10 dB too much)
```

```text
  Amplifier input  1.400 Vrms (+5.14 dBu) for full power: no clipping, 0.90 dB of margin
```

`analyze` exits with 0 in both cases, because it calculates and does not judge. `audit` judges. Take the input sensitivity
from the data sheet of your amplifier. A pad is better than a digital trim, because it lowers the hiss too.

### Lay out the DAC channels

```sh
garage-audio gain-staging analyze --amp-sensitivity 1.4 --analog-pad-db -4 --json > gain.json
garage-audio gain-staging matrix --topology 2.1 --dac-channels 4 --trims-json '{"sub": -3}'
garage-audio gain-staging matrix --topology 2.1 --dac-channels 4 --trims-json '{"sub": -3}' --json > matrix.json
garage-audio gain-staging audit --plan-json gain.json
garage-audio gain-staging audit --plan-json matrix.json
```

```text
  left   DAC channel 0 (output 1 counted from 1), from left 0.00 dB
  right  DAC channel 1 (output 2 counted from 1), from right 0.00 dB
  sub    DAC channel 2 (output 3 counted from 1), from left -9.02 dB + right -9.02 dB
```

The sub plays left and right together. Each is 6.02 dB lower, so that the sum cannot exceed full scale; the other 3 dB are
the trim.

> **The mixer preview has no crossover, no high-pass and no limiter.** With a bi-amp topology, every tweeter channel needs a
> high-pass of **at least 800 Hz**, or higher if the tweeter's maker says so. Set it yourself, and check it with the tweeters
> disconnected, before you play anything. Bass destroys a tweeter.

### Check the crossover

There is no command for the [crossover advisor](../crossover-advisor.md). Use Python, or ask an agent:

```sh
python3 -B - <<'EOF'
from garage_audio.crossover_advisor import advise_crossover, audit_crossover_plan

plan = advise_crossover('2.1', main_driver='bookshelf-6.5', sub_driver='ported-sub-15',
                        requested_main_sub_hz=80)
print('crossover', plan['crossovers'], 'subsonic high-pass', plan['subsonic_hpf_hz'], 'Hz')
print('trims', plan['trims_db'])
report = audit_crossover_plan(plan)
print('safe:', report['safe'], report['violations'])

# What the audit says if somebody removes the protection of the ported sub:
plan['bands']['sub'].remove('sub_subsonic')
report = audit_crossover_plan(plan)
print('safe:', report['safe'], report['violations'])
EOF
```

```text
crossover {'main_sub_hz': 80.0} subsonic high-pass 24.5 Hz
trims {'main': 0.0, 'sub': -9.0}
safe: True []
safe: False ['the ported sub has no subsonic high-pass: below its port tuning the cone is not protected']
```

The driver names are generic examples. For your own drivers, give the values of the data sheet, above all the port tuning
of a ported sub and, for a bi-amp system, the resonance of the tweeter. The trims assume the same amplifier gain on
every band, so use them as a starting point and correct them with a measurement.

### Cut the peaks of the room

Check the measurement with [recipe 5](#5-check-the-microphone-and-the-sweeps-before-any-eq) first. This one is synthetic
and has a peak at 50 Hz. Its spacing of 1/3 octave is coarse; use 1/12 octave or finer for real work.

```sh
cat > measurement.json <<'EOF'
{
  "freqs_hz": [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
               1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000, 20000],
  "db": [71, 75, 79, 84, 87, 82, 76, 72, 74, 79, 77, 73, 74, 75, 74, 75, 74,
         74, 75, 74, 73, 74, 73, 73, 72, 72, 72, 71, 70, 69, 66]
}
EOF
garage-audio target synthesize --measurement measurement.json --target harman-garage \
  --max-bands 6 --max-freq 1000
```

```text
Cut-only plan for harman-garage: 2 bands. Nothing was applied.
       50.0 Hz   -9.00 dB  Q 1.97
      160.0 Hz   -2.19 dB  Q 3.96
RMS error 3.49 -> 2.40 dB, highest peak +9.00 -> +0.99 dB (predicted).
```

`--max-bands 6 --max-freq 1000` keeps the plan within what the device worker accepts for the main speakers; for a sub it
accepts nothing above 300 Hz. To compare, save and go back step by step, use
[guided room tuning](../guided-room-tuning.md) (`garage-audio tune`) instead. It has its own form of measurement file. It is
offline too, so you hear no difference during its A/B comparison.

### Who does what

| | |
|---|---|
| **The agent** | Garage Audio MCP: `gain_staging.analyze`, `gain_staging.matrix`, `gain_staging.audit`, `crossover.design`, `crossover.audit` and `target.synthesize`. Ops MCP: `gain_staging_analyze`, `dac_channel_matrix`, `gain_staging_audit`, `crossover_plan_generate`, `crossover_plan_audit`, `target_peq_synthesize` and the `guided_tuning_*` tools. Applying is a separate step: `audio_layout_apply` for the layout of the owner's device policy, `dsp_eq_set` for cuts, `dsp_revert` to undo |
| **You** | Read the data sheets, fit the pad, wire the outputs, start with the volume down, place the microphone, and listen |
| **Safety** | A dip is never filled with a boost: move the speaker or the seat. A passed audit says that the plan is within the limits, not that the wiring is right |

More: [gain staging](../gain-staging.md), [target curves](../target-curves.md),
[audio configuration](../audio-configuration.md).

## 2. Even out the bass with several subs

**Goal:** bass that is more alike at all seats.

**Situation:** 2 to 4 subs. One seat booms and the next has no bass. EQ changes all seats alike, so it cannot fix that;
delay, polarity and trim per sub can.

### Try it on a calculated room

```sh
garage-audio multisub simulate --preset garage_dual_corners
garage-audio multisub optimize --preset garage_dual_corners --ported-tuning-hz 30
garage-audio multisub optimize --preset garage_dual_corners --ported-tuning-hz 30 --json > plan.json
garage-audio multisub simulate --plan plan.json
garage-audio multisub audit --file plan.json --ported-tuning-hz 30
```

From the output of `optimize`:

```text
  sub_1: delay 0.00 ms, normal polarity, trim -5.00 dB, subsonic high-pass 21 Hz
  sub_2: delay 12.95 ms, inverted polarity, trim 0.00 dB, subsonic high-pass 21 Hz
Between seats: 3.96 dB -> 3.02 dB
Flatness: 4.80 dB -> 4.60 dB
Highest to lowest: 28.27 dB -> 30.06 dB
Level: -3.63 dB relative to the unaligned subs
```

Not everything gets better: the seats are more alike, but the range from highest to lowest level grew and the bass is
quieter. Lower the main speakers to match; do not boost the subs. For four subs, try `--preset theater_quad_midpoints`.

**Do not copy these values to a real system.** A preset calculates an empty room with hard walls and ideal subs.

### Use your own measurements

A real alignment needs the response of **every sub alone at every seat, with phase**, all with one timing reference. Do not
use minimum phase. This file is synthetic and has two subs and two seats:

```sh
cat > responses.json <<'EOF'
{
  "freqs_hz": [20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120],
  "sub_names": ["left", "right"],
  "seat_names": ["bench", "chair"],
  "responses": [
    [
      {"mag_db": [70, 75, 78, 82, 81, 78, 76, 75, 74, 73, 72],
       "phase_deg": [-40, -58, -75, -98, -120, -141, -160, -183, -205, -223, -240]},
      {"mag_db": [71, 73, 74, 75, 77, 79, 79, 76, 73, 71, 70],
       "phase_deg": [-45, -68, -90, -110, -130, -158, -185, -203, -220, -246, -270]}
    ],
    [
      {"mag_db": [69, 72, 75, 76, 78, 80, 80, 76, 72, 71, 71],
       "phase_deg": [-50, -73, -95, -118, -140, -165, -190, -213, -235, -260, -285]},
      {"mag_db": [70, 76, 79, 81, 80, 77, 75, 75, 75, 74, 73],
       "phase_deg": [-38, -54, -70, -93, -115, -135, -155, -178, -200, -218, -235]}
    ]
  ]
}
EOF
garage-audio multisub optimize --file responses.json --ported-tuning-hz 35,none --json > plan.json
garage-audio multisub simulate --file responses.json
garage-audio multisub simulate --file responses.json --plan plan.json
garage-audio multisub audit --file plan.json --ported-tuning-hz 35,none
```

**`--ported-tuning-hz` is the port tuning of the subs:** one value for all, or one per sub, with `none` for a sub without a
port. The planner cannot find out by itself. Below its tuning, the cone of a ported sub moves too far and can be damaged, so
each ported sub gets a subsonic high-pass at 0.7 times the tuning. **Without the option there is no high-pass**, and the audit
only warns. Give it to `audit` as well.

### Who does what

| | |
|---|---|
| **The agent** | Garage Audio MCP: `multisub.optimize`, `multisub.simulate` and `multisub.audit`. Ops MCP: `multisub_optimize`, `multisub_simulate` and `multisub_audit`. It should ask for the port tuning, compare before and after, and say so if the gain is small |
| **You** | Measure at a moderate level, find out the port tuning, map the subs to the real outputs, and decide. `audio_speaker_align_set` sets trims, and delays up to 20 ms, but no polarity |
| **Safety** | Trims and EQ only cut, delays stay from 0 to 25 ms, and the limiter stays the last filter of every output. Measure again at all seats, starting at a low volume |

More: [multi-subwoofer optimizer](../multisub-optimizer.md), above all
[from a plan to your system](../multisub-optimizer.md#from-a-plan-to-your-system).

## 3. Listen late at night without losing the bass

**Goal:** quiet music that does not sound thin, a volume ceiling at night, and an end by itself.

**Situation:** others are asleep. At 55 dB the ear hears less bass than at 80 dB. A loudness button would boost the bass;
this planner keeps the bass and lowers the rest.

```sh
garage-audio loudness contour --listening-spl 55
garage-audio loudness budget --sensitivity 88 --amp-watts 50 --distance-m 3 --target-spl 55 --crest-db 14
garage-audio loudness plan --preset late_night --amp-watts 50 --thermal-watts 40
```

From the output of `plan`:

```text
  Headroom margin: 29.5 dB
  Clipping risk: no. Thermal overload risk: no
Headroom left after the loudness cuts: 19.6 dB
Safety audit: passed
```

The contour follows ISO 226:2003. Here it leaves 20 Hz alone and cuts 9.8 dB at 1 kHz. The budget says how far the amplifier
is from its limit at the level you want. The levels are calculated; check them with a sound level meter.

> **Turning the volume back up undoes the cut.** If you raise it by 9.8 dB, the midrange is as loud as before, but the bass is
> 9.8 dB louder, and so is the load on amplifier and woofers.

**What you can do with the filters.** They are a preview for a CamillaDSP configuration that you maintain yourself. The
[stored configuration](../audio-configuration.md) of this project cannot hold them. The nearest thing there is a cut-only plan
for the `warm-low-volume` [curve](../target-curves.md#built-in-curves), made from a measurement of your room.

### Quiet hours and a sleep timer

These need the running dashboard, so there is no command. Ask an agent, for example:

> From 22:00 to 07:00 keep the volume at 30 or lower. And stop the music in 45 minutes.

The rule is one call of `schedule_save`, or of the operation `schedule.upsert`:

```json
{"id": "night", "name": "Night", "days": "all", "start_hhmm": "22:00", "end_hhmm": "07:00", "max_volume_pct": 30}
```

- **A rule does nothing by itself.** It acts when `schedule_evaluate` is called with `apply: true`. Let an agent or a job
  scheduler do that regularly, for example every minute. The operation `schedule.evaluate` is always a dry run.
- **`playback_sleep_timer_set` with `minutes: 45` stops playback on its own.** A dashboard restart drops this timer. The stored
  timer of `sleep_timer_set` survives a restart, but acts only through `schedule_evaluate`.
- **The built-in `late_night` scene is for your neighbors, not for warmth.** It cuts the bass by 4 dB and lowers the volume to
  40. To keep the bass, use only a volume ceiling, as above.
- When the window ends, nothing is restored: the volume stays, and a scene stays until `scene_revert`.

### Who does what

| | |
|---|---|
| **The agent** | Garage Audio MCP: `loudness.contour`, `loudness.budget` and `loudness.plan`; `schedule_save`, `schedule_evaluate`, `playback_sleep_timer_set`; `scene_preview`, `scene_apply` and `scene_revert`. Ops MCP: `loudness_contour_plan`, `spl_headroom_budget`, `safe_listening_plan` and `loudness_plan_audit` |
| **You** | Decide what is quiet enough, set up the regular `schedule_evaluate` call, and leave the volume down |
| **Safety** | No filter or volume above 0 dB. A volume ceiling only lowers. No rule starts playback or extends the 4-hour play cap. A passed audit does not protect your hearing |

More: [loudness planner](../loudness-planner.md), [quiet hours](../playback-schedules.md),
[listening scenes](../listening-scenes.md).

## 4. Play two rooms in step

**Goal:** no echo between two zones that play the same music.

**Situation:** garage and kitchen with an open door between them. The garage has a long FIR filter, so it is later.

### Estimate from the settings

```sh
garage-audio sync plan --mode open_doorway --zones-json '{
  "zones": [
    {"zone_id": "garage", "preset": "snapcast_local", "fir_taps": 4097, "acoustic_distance_m": 3},
    {"zone_id": "kitchen", "preset": "snapcast_local", "acoustic_distance_m": 2}
  ],
  "adjacent_pairs": [{"zone_a": "garage", "zone_b": "kitchen", "doorway_distance_m": 2.5}]
}' --json > plan.json
garage-audio sync audit --plan-json plan.json
```

The same `sync plan` without `--json` prints:

```text
  garage   latency   482.75 ms, delay 0.00 ms (0 samples at 48000 Hz), slowest
  kitchen  latency   437.16 ms, delay 45.58 ms (2188 samples at 48000 Hz)
Group latency: 482.75 ms, set by garage
Doorway garage - kitchen: 2.5 m, sound arrives 7.29 ms apart
```

The slowest zone gets no delay and the others wait for it. The presets are starting points, not measurements.

### Then use measured offsets

Play a click in both zones and record it with one microphone at the same distance from both, at least 3 times. Enter how many
milliseconds **later** than the reference zone each zone was heard; earlier is negative.

```sh
garage-audio sync calibrate --measurements-json '{
  "reference_zone": "garage",
  "measurements": {"kitchen": [12.1, 11.9, 12.0, 85.0, 12.2]}
}'
garage-audio sync calibrate --measurements-json '{
  "reference_zone": "garage",
  "measurements": {"kitchen": [2, 14, 25, 9, 31]}
}'
```

The first set is good: the stray 85 ms is left out. The kitchen is heard last, so the garage waits:

```text
  garage   reference zone, delay 12.05 ms (578 samples at 48000 Hz)
  kitchen  offset +12.05 ms (MAD 0.10 ms, 4 of 5 trials, high confidence), delay 0.00 ms (0 samples at 48000 Hz), slowest
```

The second set is not usable, although it is within the safety limits and the command exits with 0. Read the warnings:

```text
Warning: kitchen: the trials vary by 11.0 ms (MAD), more than 3 ms: clock drift or jitter. A fixed delay will not hold; fix that first.
```

- **A fixed delay does not fix clocks that drift.** The zones move apart again. Use a transport that keeps them in sync.
- **The delays come on top of those that were active** during the measurement.
- **At the door you still hear both rooms.** Sound from the other room travels further. From 1 to 30 ms apart, some
  frequencies cancel (comb filtering); above that you hear an echo. No delay fixes this for both sides. Lower
  one zone, turn its speakers away, or close the door.

### Who does what

| | |
|---|---|
| **The agent** | Garage Audio MCP: `sync.plan`, `sync.calibrate` and `sync.audit`. Ops MCP: `zone_sync_plan`, `zone_sync_calibrate` and `zone_sync_audit`. All are read-only. To join the rooms, the Garage Audio MCP server has `playback_group_set` |
| **You** | Measure the offsets and **set the delays yourself**. Use the CamillaDSP delay or the Snapcast latency for a zone, never both. `audio_speaker_align_set` stops at 20 ms, which is often too little |
| **Safety** | Only delays, from 0 to 1000 ms, and no gain |

More: [zone sync planner](../zone-sync.md), [play in two rooms](agent-workflows.md#play-in-two-rooms).

## 5. Check the microphone and the sweeps before any EQ

**Goal:** no correction built on a bad measurement.

**Situation:** you have a measurement microphone with its calibration file, and a few sweeps from the same spot.

### One sweep

```sh
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

This one passes. The next was played at -6 dBFS and **exits with 1 on purpose**, although the recording itself looks clean:

```sh
garage-audio mic-check sweep --playback-level-dbfs -6 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

```text
Sweep quality: FAIL
  [fail] Playback level is -6.0 dBFS, the ceiling is -12 dBFS
```

**A sweep above -12 dBFS always fails, and no option raises that ceiling.** If the microphone hears too little, raise its
preamp gain or move it closer, not the sweep level. The check judges the number you enter: it cannot stop a sweep that another
program plays too loud.

### The calibration file and a whole session

The files are shortened, synthetic examples; use the file that belongs to the serial number of your microphone. The third sweep
has 3.7 dB more bass than the median, as if the microphone had been moved. This block also ends with 1:

```sh
cat > umik-90deg.txt <<'EOF'
"Sens Factor =-1.378dB, 90deg"
20.000	-0.42
25.000	-0.30
31.500	-0.20
40.000	-0.10
50.000	-0.05
63.000	0.00
80.000	0.02
100.000	0.05
160.000	0.03
250.000	0.00
400.000	-0.03
630.000	0.01
1000.000	0.05
1600.000	0.10
2500.000	0.15
4000.000	0.22
6300.000	0.30
8000.000	0.36
10000.000	0.41
12500.000	0.45
16000.000	0.48
20000.000	0.50
EOF
cat > session.json <<'EOF'
[
  {"label": "take-1", "playback_level_dbfs": -18, "peak_input_dbfs": -14.0, "noise_floor_dbfs": -58,
   "bands": {"bass": {"signal_db": 74.0, "noise_db": 38}, "mid": {"signal_db": 72.0, "noise_db": 30}}},
  {"label": "take-2", "playback_level_dbfs": -18, "peak_input_dbfs": -14.1, "noise_floor_dbfs": -58,
   "bands": {"bass": {"signal_db": 74.2, "noise_db": 38}, "mid": {"signal_db": 72.1, "noise_db": 30}}},
  {"label": "take-3", "playback_level_dbfs": -18, "peak_input_dbfs": -13.9, "noise_floor_dbfs": -58,
   "bands": {"bass": {"signal_db": 77.9, "noise_db": 38}, "mid": {"signal_db": 71.9, "noise_db": 30}}}
]
EOF
garage-audio mic-check calibration --file umik-90deg.txt --expected-orientation 90deg
garage-audio mic-check session --session-json session.json --calibration-file umik-90deg.txt \
  --expected-orientation 90deg
```

```text
  Ready for PEQ: NO, 3 sweeps, calibration pass
```

Use the 90° file if the microphone points at the ceiling, and the 0° file if it points at the speaker.

### Go on only if the session is ready

Three sweeps that agree, and a plan that is made only if the check passes, because of the `&&`:

```sh
cat > session.json <<'EOF'
[
  {"label": "take-1", "playback_level_dbfs": -18, "peak_input_dbfs": -14.0, "noise_floor_dbfs": -58,
   "bands": {"bass": {"signal_db": 74.0, "noise_db": 38}, "mid": {"signal_db": 72.0, "noise_db": 30}}},
  {"label": "take-2", "playback_level_dbfs": -18, "peak_input_dbfs": -14.1, "noise_floor_dbfs": -58,
   "bands": {"bass": {"signal_db": 74.2, "noise_db": 38}, "mid": {"signal_db": 72.1, "noise_db": 30}}},
  {"label": "take-3", "playback_level_dbfs": -18, "peak_input_dbfs": -13.9, "noise_floor_dbfs": -58,
   "bands": {"bass": {"signal_db": 73.9, "noise_db": 38}, "mid": {"signal_db": 71.9, "noise_db": 30}}}
]
EOF
cat > measurement.json <<'EOF'
{
  "freqs_hz": [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000],
  "db": [71, 75, 79, 84, 87, 82, 76, 72, 74, 79, 77, 73, 74, 75, 74, 75, 74, 74, 75, 74, 73]
}
EOF
garage-audio mic-check session --session-json session.json &&
  garage-audio target synthesize --measurement measurement.json --target harman-garage --max-bands 6 --max-freq 1000
```

`Ready for PEQ: yes` says that nothing failed. Warnings do not prevent it, so read them. It does not say that a correction is
safe or that the microphone was in the right place.

### Who does what

| | |
|---|---|
| **The agent** | The ops MCP server has `mic_calibration_audit`, `sweep_quality_audit` and `measurement_session_audit`, which take the text and the values but open no file. The Garage Audio MCP server has `mic_check.calibration`, `mic_check.sweep` and `mic_check.session` through `garage_operation`. From a shell it runs the checks with `--json`, reads `ready_for_peq`, and only then plans with `target.synthesize` or, on the ops server, `target_peq_synthesize` |
| **You** | Place the microphone and leave it there, keep the room quiet, stay in the room during sweeps, and enter the true playback level |
| **Safety** | Sweeps at or below -12 dBFS, always. The measuring tools of this project have the same ceiling |

More: [measurement QA](../measurement-qa.md), [ops MCP measurement](../ops-mcp-measurement.md),
[measure, improve, verify](measure-improve-verify.md).

## 6. Move settings between rooms or shops

**Goal:** take scenes, DSP snapshots and room profiles from one system to others, know which systems they suit, and be able to
go back.

**Situation:** you look after a workshop with a sub and a showroom without one.

### Export, check, import, roll back

`bundle export` needs a state directory that exists, and writes a new file; it never replaces one, so
delete `practice/workshop.json` before you run this block again. On a real system, name the state directory of the dashboard
with `--state-dir`. An empty directory gives an empty bundle, so this block first stores a practice scene. `practice/other`
stands for the second system:

```sh
mkdir -p -m 700 practice practice/workshop
python3 -B - <<'EOF'
from garage_audio import listening_scenes
store = listening_scenes.SceneStore('practice/workshop/listening-scenes.json')
store.save(listening_scenes.create('quiet-work', 'Quiet work', sub_trim_db=-3, max_volume_pct=35))
EOF
garage-audio bundle export --state-dir practice/workshop --name workshop --output practice/workshop.json
garage-audio bundle validate practice/workshop.json
garage-audio bundle diff practice/workshop.json --state-dir practice/other
garage-audio bundle import practice/workshop.json --state-dir practice/other
```

The import makes a backup first, and prints how to undo it:

```text
To undo this: garage-audio bundle rollback <BACKUP_ID>
```

Add the same `--state-dir` to that command. `--mode merge`, the default, adds and updates. `--mode replace` also deletes what
the bundle does not have; `diff` shows that beforehand.

- **An import changes stored records only.** A scene or snapshot does nothing until somebody applies it.
- **The export leaves out host-specific values**, such as addresses and paths, but not names and notes. Read the file before you
  share it.
- **A bundle is not a backup of the system.** For that, see [backup and restore](../operations/backup-restore.md).

### Ask which systems a bundle suits

The fleet planner compares a bundle with the systems you described. **It contacts no system.** There is no command; this is the
Python version of what an agent does:

```sh
mkdir -p -m 700 fleet-practice
python3 -B - <<'EOF'
from garage_audio import fleet_profiles, listening_scenes, profile_bundles

state = 'fleet-practice'
store = listening_scenes.SceneStore(state + '/listening-scenes.json')
store.save(listening_scenes.create('quiet-work', 'Quiet work', sub_trim_db=-3, max_volume_pct=35))
bundle = profile_bundles.export_bundle(state, name='workshop')['bundle']

fleet_profiles.upsert_target(state, {'target_id': 'workshop', 'name': 'Workshop', 'topology': '2.1'})
fleet_profiles.upsert_target(state, {'target_id': 'showroom', 'name': 'Showroom', 'topology': '2.0'})
for target in fleet_profiles.plan_bundle_sync(state, bundle)['targets']:
    print(target['target_id'], target['status'], [reason['code'] for reason in target['reasons']])
EOF
```

```text
showroom needs_review ['sub_content_without_subwoofer']
workshop compatible []
```

`compatible` means that no rule objects, not that it will sound right. A bi-amp bundle is `incompatible` with a system that is
not bi-amped. Never apply a 2.0, 2.1 or 2.2 configuration to a bi-amped system: it can feed the tweeters without a high-pass.

### Make a report you can share

The audit report checks the stored settings against the safety limits and masks private values. It has no command either:

```sh
mkdir -p -m 700 audit-practice
python3 -B - <<'EOF'
from garage_audio.audit_report import generate_audit_report

report = generate_audit_report('audit-practice')
print(report['status'], report['score'], 'share safe:', report['domains']['sanitization']['share_safe'])
EOF
```

```text
pass 100 share safe: True
```

`print(report['markdown'])` shows the text to paste. An empty directory passes because there is nothing in it to object to.
Masking works by pattern: it does not recognize the name of a person or a plain machine name. **Read the report before you
publish it.**

### Who does what

| | |
|---|---|
| **The agent** | Garage Audio MCP: `fleet.upsert_target`, `fleet.plan_sync`, `fleet.record_sync`, `audit.generate` and `audit.export`; it has no tool for bundles. Ops MCP: `bundle_export`, `bundle_validate`, `bundle_diff`, `bundle_import`, `bundle_rollback`, `fleet_target_upsert`, `fleet_sync_plan` and `audit_report_generate`. The two servers keep separate records |
| **You** | Import the bundle on each system, keep the backup id, and measure again: a correction for one room can be wrong in another |
| **Safety** | A bundle with a boost, a weakened limiter or a tweeter high-pass below 800 Hz is refused as a whole. Do not edit a refused file to get it accepted |

More: [profile bundles](../profile-bundles.md), [fleet profiles](../fleet-profiles.md), [audit report](../audit-report.md).

## Rules that hold in every recipe

| Rule | Value |
|---|---|
| **EQ only cuts** | No filter above 0 dB. A null is not filled: move a speaker or the seat |
| **The limiter is always on** | It is the last step on every output, at -12 to -0.1 dBFS |
| **Measurement signals** | At or below -12 dBFS |
| **Tweeter high-pass** | At least 800 Hz, and higher if the tweeter needs it. Mandatory in a bi-amp system |
| **Zone sync** | Only delays, never gain |
| **Planners** | They play nothing and apply nothing. Applying is a separate step, with its own checks |

On the Docker stack the device worker enforces the first four for every configuration it plays. It cannot do that for a
CamillaDSP that you configure yourself: there, the limits are yours to keep. They bound the digital signal and do not protect
against a wrong amplifier setting or against levels that harm your hearing. The full list:
[hard speaker-safety guarantees](../../README.md#hard-speaker-safety-guarantees).
