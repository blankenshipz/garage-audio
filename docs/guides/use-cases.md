# Real-world use-case cookbook

Eighteen recipes for using Garage Audio with an AI agent and the offline `garage-audio` command, without putting speakers at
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
| [7. Protect vintage or DIY speakers](#7-protect-vintage-or-diy-speakers) | No burnt voice coil, no torn cone |
| [8. Check a budget USB microphone before auto-PEQ](#8-check-a-budget-usb-microphone-before-auto-peq) | Know whether a cheap microphone and your sweeps can be trusted |
| [9. Design a ported garage subwoofer before cutting plywood](#9-design-a-ported-garage-subwoofer-before-cutting-plywood) | No chuffing port, no cone without its filter |
| [10. Calm the echo of a concrete garage](#10-calm-the-echo-of-a-concrete-garage) | Panels and bass traps that suit the room, and block nothing |
| [11. Shop AC Power Circuit Budget, Ground-Loop Triage & NIOSH Hearing Safety](#11-shop-ac-power-circuit-budget-ground-loop-triage--niosh-hearing-safety) | No overloaded circuit, no lifted earth, no damaged ears |
| [12. Garage Climate Endurance & Off-Axis Workbench Coverage](#12-garage-climate-endurance--off-axis-workbench-coverage) | Equipment that survives the seasons, and treble at the bench without a boost |
| [13. Compare Two DSP Profiles & Plan a Rollback-Safe Migration](#13-compare-two-dsp-profiles--plan-a-rollback-safe-migration) | No lost tweeter protection, no hidden boost, and a way back |
| [14. Stereo Imaging & Sub/Main Phase Alignment Check](#14-stereo-imaging--submain-phase-alignment-check) | A centred voice, and a sub that adds instead of cancelling |
| [15. Winter Garage Checkup — Hardware BOM Safety, Frost-Point Condensation Guard & Acoustic Drift Check](#15-winter-garage-checkup--hardware-bom-safety-frost-point-condensation-guard--acoustic-drift-check) | No unprotected tweeter, no power on frost, and drift found before it grows |
| [16. Stereo Imaging, Power Circuit & Subwoofer Enclosure Pre-Flight Check](#16-stereo-imaging-power-circuit--subwoofer-enclosure-pre-flight-check) | A centred seat, a circuit that holds, and a cabinet that protects its cone |
| [17. Long Garage Speaker Wire & Interconnect Run Check](#17-long-garage-speaker-wire--interconnect-run-check) | Wire that is thick enough and allowed overhead, and a signal cable that does not hum |
| [18. Hardware BOM, Signal-Chain Compatibility & Budget Pre-Purchase Check](#18-hardware-bom-signal-chain-compatibility--budget-pre-purchase-check) | Parts that fit together, tweeters with their capacitors, and a list you can afford |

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

## 7. Protect vintage or DIY speakers

**Goal:** a limiter ceiling and high-pass filters that keep an amplifier from burning a voice coil or tearing a cone.

**Situation:** a pair of old 30 W speakers on a 100 W amplifier, and a home-built ported box with a 10-inch woofer. Nobody makes
spare parts for the old ones.

You need the continuous power rating and the impedance of each driver, and the **voltage gain of the amplifier**. The gain
matters most: 6 dB more than stated gives the driver four times the power. If the rating of an old speaker is not known, enter a
low guess. A worn driver may take less than its label says.

### Work out the ceiling for the old pair

```sh
garage-audio limiter design --driver-type fullrange --rms-power 30 --impedance 8 --sensitivity 90 \
  --amp-power 100 --amp-gain-db 29 --safety-margin-db 3.1
garage-audio limiter design --driver-type fullrange --rms-power 30 --impedance 8 --sensitivity 90 \
  --amp-power 100 --amp-gain-db 29 --safety-margin-db 3.1 --dac-vrms 1
```

```text
  Limiter ceiling  -14.32 dBFS, set by the thermal limit with a margin of 3.1 dB
Warning: The amplifier can deliver 100 W, 3.3 times the rating of the driver: only the limiter prevents damage.
Warning: The ceiling of -14.32 dBFS is far down, and below the -12 dBFS that the audio worker accepts: too much gain follows the limiter.
```

```text
  Limiter ceiling  -8.30 dBFS, set by the thermal limit with a margin of 3.1 dB
```

The first plan passes its audit, but its ceiling is too low to be practical. The second one has an analog pad of 6 dB between DAC
and amplifier: a DAC with 2 Vrms then delivers 1 Vrms, hence `--dac-vrms 1`. The pad also lowers the hiss.

**Why 3.1 dB of margin?** The CamillaDSP limiter clamps. Music driven far above the ceiling heats more than a sine. With the
default margin of 2 dB, the driver can then get up to about 26 % more than its rating; with 3.1 dB it stays within it. The
warning that this is outside the usual 1.5 to 3 dB can be ignored here.

### See what a level does to the driver

```sh
garage-audio limiter design --driver-type fullrange --rms-power 30 --impedance 8 --sensitivity 90 \
  --amp-power 100 --amp-gain-db 29 --safety-margin-db 3.1 --dac-vrms 1 --json > old-pair.json
garage-audio limiter simulate --plan-json old-pair.json --target-spl-db 85 --distance-m 3 --frequency-hz 100
garage-audio limiter simulate --plan-json old-pair.json --digital-drive-dbfs 0 --frequency-hz 100
garage-audio limiter audit --plan-json old-pair.json
```

At 85 dB SPL in 3 m, the limiter has nothing to do. At full scale it holds the driver within its rating, with audible
distortion:

```text
  Limiter          ceiling -8.30 dBFS, takes off 0.00 dB, margin 7.13 dB
  Heat             2.85 W, 9.5 % of 30 W, headroom 10.23 dB
```

```text
  Limiter          ceiling -8.30 dBFS, takes off 8.30 dB, margin -8.30 dB
  Heat             24.50 W, 81.7 % of 30 W, headroom 0.88 dB
```

`simulate` exits with 0 even if it finds an overload, because it calculates and does not judge. Read the warnings. If the limiter
works at your normal level, turn down.

### Protect the cone of the ported box

Heat is only half of it. Below the tuning of its port, the cone moves too far even at little power. The preset is a 10-inch PA
woofer in a box tuned to 55 Hz; use the values of your own box:

```sh
garage-audio limiter design --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32 --safety-margin-db 3.1
garage-audio limiter simulate --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32 --safety-margin-db 3.1 \
  --digital-drive-dbfs -12 --frequency-hz 30 --frequency-hz 100
garage-audio limiter simulate --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32 --safety-margin-db 3.1 \
  --subsonic-hpf-hz 45 --digital-drive-dbfs -12 --frequency-hz 30 --frequency-hz 100
```

The plan adds a high-pass at 41.3 Hz, the lowest that is allowed for this port. A corner of 45 Hz protects better:

```text
       30 Hz       3.60 W, excursion risk moderate: below the port tuning of 55 Hz, and the high-pass takes off only 11.4 dB
```

```text
       30 Hz       1.88 W, excursion risk low: below the port tuning of 55 Hz, but the high-pass takes off 14.3 dB
```

For a tweeter with its own amplifier channel, give `--driver-type tweeter` and `--tweeter-hpf-hz`. Less than 800 Hz is refused,
and most tweeters need more: the data sheet says how much.

### Check a plan that somebody edited

This block raises the ceiling and lowers the high-pass, as somebody might who wants more bass. It **exits with 1 on purpose:**

```sh
garage-audio limiter design --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32 --json > plan.json
garage-audio limiter audit --plan-json plan.json
python3 -B - <<'EOF'
import json
with open('plan.json') as file:
    plan = json.load(file)
plan['plan']['limiter']['clip_limit'] = -3
plan['plan']['filters'][0]['freq_hz'] = 25
with open('edited.json', 'w') as file:
    json.dump(plan, file)
EOF
garage-audio limiter audit --plan-json edited.json
```

```text
Safety audit: FAILED
  - limiter.clip_limit: -3 dBFS lets more through than the driver takes, which is -5.98 dBFS
  - filters: a ported enclosure needs a high-pass of at least 41.25 Hz
```

The audit works out the limits again and does not trust the levels in the plan.

### Who does what

| | |
|---|---|
| **The agent** | Runs `garage-audio limiter` from a shell, with `--json`, or the ops MCP tools `limiter_design`, `limiter_simulate` and `limiter_audit`. It should ask for the amplifier gain instead of accepting `"amp_gain_source": "assumed"`, read the warnings, and audit every edited plan |
| **You** | Read the data sheets, find out the gain and the port tuning, fit the pad, and **set the limiter and the filters yourself**. Start with the volume down, and listen for distress |
| **Safety** | The limiter is always on, with a ceiling of at most 0 dBFS, and no gain is above 0 dB. A ported box needs its subsonic high-pass, a tweeter one of at least 800 Hz |

- **A plan is a calculation from data sheets, not a guarantee.** It has been tested with synthetic data only. Excursion is not
  calculated: a sealed box is reported as `low`, although its cone can reach its limits too.
- **A passive speaker is planned as a whole.** The plan does not know its tweeter, which takes far less power than the woofer.
- **On the Docker stack, one limiter level holds for all outputs.** It is `protection.limiter_db` in the root-owned
  [tuning policy](../operations/install.md#10b-tuning-policy), from -12 to -0.1 dBFS. Use the lowest ceiling of all your drivers.
- **If the limiter comes last on the channel, keep it there.** A filter after it could raise the peaks again.

More: [limiter advisor](../limiter-advisor.md), [gain staging](../gain-staging.md),
[limiter and excursion problems](troubleshooting.md#limiter-trips-excursion-warnings-or-no-headroom).

## 8. Check a budget USB microphone before auto-PEQ

**Goal:** know whether a cheap microphone, its calibration file and your sweeps are good enough for an automatic EQ plan.

**Situation:** a USB measurement microphone, a calibration file from its maker, and a garage with a compressor and a thin door.
[Recipe 5](#5-check-the-microphone-and-the-sweeps-before-any-eq) is the short form for a microphone you trust. Here you do not
trust it yet.

### Is the calibration file usable?

The file is synthetic, and typical of what can go wrong: few points, a range that is too small, and the wrong orientation for a
microphone that points at the ceiling. The block **exits with 1 on purpose:**

```sh
cat > cheap-mic.txt <<'EOF'
"Sens Factor =-12.5dB, 0deg"
31.5	-0.42
63	0.00
125	0.10
250	0.00
500	0.00
1000	0.00
2000	0.10
4000	0.40
8000	1.20
16000	2.00
EOF
garage-audio mic-check calibration --file cheap-mic.txt --expected-orientation 90deg
```

```text
  [fail] Orientation is 0deg, expected 90deg
  [pass] Every row is numeric
  [warn] 10 calibration points
  [fail] Lowest frequency is 31.5 Hz
  [fail] Highest frequency is 16000 Hz
```

Get the complete file for the serial number of your microphone, or turn the microphone to match the file: 0° points at the
speaker, 90° at the ceiling. **Do not add the missing rows by hand.** The check would pass, and the microphone would be no better.
It cannot tell whether a file belongs to your microphone.

### Is one sweep clean enough?

A USB microphone has its own clock, and a cheap one adds noise. So give the levels per band and the drift too. The first sweep
was made with the compressor running, the second without it, with the microphone closer and a loopback reference. The first
command fails, the second passes:

```sh
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -30 --noise-floor-dbfs -42 \
  --bands-json '{"bass": {"signal_db": 62, "noise_db": 50}, "mid": {"signal_db": 60, "noise_db": 34}}' \
  --loopback-drift-ms 2.4
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -50 \
  --bands-json '{"bass": {"signal_db": 74, "noise_db": 44}, "mid": {"signal_db": 72, "noise_db": 34}}' \
  --loopback-drift-ms 0.2
```

```text
  [fail] Signal-to-noise ratio is 12 dB (broadband)
  [fail] Signal-to-noise ratio is 12 dB (bass)
  [pass] Signal-to-noise ratio is 26 dB (mid)
  [fail] Loopback drift is 2.4 ms
```

The playback level is the same in both. **Never raise it above -12 dBFS** to beat the noise: such a sweep always fails, and it can
harm a tweeter. Below 15 dB of signal-to-noise ratio a sweep fails, below 25 dB it gets a warning. What you did not enter is
`skipped`, which is not a pass.

### Do the sweeps agree, and only then plan

Make at least three sweeps without touching anything. This block saves the report, and plans only if the session is ready:

```sh
cat > session.json <<'EOF'
[
  {"label": "take-1", "playback_level_dbfs": -18, "peak_input_dbfs": -14.0, "noise_floor_dbfs": -50,
   "bands": {"bass": {"signal_db": 74.0, "noise_db": 44}, "mid": {"signal_db": 72.0, "noise_db": 34}}},
  {"label": "take-2", "playback_level_dbfs": -18, "peak_input_dbfs": -14.2, "noise_floor_dbfs": -50,
   "bands": {"bass": {"signal_db": 74.4, "noise_db": 44}, "mid": {"signal_db": 72.1, "noise_db": 34}}},
  {"label": "take-3", "playback_level_dbfs": -18, "peak_input_dbfs": -13.9, "noise_floor_dbfs": -50,
   "bands": {"bass": {"signal_db": 73.8, "noise_db": 44}, "mid": {"signal_db": 71.9, "noise_db": 34}}}
]
EOF
cat > measurement.json <<'EOF'
{
  "freqs_hz": [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000],
  "db": [71, 75, 79, 84, 87, 82, 76, 72, 74, 79, 77, 73, 74, 75, 74, 75, 74, 74, 75, 74, 73]
}
EOF
garage-audio mic-check session --session-json session.json
garage-audio mic-check session --session-json session.json --json > report.json &&
  garage-audio target synthesize --measurement measurement.json --target harman-garage --max-bands 6 --max-freq 300
```

```text
  Ready for PEQ: yes, 3 sweeps, calibration not given
  bass: standard deviation 0.305505 dB over 3 sweeps [pass]
```

`calibration not given` is the catch. **A missing calibration file does not prevent `Ready for PEQ: yes`.** With a complete file,
add `--calibration-file` and `--expected-orientation`; a failed calibration then fails the session. Without one, treat the treble
as unknown: `--max-freq 300` keeps the plan to the bass.

To test the setup and not only the sweep, put the microphone away, set it up again at the same spot, and sweep again. In one
session, those sweeps show how much your own placement changes the result: more than 1.5 dB from the median gives a warning, more
than 3 dB fails.

### Who does what

| | |
|---|---|
| **The agent** | Ops MCP: `mic_calibration_audit`, `sweep_quality_audit` and `measurement_session_audit`. Garage Audio MCP: `mic_check.calibration`, `mic_check.sweep` and `mic_check.session`. They take text and values, and open no file. It reads `ready_for_peq`, `warnings` and `calibration_verdict`, and plans with `target.synthesize` or `target_peq_synthesize` only after that |
| **You** | Compare the serial number with the file, place the microphone, switch off the compressor, and enter the true levels |
| **Safety** | Sweeps at or below -12 dBFS, always. The plan only cuts. It is a proposal and is not applied |

- **Good repeatability is not accuracy.** A wrong microphone, or a right one in the wrong place, repeats well.
- **The checks judge the numbers you enter.** They do not look at a recording. They have been tested with synthetic data only.
- **Measure again after a correction**, and undo it if the result is not better.

More: [measurement QA](../measurement-qa.md), [target curves](../target-curves.md),
[rejected sweeps](troubleshooting.md#measurement-sweep-rejected).

## 9. Design a ported garage subwoofer before cutting plywood

**Goal:** a cabinet whose size, port and filter fit the driver, with a noisy port or a missing filter found on paper.

**Situation:** you want to build a subwoofer for the garage with a 12-inch or a 15-inch driver. A plan from a forum names a volume
and one 100 mm tube, and says nothing about a filter.

The commands of the [enclosure advisor](../enclosure-advisor.md) are `garage-audio enclosure design`, `compare` and `audit`. An
agent uses the ops MCP tools `enclosure_design`, `enclosure_compare` and `enclosure_audit`; the Python functions below do the same
calculations. The presets are generic classes of drivers, not products. **For a real cabinet, use the data sheet of your driver.**

### Compare a few cabinets

The same 12-inch driver in a sealed and in a ported cabinet, and a 15-inch one in a ported cabinet. Volume, tuning, port and
filter are not stated, so they are worked out:

```sh
python3 -B - <<'EOF'
from garage_audio.enclosure_advisor import compare_enclosures

result = compare_enclosures([
    {'name': 'sealed 12', 'preset': 'sealed_sub_12in', 'alignment': 'sealed', 'input_power_watts': 150},
    {'name': 'ported 12', 'preset': 'sealed_sub_12in', 'alignment': 'ported', 'input_power_watts': 150},
    {'name': 'ported 15', 'preset': 'ported_sub_15in', 'alignment': 'ported', 'input_power_watts': 200},
], goal='deepest_bass')
for item in result['candidates']:
    print(item['name'], item['verdict'], 'f3', item['f3_hz'], 'Hz,', item['vb_liters'], 'liters, port',
          item['port_velocity_mps'], 'm/s, high-pass', item['subsonic_hpf_hz'], 'Hz')
print('ranking:', result['ranking'])
EOF
```

```text
sealed 12 pass f3 44.0 Hz, 40.86 liters, port None m/s, high-pass None Hz
ported 12 warn f3 22.73 Hz, 90.98 liters, port 21.0853 m/s, high-pass 19.3 Hz
ported 15 pass f3 24.83 Hz, 147.43 liters, port 16.3184 m/s, high-pass 19.0 Hz
ranking: ['ported 12', 'ported 15', 'sealed 12']
```

The ported 12 goes deepest, but only with a warning: above 17 m/s a port can chuff. The sealed one has no port that can make noise
and no filter that it must have, and is less than half the size, but its bass ends almost an octave earlier. A ranking does not
replace reading the verdict and the warnings.

### Audit the plan from the forum

```sh
python3 -B - <<'EOF'
from garage_audio.enclosure_advisor import audit_enclosure_plan

plan = {'preset': 'ported_sub_15in', 'alignment': 'ported', 'vb_liters': 150, 'fb_hz': 24,
        'port': {'port_diameter_mm': 100}, 'input_power_watts': 200}
report = audit_enclosure_plan(plan)
print('safe:', report['safe'], report['verdict'])
for kind in ('violations', 'warnings', 'recommendations'):
    for message in report[kind]:
        print(f'  {kind}: {message}')
EOF
```

```text
safe: False fail
  violations: At 200 W the cone moves 32.2 mm at 7 Hz, below its tuning, above the 14 mm of xmax.
  violations: The ported cabinet has no subsonic high-pass filter, and below the tuning nothing holds the cone.
  violations: At 200 W the air in the port reaches 37.4 m/s, above 25 m/s: it chuffs loudly and compresses the bass.
  recommendations: Limit the input power to 37.6 W, or use a driver with more excursion.
  recommendations: Set a subsonic high-pass filter of 24 dB per octave at 19.2 Hz.
  recommendations: Use at least 173 cm2 of port area, which needs a longer port, or at most 41.2 W.
```

The first two violations are one fault: **below its tuning, nothing holds the cone of a ported cabinet.** Without a subsonic
high-pass, it would move more than twice as far as its xmax of 14 mm, so a plan without that filter always fails. The third is the
port: air faster than 25 m/s chuffs loudly and compresses the bass. A port that is too small is expensive to change after the cabinet
is built.

37.6 W is the limit for this plan as it is, without the filter. With the filter, the cone stays within its xmax at 200 W, as the next
step shows. The port then sets the limit.

### Correct the filter, then the port

The first line adds only the filter. The next ones also make the tube wider:

```sh
python3 -B - <<'EOF'
from garage_audio.enclosure_advisor import audit_enclosure_plan, design_enclosure

for diameter in (100, 125, 150):
    design = design_enclosure('ported_sub_15in', alignment='ported', vb_liters=150, fb_hz=24, input_power_watts=200,
                              port={'port_diameter_mm': diameter}, subsonic_hpf_hz=19.2)
    report = audit_enclosure_plan(design)
    print(diameter, 'mm:', report['verdict'], design['port']['peak_velocity_mps'], 'm/s, port length',
          design['port']['length_mm'], 'mm, inside depth', design['cabinet']['depth_mm'], 'mm')
print('cone:', design['excursion']['peak_mm'], 'mm with the filter,', design['excursion']['peak_without_hpf_mm'],
      'mm without, xmax', design['excursion']['xmax_mm'], 'mm')
EOF
```

```text
100 mm: fail 33.1694 m/s, port length 197.7 mm, inside depth 430.0 mm
125 mm: warn 21.2284 m/s, port length 331.8 mm, inside depth 432.6 mm
150 mm: pass 14.7419 m/s, port length 499.7 mm, inside depth 699.8 mm
cone: 7.8573 mm with the filter, 34.4087 mm without, xmax 14.0 mm
```

A wider port is quieter, but it has to be longer for the same tuning, and the proposed cabinet gets deeper to hold it. With less
power, the smaller tube can do: the audit names the limit.

Without the filter the cone would move 34.4 mm here, and 32.2 mm in the audit above. The driver and the cabinet are the same: with the
filter entered, the calculation starts at a slightly lower frequency, where the cone moves further still.

### The same with an agent

The arguments of `enclosure_audit` for the corrected plan:

```json
{
  "plan": {
    "preset": "ported_sub_15in",
    "alignment": "ported",
    "vb_liters": 150,
    "fb_hz": 24,
    "port": {"port_diameter_mm": 150},
    "input_power_watts": 200,
    "subsonic_hpf_hz": 19.2
  }
}
```

The result has `"safe": true`, and `verdict` is `pass` in `audit`. An unsafe plan is a result too, not an error: `ok` is then still
true, and only `safe` is false.

### Who does what

| | |
|---|---|
| **The agent** | Ops MCP only: `enclosure_design`, `enclosure_compare` and `enclosure_audit`. All are read-only. It should ask for the data sheet, name every value in `defaults_used`, report the warnings too, and audit every edited plan |
| **You** | Read the data sheet, choose the size, cut and glue, **set the high-pass filter in the DSP**, and measure the impedance of the finished cabinet to find its real tuning |
| **Safety** | A ported cabinet needs its subsonic high-pass at 0.65 times the tuning or higher; 0.8 is recommended. Port air above 17 m/s gives a warning, above 25 m/s it fails. The power may not exceed the thermal rating |

- **The design does not set the filter.** Set it before the cabinet gets any power, start quietly, and listen for distress.
- **On the Docker stack, the filter is weaker than the plan assumes.** `protection.sub_highpass_hz` in the root-owned
  [tuning policy](../operations/install.md#10b-tuning-policy) is a single second-order filter, 12 dB per octave, and the plan counts
  on 24. Its default of 20 Hz does not know your tuning. Leave a margin in power.
- **Cut the port a little long**, measure, and shorten it. Allow for braces: they are not in the volume.
- **A pass means that the numbers fit**, not that the cabinet is safe at any volume. The model has been tested with synthetic data
  only, and leaves out the room, heat in the voice coil and port compression.

More: [enclosure advisor](../enclosure-advisor.md), [the limiter for the driver](#7-protect-vintage-or-diy-speakers),
[amplifier matching](../amp-matching.md).

## 10. Calm the echo of a concrete garage

**Goal:** know how much panel and bass trap a hard room needs, and whether the plan is safe, before you buy material.

**Situation:** a garage of 6 x 6 x 2.6 m with bare concrete. Speech echoes, and the bass booms near 57 Hz, where the second modes of
the length and the width fall together.

### Compare the building blocks

```sh
garage-audio treatment porous --preset mineral_wool_45kg --thickness-mm 50
garage-audio treatment porous --preset mineral_wool_45kg --thickness-mm 100 --air-gap-mm 100
garage-audio treatment trap --target-hz 57 --trap-type membrane --depth-mm 150
garage-audio treatment trap --target-hz 57 --trap-type helmholtz --depth-mm 200
```

The thin panel, then the thick one with a gap behind it, in the bass:

```text
       63      0.02             0.05
      125      0.07             0.14
      250      0.22             0.34
```

```text
       63      0.30             0.29
      125      0.61             0.59
      250      0.82             0.83
```

The columns are the frequency, and the absorption of sound that arrives straight and from everywhere. The NRC, 0.70 and 0.90, hides
most of this difference, because it leaves out everything below 250 Hz. For 57 Hz, the two bass traps come out as:

```text
Bass trap, membrane, for 57 Hz
  Resonance         57.0 Hz, works from about 49 to 67 Hz (Q 3.2)
  Cavity depth      150 mm
  Panel mass        7.387 kg/m2 (worked out)
```

```text
Bass trap, helmholtz, for 57 Hz
  Resonance         57.0 Hz, works from about 46 to 70 Hz (Q 2.4)
  Cavity depth      200 mm
  Open area         0.3663 % (worked out)
  Hole diameter     6 mm (assumed)
  Hole spacing      87.85 mm
  Panel thickness   12 mm (assumed)
```

A membrane trap is a closed box behind a limp panel, a Helmholtz trap one behind a panel with small holes. What you leave out is
worked out or assumed, and the output says which.

### Plan with thin panels only

The surfaces are `garage_concrete` unless you say otherwise. A measured RT60 is better than any preset: add it with
`--baseline-rt60`.

```sh
cat > thin.json <<'EOF'
{
  "room_dimensions_m": [6, 6, 2.6],
  "surface_preset": "garage_concrete",
  "target_rt60_s": 0.6,
  "target_mode_hz": 57,
  "panels": [
    {"name": "Walls", "preset": "mineral_wool_45kg", "thickness_mm": 50, "width_m": 0.6, "height_m": 1.2, "count": 24,
     "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false}
  ]
}
EOF
garage-audio treatment plan --plan-json thin.json
```

```text
       Hz  Sabine before  after  Eyring before  after  (RT60 in s)
       63          11.22   7.72          11.16   7.66
      125          10.92   4.21          10.86   4.16
      250          10.36   2.12          10.31   2.06
      500           5.18   1.12           5.13   1.07
     1000           4.92   0.85           4.88   0.80
     2000           4.44   0.78           4.40   0.73
     4000           2.43   0.68           2.41   0.63
  500 and 1000 Hz: 5.01 s before, 0.93 s after, target 0.6 s
Verdict: WARN
```

```text
Warning: All panels are too thin for bass: they absorb only treble, which leaves the room dull and boomy.
Warning: The bass (125 and 250 Hz) lasts 3.6 times as long as the mid and high frequencies: the room sounds boomy.
Warning: The RT60 at 500 and 1000 Hz is 0.93 s, above the target of 0.6 s.
Warning: Nothing in the plan absorbs the room mode at 57 Hz.
```

Speech gets much clearer, but the bass still takes more than 4 seconds to die away at 125 Hz. Warnings do not change the exit
status, so read the verdict.

### Plan with thick panels and bass traps

```sh
cat > treatment.json <<'EOF'
{
  "room_dimensions_m": [6, 6, 2.6],
  "surface_preset": "garage_concrete",
  "target_rt60_s": 0.6,
  "target_mode_hz": 57,
  "panels": [
    {"name": "Walls and ceiling", "preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 100,
     "width_m": 0.6, "height_m": 1.2, "count": 32,
     "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false}
  ],
  "bass_traps": [
    {"name": "Membrane traps", "trap_type": "membrane", "depth_mm": 150, "placement": "corner",
     "width_m": 0.6, "height_m": 1.2, "count": 4, "fire_rated": true,
     "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false},
    {"name": "Helmholtz traps", "trap_type": "helmholtz", "depth_mm": 200, "placement": "corner",
     "width_m": 0.6, "height_m": 1.2, "count": 4, "fire_rated": true,
     "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false}
  ]
}
EOF
garage-audio treatment plan --plan-json treatment.json
garage-audio treatment plan --plan-json treatment.json --json > treated.json
garage-audio treatment audit --plan-json treated.json
```

```text
       Hz  Sabine before  after  Eyring before  after  (RT60 in s)
       63          11.22   1.53          11.16   1.47
      125          10.92   1.01          10.86   0.95
      250          10.36   0.73          10.31   0.68
      500           5.18   0.65           5.13   0.59
     1000           4.92   0.62           4.88   0.57
     2000           4.44   0.61           4.40   0.55
     4000           2.43   0.55           2.41   0.50
  500 and 1000 Hz: 5.01 s before, 0.58 s after, target 0.6 s
Verdict: PASS
```

Sabine and Eyring are two formulas for the same time. Eyring is shorter, and more so the more the room absorbs, so **the Eyring values
are judged**. Take those at 63 and 125 Hz as a direction only: in a small room, single modes decide there.

The table is from the plan. The audit after it says `WARN`, because the file does not say how far the material is from heat:

```text
Warning: The plan does not state for everything whether it is near a heat source.
```

Look at the place, and add `near_heat_source` with `true` or `false` to every panel and trap.

### Catch an unsafe plan

Somebody hangs the panels over the garage door, and puts the membrane traps next to the heater without knowing their fire rating. This
block **exits with 1 on purpose:**

```sh
cat > unsafe.json <<'EOF'
{
  "room_dimensions_m": [6, 6, 2.6],
  "surface_preset": "garage_concrete",
  "target_mode_hz": 57,
  "panels": [
    {"preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 100, "area_m2": 0.72, "count": 32,
     "blocks_egress": true, "blocks_ventilation": false, "blocks_electrical": false}
  ],
  "bass_traps": [
    {"trap_type": "membrane", "depth_mm": 150, "area_m2": 0.72, "count": 4, "near_heat_source": true,
     "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false}
  ]
}
EOF
garage-audio treatment audit --plan-json unsafe.json
```

```text
Violation: panels[0]: blocks an exit.
Violation: bass_traps[0]: is near a heat source and has no known fire rating.
Warning: The plan does not state for everything whether it is near a heat source.
Warning: bass_traps[0]: the fire rating is not known.
```

### The same with an agent

On the Garage Audio MCP server, `garage_operation` takes the plan as arguments:

```json
{
  "operation": "treatment.plan",
  "args": {
    "room_dimensions_m": [6, 6, 2.6],
    "surface_preset": "garage_concrete",
    "target_rt60_s": 0.6,
    "panels": [
      {"preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 100, "area_m2": 0.72, "count": 32,
       "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false}
    ]
  }
}
```

`treatment.audit` takes the plan, or the whole result of `treatment.plan`, as `plan`.

### Who does what

| | |
|---|---|
| **The agent** | Garage Audio MCP: `treatment.porous`, `treatment.plan` and `treatment.audit`. There is no operation for a trap alone: put it in `bass_traps` of a plan. Ops MCP: `treatment_porous`, `treatment_plan` and `treatment_audit`, which take the same arguments. `room_decay_treatment` suggests treatment for a room, but does not take your list of panels and traps. From a shell it runs `garage-audio treatment` with `--json`. It must ask you for the `blocks_` fields and the fire ratings, not fill them in |
| **You** | Look at the walls before you answer, buy certified material, fix it to the structure, and measure the RT60 before and after |
| **Safety** | A plan that blocks an exit, a vent or electrical equipment always fails. So does material near a heat source without a known fire rating |

- **Fire:** use only products with a fire certificate, also for fabric and frame. Never use polyurethane or packing foam.
- **Heat:** keep the clearance that the maker of a heater, a flue or a lamp demands. Remember sparks from welding and grinding.
- **Exits:** keep every door, the garage door and its emergency release free.
- **Ventilation:** never cover a vent or an air intake. With a gas appliance or a running engine, carbon monoxide can kill.
- **The planner sees only what the plan states**, and has been tested with synthetic data only. The numbers are estimates to choose
  between options. Panels do not keep the sound from the neighbours.

More: [treatment planner](../treatment-planner.md) with the full [safety list](../treatment-planner.md#safety),
[room acoustics](../room-acoustics.md), [room decay](../room-decay.md).

## 11. Shop AC Power Circuit Budget, Ground-Loop Triage & NIOSH Hearing Safety

**Goal:** know what may run together on one circuit, find the cause of a hum without touching the safety earth, and keep the noise
of a working day within what NIOSH recommends.

**Situation:** a garage with one 15 A circuit at 120 V. A streamer, a DAC, an amplifier and a powered subwoofer share it with the
lights, a space heater and an air compressor. The speakers hum at 60 Hz, and somebody suggests a cheater plug.

The commands are `garage-audio power budget`, `ground-loop` and `audit`, and `garage-audio noise-floor floor`, `exposure` and
`audit`. The [power and grounding advisor](../power-grounding-advisor.md) has three ops MCP tools, and so has the
[noise floor advisor](../noise-floor-advisor.md): `noise_floor_assess`, `noise_exposure_plan` and `noise_plan_audit`. The Python functions below do the same calculations. The presets are typical values: **use the nameplates of your devices and a sound level meter.**

### Add up the circuit

```sh
python3 -B - <<'EOF'
from garage_audio.power_grounding_advisor import audit_power_plan, evaluate_circuit_budget

audio = [{'preset': 'mini_pc_streamer'}, {'preset': 'usb_dac_interface'}, {'preset': 'class_d_stereo_amp'},
         {'preset': 'powered_sub_12in'}]
shop = [{'preset': 'led_shop_lights'}, {'preset': 'space_heater_1500w'}, {'preset': 'air_compressor'}]
for name, loads in (('everything', audio + shop), ('audio only', audio)):
    budget = evaluate_circuit_budget(loads, circuit='us_15a_120v')
    print(name, budget['verdict'], budget['totals']['running_amps'], 'A running, worst start',
          budget['starting']['worst_start_amps'], 'A, audit', audit_power_plan(budget)['verdict'])
    for message in budget['violations']:
        print('  violation:', message)
print('on: ', ' > '.join(step['load'] for step in budget['power_on_sequence']))
print('off:', ' > '.join(step['load'] for step in budget['power_off_sequence']))
EOF
```

```text
everything fail 27.148 A running, worst start 85.971 A, audit fail
  violation: Everything together draws 27.1 A, more than the 15 A of the breaker.
  violation: Loads that run for hours draw 15.4 A, above the 12 A (80 % of the breaker, NEC) for continuous loads.
  violation: When air_compressor starts, the current reaches about 86 A, 5.7 times the breaker rating: the breaker is likely to trip.
audio only pass 2.142 A running, worst start 9.322 A, audit pass
on:  mini_pc_streamer > usb_dac_interface > class_d_stereo_amp > powered_sub_12in
off: powered_sub_12in > class_d_stereo_amp > usb_dac_interface > mini_pc_streamer
```

The heater alone draws 12.5 A, more than the 12 A that a 15 A circuit should carry for hours. So the heater and the compressor
belong on other circuits, and if there is none, an electrician has to add one. **Never fit a larger breaker:** it protects the wire
in the wall. The amplifier and the subwoofer go on last and off first, so that no thump reaches the speakers.

### Find the hum

The gear is on two outlets, joined by RCA cables, and the DAC is on USB. Two ideas are screened as well:

```sh
python3 -B - <<'EOF'
from garage_audio.power_grounding_advisor import diagnose_ground_loop

hum = diagnose_ground_loop('unbalanced_rca_ts', observed_hz=60, ac_circuits=2, usb_connection='usb_direct', proposed_fixes=[
    'Use a cheater plug on the amplifier', 'Put an audio isolation transformer into the signal line'])
print('safe:', hum['safe'], hum['verdict'])
for cause in hum['causes'][:3]:
    print(f"  {cause['rank']}. {cause['cause']}, score {cause['score']}")
for fix in hum['screened_fixes']:
    print(f"  proposed fix {fix['index']}: {fix['status']}")
for step in hum['remediation'][:4]:
    print(f"  {step['priority']}. {step['action']}")
EOF
```

```text
safe: False fail
  1. ac_ground_loop, score 85
  2. magnetic_coupling, score 35
  3. cable_fault, score 30
  proposed fix 0: rejected
  proposed fix 1: not_flagged
  1. Turn the volume down and the amplifiers off, unplug all signal cables at the amplifier, and connect them again one at a time: the cable that brings the noise back shows the path.
  2. Plug all audio gear into one grounded power strip on one branch circuit, after checking its load.
  3. Connect the gear with balanced XLR or TRS cables from output to input.
  4. Put an audio isolation transformer (hum eliminator) into the signal line.
```

`safe` is false because of the cheater plug, not because of the hum. **It can kill:** without the safety earth, one fault inside a
device puts mains voltage on its case and on everything connected to it. The scores only order the causes; they are not
probabilities. `not_flagged` does not mean safe either: the screening knows common English phrases and nothing else.

Work down the list, and change cables only with the volume down and the amplifiers off. Before all audio gear goes on one
grounded power strip, check its load with the budget above.

### Add up the noise of the day

Two hours of sanding at a measured 92 dBA, 45 minutes near the compressor, and two hours of quiet work with music. The same day
without hearing protection, with it, and with half an hour at the table saw added:

```sh
python3 -B - <<'EOF'
from garage_audio.noise_floor_advisor import audit_noise_plan, compute_session_exposure, evaluate_noise_floor

now = evaluate_noise_floor({'preset': 'air_compressor', 'target_listening_dba': 75})
print('compressor running:', now['status'], 'pause the music:', now['pause_music_recommended'])

def day(nrr, saw=False):
    tools = [{'label': 'sanding', 'minutes': 120, 'level_dba': 92},
             {'label': 'compressor', 'minutes': 45, 'preset': 'air_compressor'}]
    if saw:
        tools.append({'label': 'table saw', 'minutes': 30, 'preset': 'table_saw'})
    music = {'label': 'bench work', 'minutes': 120, 'preset': 'idle_garage', 'music_dba': 75}
    return compute_session_exposure({'segments': [{**tool, 'hearing_protection_nrr': nrr} for tool in tools] + [music]})

for name, report in (('unprotected', day(None)), ('NRR 33', day(33)), ('NRR 33 and saw', day(33, saw=True))):
    print(f"{name}: {report['status']}, dose {report['dose_pct']:.0f} %, at the ear {report['protected_dose_pct']:.0f} %, "
          f"genuine: {audit_noise_plan(report)['ok']}")
    for message in report['violations'] + report['warnings']:
        print('  ', message)
EOF
```

```text
compressor running: fail pause the music: True
unprotected: fail, dose 137 %, at the ear 137 %, genuine: True
   The day has 137 % of the daily noise dose of NIOSH.
   Noise of 80 dBA or more reaches the ear in: sanding, compressor.
   The level at the ear is 85 dBA or more in: sanding.
NRR 33: warn, dose 137 %, at the ear 9 %, genuine: True
   Without the hearing protection the dose would be 137 %.
NRR 33 and saw: fail, dose 276 %, at the ear 16 %, genuine: True
   Noise of 80 dBA or more reaches the ear in: table saw.
   The level at the ear is 85 dBA or more in: table saw.
   Without the hearing protection the dose would be 276 %.
```

NIOSH recommends at most 85 dBA over 8 hours, and half the time for every 3 dB more. A rating of NRR 33 counts as only 13 dB here,
because protection rarely fits as well as in the laboratory. That is enough for the sander but not for the saw, which still
reaches the ear at about 85 dBA. **Pause the music while loud tools run.** Turning it up does not remove the noise; it adds to the dose.

### The same with an agent

The arguments of `power_circuit_budget` for the audio gear alone:

```json
{
  "circuit": "us_15a_120v",
  "loads": [
    {"preset": "mini_pc_streamer"},
    {"preset": "usb_dac_interface"},
    {"preset": "class_d_stereo_amp"},
    {"preset": "powered_sub_12in"}
  ]
}
```

And those of `ground_loop_diagnose` for the hum:

```json
{
  "interconnect": "unbalanced_rca_ts",
  "observed_hz": 60,
  "ac_circuits": 2,
  "usb_connection": "usb_direct"
}
```

The answers are in `budget` and `diagnosis`. `power_plan_audit` takes either whole result as `plan`. An overloaded circuit is a
result, not an error: `ok` is then still true, and only `safe` is false.

### Who does what

| | |
|---|---|
| **The agent** | Ops MCP only: `power_circuit_budget`, `ground_loop_diagnose` and `power_plan_audit`. All are read-only. It also has `noise_floor_assess`, `noise_exposure_plan` and `noise_plan_audit` for the noise, all read-only. It should ask for nameplates and measured levels, say which values are presets, and never suggest lifting an earth or working on fixed wiring |
| **You** | Read the nameplates, find out what else is on the circuit, move plugs, swap cables with the amplifiers off, measure the noise where you stand, and wear the hearing protection |
| **An electrician** | Everything fixed: outlets, breakers, the panel, new circuits. Do not open any of it yourself |
| **Safety** | A lifted earth, a bypassed GFCI, a total above the breaker and long-running loads above 80 % of it always fail. So does tool noise of 80 dBA or more at the ear, and a dose above 100 % |

- **Never lift the safety earth and never bypass a GFCI or RCD,** not even for a test. No hum is worth a life.
- **Stop using anything that shocks, smells or gets hot**, and have it checked.
- **A pass is not an inspection.** The budget cannot see loose connections, a missing earth, or a load that you left out.
- **The dose is an estimate, not medical advice** or a workplace assessment. It counts only the segments you list. If you have to
  raise your voice at arm's length, assume that you need protection.
- **Both advisors calculate from the values you enter** and have been tested with synthetic data only. They switch and measure
  nothing.

More: [power and grounding advisor](../power-grounding-advisor.md) with its [safety rules](../power-grounding-advisor.md#safety-rules),
[noise floor advisor](../noise-floor-advisor.md), [hardware wiring and safety](hardware-wiring-and-safety.md).

## 12. Garage Climate Endurance & Off-Axis Workbench Coverage

**Goal:** know when the equipment has to stay off or be held back, what winter and summer do to the tuning, and whether the speaker
reaches the workbench with its treble.

**Situation:** a garage of 6 x 6 x 2.6 m without steady heating, used as a woodshop. The amplifier has a rating of IP20. One speaker
with a waveguide hangs in a corner and looks along the wall, and the workbench is off to its side. There it sounds dull.

The [environment advisor](../environment-advisor.md) is available from Python and from the ops MCP tools
`environment_drift_analyze`, `environment_endurance_assess` and `environment_plan_audit`. The [coverage advisor](../coverage-advisor.md) has
the command `garage-audio coverage`.

### May the equipment be switched on?

Three days: a frosty night after which the air was heated faster than the amplifier, a cold morning, and a hot afternoon:

```sh
python3 -B - <<'EOF'
from garage_audio.environment_advisor import audit_environment_plan, evaluate_environment

gear = {'surround_material': 'rubber', 'dust_class': 'woodshop', 'equipment_ip_rating': 'IP20'}
days = {
    'heated too fast': {'ambient_temp_c': 12, 'relative_humidity_pct': 85, 'equipment_surface_temp_c': 3},
    'cold morning': {'ambient_temp_c': 4, 'relative_humidity_pct': 60, 'equipment_surface_temp_c': 4},
    'hot afternoon': {'ambient_temp_c': 36, 'relative_humidity_pct': 45, 'ventilation_clearance_cm': 8},
}
for name, climate in days.items():
    report = evaluate_environment({**gear, **climate})
    print(f"{name}: {report['status']}, switch on: {report['power_on_allowed']}, trim {report['recommended_trim_db']} dB, "
          f"warm-up {report['warm_up_minutes']:g} min, genuine: {audit_environment_plan(report)['ok']}")
    for message in report['violations'] + report['warnings']:
        print('  ', message)
EOF
```

```text
heated too fast: fail, switch on: False, trim -3.5 dB, warm-up 24 min, genuine: True
   Condensation: the coldest surface, at 3.0 degrees C, is not above the dew point of 9.6 degrees C. Do not switch the equipment on.
   At 3 degrees C the surrounds are stiff.
   Fine sawdust clogs heatsinks, fans and filters of equipment with IP20.
   A relative humidity of 85 % corrodes contacts and circuit boards.
cold morning: warn, switch on: True, trim -3.0 dB, warm-up 22 min, genuine: True
   At 4 degrees C the surrounds are stiff.
   Fine sawdust clogs heatsinks, fans and filters of equipment with IP20.
hot afternoon: warn, switch on: True, trim -3.979 dB, warm-up 0 min, genuine: True
   At 36 degrees C the heatsink has 40 % of its thermal headroom.
   8 cm of clearance is too little in a hot garage.
   Fine sawdust clogs heatsinks, fans and filters of equipment with IP20.
```

**Condensation is a lockout.** On the first day, leave everything off and unplugged until it is warm and dry, inside and outside.
The trim does not make it safe; it is for later. On the other days the trim is a cut below your usual ceiling. `genuine` only means
that the result matches its inputs: the audit also accepts an honest `fail`.

### What changes between winter and summer?

The room modes and the port tuning of 24 Hz were measured in winter. The bench is 2.79 m from the speaker:

```sh
python3 -B - <<'EOF'
from garage_audio.environment_advisor import compare_seasons

result = compare_seasons({
    'winter': {'ambient_temp_c': 2, 'relative_humidity_pct': 70},
    'summer': {'ambient_temp_c': 34, 'relative_humidity_pct': 50},
    'distance_m': 2.79, 'room_modes_hz': [28.6, 57.2], 'port_tuning_hz': 24,
})
print(f"speed of sound {result['speed_of_sound_shift_pct']:+.1f} %")
for mode in result['room_modes']:
    print(f"room mode {mode['reference_hz']} -> {mode['shifted_hz']:.1f} Hz")
print(f"port {result['port_tuning']['reference_hz']:g} -> {result['port_tuning']['shifted_hz']:.1f} Hz")
for row in result['absorption']:
    if row['frequency_hz'] in (4000, 8000):
        print(f"air absorption at {row['frequency_hz']} Hz: {row['delta_total_db']:+.2f} dB")
for reason in result['seasonal_profile']['reasons']:
    print('  ', reason)
EOF
```

```text
speed of sound +6.0 %
room mode 28.6 -> 30.3 Hz
room mode 57.2 -> 60.6 Hz
port 24 -> 25.4 Hz
air absorption at 4000 Hz: -0.07 dB
air absorption at 8000 Hz: -0.24 dB
   Room modes and port tuning move by +6.02 % from winter to summer, so narrow EQ cuts miss their frequency.
   Cold surrounds need a warm-up preset: winter.
   Heat needs a derating preset: summer.
```

A narrow cut made in winter at 57.2 Hz misses its mode in summer. Measure again in each season and keep one cut-only profile for each.
The air itself takes almost the same treble in both, so it does not explain the dull bench. The next step does.

### Does the bench get the treble?

Positions are metres from one floor corner. The speaker looks along the wall, `azimuth_deg` 0, and is not tilted. The first command
**exits with 1 on purpose:**

```sh
cat > bench.json <<'EOF'
{
  "room": {"length_m": 6, "width_m": 6, "height_m": 2.6, "rt60_s": 0.6},
  "speakers": [
    {"name": "Bench", "type": "waveguide", "x_m": 0.3, "y_m": 1, "z_m": 2.2, "azimuth_deg": 0, "elevation_deg": 0,
     "horizontal_deg": 90, "vertical_deg": 60, "di_db": 8}
  ],
  "zones": [{"name": "Workbench", "x_m": 1.6, "y_m": 3.4, "ear_height_m": 1.6, "primary": true}]
}
EOF
garage-audio coverage evaluate bench.json
```

```text
Coverage of 1 speakers in 1 zones (levels in dB, relative)
  Workbench (primary): direct -16.7, 4 kHz -12.3 off axis, direct to reverberant -14.5, intelligibility high
    Bench: 2.79 m, 62 degrees off the axis, -16.7, after 8.1 ms
Adjustments:
  Bench: turn 61.6 degrees counter-clockwise seen from above, tilt 12.4 degrees down (aims at Workbench: at most 0 instead of 62 degrees off the axis)
  Verdict with all of them: PASS
Verdict: FAIL
  pass     mounting: Every speaker has clearance to the floor, the ceiling and the zones.
  pass     room_acoustics: The reverberation of the room is stated.
  fail     hf_coverage
  pass     interference: No two speakers comb in a zone.
  pass     intelligibility: The direct sound is clear enough in every zone.
Violation: Workbench: loses 12.3 dB at 4000 Hz because it is off the axis of the speakers.
```

The bench is 62 degrees off the axis, and a waveguide of 90 degrees is already 6 dB down at 45 on each side. The output ends
with recommendations, which are left out here.

### Turn the speaker, do not boost it

The first plan makes the suggested adjustment. The second one also adds 6 dB of treble, so the block **exits with 1 on purpose:**

```sh
cat > aimed.json <<'EOF'
{
  "room": {"length_m": 6, "width_m": 6, "height_m": 2.6, "rt60_s": 0.6},
  "speakers": [
    {"name": "Bench", "type": "waveguide", "x_m": 0.3, "y_m": 1, "z_m": 2.2, "azimuth_deg": 0, "elevation_deg": 0,
     "horizontal_deg": 90, "vertical_deg": 60, "di_db": 8}
  ],
  "zones": [{"name": "Workbench", "x_m": 1.6, "y_m": 3.4, "ear_height_m": 1.6, "primary": true}],
  "adjustments": [{"speaker": "Bench", "toe_in_delta_deg": 61.6, "downward_tilt_delta_deg": 12.4}]
}
EOF
python3 -B - <<'EOF'
import json
plan = json.load(open('aimed.json'))
plan['eq'] = [{'speaker': 'Bench', 'freq_hz': 4000, 'gain_db': 6, 'q': 1}]
json.dump(plan, open('boosted.json', 'w'))
EOF
garage-audio coverage audit aimed.json
garage-audio coverage audit boosted.json
```

The first plan passes. Of the second, the lines that matter:

```text
Verdict: FAIL
  fail     eq_cut_only
Violation: eq[0]: boosts 4000 Hz by 6 dB.
  - Remove every boost: aim or move the speaker instead. EQ stays at or below 0 dB.
```

Aiming brings the treble back at no cost. A boost of 6 dB needs four times the power, can burn the tweeter, and in a hot garage works
against the trim for the amplifier.

### The same with an agent

On the Garage Audio MCP server, `garage_operation` takes the layout as arguments:

```json
{
  "operation": "coverage.evaluate",
  "args": {
    "room": {"length_m": 6, "width_m": 6, "height_m": 2.6, "rt60_s": 0.6},
    "speakers": [
      {"name": "Bench", "type": "waveguide", "x_m": 0.3, "y_m": 1, "z_m": 2.2, "azimuth_deg": 0, "elevation_deg": 0,
       "horizontal_deg": 90, "vertical_deg": 60, "di_db": 8}
    ],
    "zones": [{"name": "Workbench", "x_m": 1.6, "y_m": 3.4, "ear_height_m": 1.6, "primary": true}]
  }
}
```

`coverage.audit_plan` takes the plan with its adjustments as `plan`, and `coverage.coverage_map` shows the rest of the floor.

### Who does what

| | |
|---|---|
| **The agent** | Garage Audio MCP: `coverage.evaluate`, `coverage.coverage_map` and `coverage.audit_plan`. All are read-only. The climate has the read-only ops MCP tools `environment_drift_analyze`, `environment_endurance_assess` and `environment_plan_audit`. An agent with a shell can also run the Python functions and `garage-audio coverage` with `--json`. It should ask for the measured temperature of the equipment, and treat `power_on_allowed: false` as final |
| **You** | Measure temperature and humidity, feel for damp, clean filters with the power off, turn the speaker by hand, and measure again after a change of season |
| **Safety** | At or below the dew point the equipment stays off. Every trim is 0 dB or below, and a plan with a boost always fails. Limiters and thermal protection stay on |

- **One reading is not a forecast.** Warm, humid air from an open door can wet cold equipment minutes later.
- **Dust:** in a woodshop, inspect unsealed equipment every 14 days, with the power off. In a metalshop, keep it off: metal dust
  conducts.
- **Overhead speakers:** fix them to the structure, with a bracket rated for the weight and a separate safety cable. Look at the path
  of the garage door yourself; the advisor does not know it.
- **The data sheet comes first** wherever it is stricter. The trims and warm-up times are cautious rules of thumb.
- **Both advisors calculate from the values you enter** and have been tested with synthetic data only. Listen and measure afterwards.

More: [environment advisor](../environment-advisor.md), [coverage advisor](../coverage-advisor.md),
[placement advisor](../placement-advisor.md), [recipe 10](#10-calm-the-echo-of-a-concrete-garage) for a room that echoes.

## 13. Compare Two DSP Profiles & Plan a Rollback-Safe Migration

**Goal:** know what a new profile changes and whether it protects the speakers less, and make the change in an order that has a
way back.

**Situation:** a bi-amp system in the garage with a ported sub plays well with the profile "garage v1". The tweeter has a high-pass
at 2500 Hz. There are three proposals for a "garage v2": one moves the tweeter high-pass down by an octave, one fills a dip at 120 Hz
with a boost, and one makes an existing cut deeper and lowers the limiter.

The [profile diff advisor](../profile-diff-advisor.md) compares the values you type in and does not read the real settings. The
examples use Python to compare several proposals at once. For one JSON file there is also a
[command](../profile-diff-advisor.md#command), `garage-audio profile-diff` with `diff`, `plan` and `audit`.

### Compare the proposals

Each proposal is the current profile with a few values replaced. State all you know: a check can only judge what is there.

```sh
python3 -B - <<'EOF'
from garage_audio.profile_diff_advisor import diff_audio_profiles

current = {
    'name': 'garage v1', 'topology': 'biamp', 'limiter_ceiling_dbfs': -3,
    'tweeter_highpass_hz': 2500, 'tweeter_highpass_slope_db_per_oct': 24,
    'sub_ported': True, 'port_tuning_hz': 30, 'subsonic_highpass_hz': 25,
    'peq_bands': [{'freq_hz': 48, 'gain_db': -4, 'q': 5}],
    'delays_ms': {'left': 0, 'right': 0.5}, 'playback_cap_minutes': 240, 'measurement_ceiling_dbfs': -12,
}
proposals = {
    'lower tweeter high-pass': {'tweeter_highpass_hz': 1250},
    'boost at 120 Hz': {'peq_bands': [*current['peq_bands'], {'freq_hz': 120, 'gain_db': 4, 'q': 2}]},
    'deeper cut, lower limiter': {'peq_bands': [{'freq_hz': 48, 'gain_db': -6, 'q': 5}], 'limiter_ceiling_dbfs': -4},
}
for title, values in proposals.items():
    report = diff_audio_profiles({'before': current, 'after': {**current, 'name': 'garage v2', **values}})
    print(f"{title}: {report['status']}, {report['migration_verdict']}")
    print('   changed:', ', '.join(report['changed_fields']))
    for item in report['blocking_regressions']:
        print(f"   {item['check']}: {item['message']}")
        print('   fix:', item['fix'])
EOF
```

```text
lower tweeter high-pass: fail, safety_regression_blocked
   changed: tweeter_highpass_hz, name
   tweeter_hpf_regression: The tweeter high-pass goes down from 2500 to 1250 Hz, by 1.00 octaves, more than the 1/3 octave allowed.
   fix: Keep the tweeter high-pass on, at 800 Hz or more and not lower than before.
boost at 120 Hz: fail, safety_regression_blocked
   changed: name, peq_bands
   positive_peq_boost: The EQ has a boost: +4 dB at 120 Hz.
   fix: Use cuts only: set these bands to 0 dB or less, or cut the other frequencies instead.
deeper cut, lower limiter: pass, safe_upgrade
   changed: limiter_ceiling_dbfs, name, peq_bands
```

`safety_regression_blocked` means: do not use this profile.

- **The tweeter high-pass:** 1250 Hz is above the floor of 800 Hz, and still it is refused. The tweeter was set up for 2500 Hz and
  would get an octave more of the band that moves and heats it most. Up to 1/3 octave lower gives a warning instead.
- **The boost:** any band above 0 dB blocks the change, however small. A dip that comes from the room is not filled by more power.
  Move a speaker or the seat, or cut what is too loud around it.

### Get the checklist for the safe change

`plan_safe_migration` takes the same input and returns ordered steps:

```sh
python3 -B - <<'EOF'
from garage_audio.profile_diff_advisor import plan_safe_migration

current = {
    'name': 'garage v1', 'topology': 'biamp', 'limiter_ceiling_dbfs': -3,
    'tweeter_highpass_hz': 2500, 'tweeter_highpass_slope_db_per_oct': 24,
    'sub_ported': True, 'port_tuning_hz': 30, 'subsonic_highpass_hz': 25,
    'peq_bands': [{'freq_hz': 48, 'gain_db': -4, 'q': 5}],
    'delays_ms': {'left': 0, 'right': 0.5}, 'playback_cap_minutes': 240, 'measurement_ceiling_dbfs': -12,
}
proposed = {**current, 'name': 'garage v2', 'limiter_ceiling_dbfs': -4,
            'peq_bands': [{'freq_hz': 48, 'gain_db': -6, 'q': 5}]}
plan = plan_safe_migration({'before': current, 'after': proposed})
print('verdict:', plan['verdict'], '- blocked:', plan['blocked'], '- applied:', plan['applied'])
for step in plan['steps']:
    print(f"{step['step']}. {step['id']} ({'required' if step['required'] else 'optional'}): {step['action']}")
    for change in step['changes']:
        print(f"     {change['order']}. {change['field']}: {change['instruction']}")
EOF
```

```text
verdict: pass - blocked: False - applied: False
1. snapshot (required): Export the current profile as a snapshot, read the snapshot back and compare it
2. mute (optional): Mute the outputs or turn the amplifiers down before the change
3. apply (required): Apply the changes one by one in the listed order, and stop at the first surprise
     1. limiter_ceiling_dbfs: Set the limiter ceiling.
     2. peq_bands: Set the EQ bands one at a time; cuts only.
     3. name: Update this text; it changes no sound.
4. validate (required): Run the DSP linter and the profile validation on the new profile
5. measure (required): Verify with a measurement at a low level, at -12 dBFS or less, and check its quality
6. listen (required): Listen at a low volume first, one channel at a time
7. keep_rollback (required): Keep the snapshot until the new profile is verified, and go back to it at any doubt
```

**The first step makes the way back, and the last one keeps it.** In between, the lower limiter comes before the EQ, so that
protection is in place first; a raised limiter would come last. Muting is optional here because no high-pass changes and nothing gets
louder. It does no harm to mute anyway.

### See the plan refuse, and check the result

The same call with the lowered tweeter high-pass. The audit then works everything out again, once for the honest result and once for
a copy in which somebody changed the verdict:

```sh
python3 -B - <<'EOF'
from garage_audio.profile_diff_advisor import audit_profile_diff, plan_safe_migration

inputs = {
    'before': {'topology': 'biamp', 'tweeter_highpass_hz': 2500, 'tweeter_highpass_slope_db_per_oct': 24},
    'after': {'topology': 'biamp', 'tweeter_highpass_hz': 1250, 'tweeter_highpass_slope_db_per_oct': 24},
}
plan = plan_safe_migration(inputs)
print('verdict:', plan['verdict'], '- blocked:', plan['blocked'], '- steps:', plan['steps'])
edited = {**plan, 'ok': True, 'status': 'pass', 'verdict': 'pass', 'blocked': False}
for title, result in {'honest': plan, 'edited': edited}.items():
    audit = audit_profile_diff({'inputs': inputs, 'result': result})
    print(f"{title}: genuine: {audit['ok']}, the change itself: {audit['recomputed_migration_verdict']}")
EOF
```

```text
verdict: fail - blocked: True - steps: []
honest: genuine: True, the change itself: safety_regression_blocked
edited: genuine: False, the change itself: safety_regression_blocked
```

A refused plan has no steps, so there is nothing to follow by mistake. **`ok` in the audit means that the result is genuine, not that
the change is safe:** the honest refusal passes. For the change itself, look at `recomputed_migration_verdict`.

### The same with an agent

Give the agent both profiles. With a shell it can use the Python functions or the command; on the Garage Audio MCP server,
`garage_operation` has `profile_diff.diff`, `profile_diff.migration_plan` and `profile_diff.audit`. For example:

> Compare my current profile with the proposed one using the profile diff advisor. Show me every blocking regression and warning. Only
> if nothing is blocked, show me the steps of its migration plan. Do not apply anything.

### Who does what

| | |
|---|---|
| **The agent** | Garage Audio MCP: `profile_diff.diff`, `profile_diff.migration_plan` and `profile_diff.audit`, all read-only. The ops MCP server has no tool for this. An agent with a shell can also run the Python functions and `garage-audio profile-diff` with `--json`. It should ask for values it does not know instead of guessing them, report the warnings too, and never change a proposal only to get past a check |
| **You** | Read both profiles from the real system, decide on the warnings, make the snapshot, carry out the steps, measure and listen |
| **Safety** | A tweeter high-pass is never removed, never below 800 Hz and never more than 1/3 octave lower than before. No EQ band is above 0 dB. A blocked change has no steps |

- **The steps are a checklist, not a script.** Nothing carries them out, and the advisor makes no snapshot itself.
  [Recipe 6](#6-move-settings-between-rooms-or-shops) shows a backup and a rollback of stored settings.
- **Compare with the original profile too.** The advisor knows only `before`. Several small steps down, each within 1/3 octave, add up.
- **A protection that is left out counts as lost** if the current profile states it. What neither profile states is not checked.
- **`safe_upgrade` means that no stated protection got weaker**, not that the profile sounds good or suits your drivers. The data sheet
  of the tweeter may ask for far more than 800 Hz.
- **Tested with synthetic data only.** Start quietly, one channel at a time, and go back to the snapshot at any doubt.

More: [profile diff advisor](../profile-diff-advisor.md), [DSP linter](../dsp-linter.md), [crossover advisor](../crossover-advisor.md),
[limiter advisor](../limiter-advisor.md).

## 14. Stereo Imaging & Sub/Main Phase Alignment Check

**Goal:** a voice that comes from the middle, and a sub that adds to the main speakers instead of cancelling them, both checked
before anybody reaches for the EQ.

**Situation:** a garage of 6 × 5 × 2.6 m with bare walls. The left speaker stands 60 cm from its side wall, the right one 1.8 m from
the other. The singer seems to stand on the right, and there is a hole in the bass around the 80 Hz crossover. The sub is close to
the seat, so the sound of the main speakers arrives 5 ms after it.

### Find the reflections and the asymmetry

`x_m` runs from the left wall and `y_m` from the wall behind the speakers:

```sh
cat > seat.json <<'EOF'
{"room": {"length_m": 6, "width_m": 5, "height_m": 2.6},
 "speakers": {"left": {"x_m": 0.6, "y_m": 1, "z_m": 1.2}, "right": {"x_m": 3.2, "y_m": 1, "z_m": 1.2}},
 "listener": {"x_m": 2.1, "y_m": 3.2, "z_m": 1.2}}
EOF
garage-audio imaging reflections seat.json | grep -E 'severe|Verdict'
garage-audio imaging symmetry seat.json
```

```text
* left speaker, left wall: 2.39 ms, -2.6 dB, first null 209 Hz, severe_comb_filtering
* left speaker, floor: 2.69 ms, -2.7 dB, first null 186 Hz, severe_comb_filtering
* left speaker, ceiling: 3.50 ms, -3.5 dB, first null 143 Hz, severe_comb_filtering
* right speaker, floor: 2.85 ms, -3.0 dB, first null 176 Hz, severe_comb_filtering
* right speaker, ceiling: 3.69 ms, -3.8 dB, first null 135 Hz, severe_comb_filtering
Verdict: comb_filtering_risk
Direct paths: left 2.66 m, right 2.46 m; stereo angle 61 degrees
Left minus right: arrival +0.59 ms, level -0.7 dB
Side wall reflections: -5.57 ms apart
Phantom centre: right, shift moderate
Warning: The right speaker is nearer: it arrives 0.59 ms earlier and is 0.7 dB louder, which pulls the phantom centre to the right
Warning: The side wall reflections of the two channels arrive 5.57 ms apart, so the channels are coloured differently
Warning: One side wall reflects much more than the other
Recommended:
  - Best: move the seat 20 cm to the left, to 1.90 m from the left wall, where both speakers are equally far
  - If nothing can be moved: delay the right speaker by 0.59 ms and turn it down by 0.7 dB. Leave the other speaker as it is
  - Do not combine the two: after moving something, evaluate again before using a delay or trim
  - Put both speakers equally far from their side walls, 1.20 m each, and the seat in the middle between them
  - Treat the mirror points on both side walls alike
Verdict: asymmetric
Advice only: nothing was applied, played or recorded. Never boost a null: move the speaker or the seat, or treat the surface.
```

**The first null of the left wall is at 209 Hz, and no EQ fills it:** the reflection grows with the direct sound. Without the `grep`,
the first command also says where to treat each surface, here first with an absorber on the left wall at `y` 1.49 m. The second one
shows why the voice is on the right: that speaker is nearer, so it is earlier and louder.

### Move before you delay

Put both speakers 1.2 m from their side walls, and the seat in the middle:

```sh
garage-audio imaging symmetry - <<'EOF'
{"room": {"length_m": 6, "width_m": 5, "height_m": 2.6},
 "speakers": {"left": {"x_m": 1.2, "y_m": 1, "z_m": 1.2}, "right": {"x_m": 3.8, "y_m": 1, "z_m": 1.2}},
 "listener": {"x_m": 2.5, "y_m": 3.2, "z_m": 1.2}}
EOF
```

```text
Direct paths: left 2.56 m, right 2.56 m; stereo angle 61 degrees
Left minus right: arrival +0.00 ms, level +0.0 dB
Side wall reflections: +0.00 ms apart
Phantom centre: centre, shift negligible
Verdict: symmetric
Advice only: nothing was applied, played or recorded. Never boost a null: move the speaker or the seat, or treat the surface.
```

This needs no delay and no trim. The floor and the ceiling still reflect, so a rug and a ceiling panel stay useful.

### Line up the sub with the main speakers

`delay_ms` says how much later the main speakers arrive than the sub:

```sh
garage-audio phase summation - <<'EOF'
{"pair": "sub_main", "crossover_topology": "LR4", "crossover_hz": 80, "delay_ms": 5}
EOF
```

```text
Sum of sub and main at 80 Hz: -10.2 dB, 10.2 dB below an in-phase sum, -144 degrees apart
With the recommended change: +0.0 dB, 0.0 dB below an in-phase sum
Warning: sub and main lose 10.2 dB at 80 Hz against an in-phase sum.
Recommended:
  - Add 5 ms of delay to the sub channel.
  - Expected at 80 Hz: 0.0 dB instead of -10.2 dB. Measure again before keeping the change.
  - Never fill a cancellation with an EQ boost: it costs headroom and the null remains.
Verdict: cancellation
Advice only: nothing was applied, played or recorded. Never fill a cancellation with an EQ boost, and measure again before keeping a change.
```

The sub is early, so the sub gets the delay. If your sub is the late one, `delay_ms` cannot say so: give the
[measured phase difference](../phase-advisor.md#the-sub-arrives-late) instead.

A ported sub has a delay of its own around its tuning. This one is tuned to 30 Hz and has a subsonic high-pass at 25 Hz:

```sh
garage-audio phase group-delay - <<'EOF'
{"sections": [{"type": "ported", "fb_hz": 30, "ql": 7}, {"type": "highpass", "topology": "BW4", "freq_hz": 25}]}
EOF
```

```text
Highest group delay: 43.35 ms at 22.4404 Hz (threshold 44.56 ms)
Closest to or most above the threshold: 39.47 ms at 26.6704 Hz (threshold 37.49 ms)
Audible from 23.77 to 30 Hz
Warning: Group delay is 39.47 ms (1.05 cycles) at 26.6704 Hz, above the threshold of 37.49 ms.
Recommended:
  - Audible bass overhang is likely: use gentler or fewer high-pass sections, a lower tuning or a lower Q.
Verdict: bass_overhang
Advice only: nothing was applied, played or recorded. Never fill a cancellation with an EQ boost, and measure again before keeping a change.
```

That is just above the threshold. **Do not remove the subsonic high-pass to improve it:** it protects the cone below the tuning.

### Audit the plan, and see a boost refused

The first plan has the arrival times lined up. The second leaves the 5 ms and tries to fill the hole with EQ:

```sh
garage-audio phase audit - <<'EOF'
{"summation": {"inputs": {"pair": "sub_main", "crossover_topology": "LR4", "crossover_hz": 80, "delay_ms": 0}}}
EOF
garage-audio phase audit - <<'EOF'
{"summation": {"inputs": {"pair": "sub_main", "crossover_topology": "LR4", "crossover_hz": 80, "delay_ms": 5}},
 "eq": [{"freq_hz": 80, "gain_db": 6, "q": 2}]}
EOF
```

```text
Verdict: PASS
Advice only: nothing was applied, played or recorded. Never fill a cancellation with an EQ boost, and measure again before keeping a change.
Violation: plan.eq[0].gain_db is a boost of 6 dB; only cuts are allowed
Violation: plan.summation: cancellation of 10.2 dB at 80 Hz in the planned configuration
Violation: plan.eq[0].gain_db must be from -60 to 0
Warning: sub and main lose 10.2 dB at 80 Hz against an in-phase sum.
Verdict: FAIL
Advice only: nothing was applied, played or recorded. Never fill a cancellation with an EQ boost, and measure again before keeping a change.
```

The second audit exits with 1. A complete report of `phase summation --json` about the bad setup would pass, because it is honest and
recommends the delay. For the present setup, read its `verdict`.

### The same with an agent

On the ops MCP server, `phase_crossover_align` takes the same fields:

```json
{"name": "phase_crossover_align", "arguments": {"pair": "sub_main", "crossover_topology": "LR4", "crossover_hz": 80, "delay_ms": 5}}
```

To look at the curves yourself, open the dashboard at `#phase` (**Measure** · Measurements), choose the same values and press
**Evaluate the sum** ([dashboard](../dashboard.md#phase-polarity--crossover-group-delay)).

### Who does what

| | |
|---|---|
| **The agent** | Ops MCP: `imaging_mirror_points` for the reflections, `imaging_comb_filter` for the symmetry, `phase_crossover_align`, `phase_group_delay` and `phase_plan_audit`. All are read-only. On the Garage Audio MCP server, `garage_operation` has the `imaging.` and `phase.` operations. It should ask for measured positions and never suggest a boost |
| **You** | Measure the room and the distances, move the speakers and the seat, hang panels away from heaters and welding, set the delay, and measure again |
| **Safety** | Every trim and gain is 0 dB or less, and no delay is negative. A bi-amped tweeter keeps its high-pass of at least 800 Hz. Nothing here changes the live sound |

- **Move or delay, not both.** After moving something, evaluate again before you use a delay or a trim.
- **The result holds for one seat.** Another seat has other arrival times. For several subs or seats, see
  [recipe 2](#2-even-out-the-bass-with-several-subs).
- **The model has ideal filters and a rectangular room.** Your sub adds phase of its own, so confirm the delay with a quiet
  measurement. This recipe has been tested with synthetic data only.

More: [imaging advisor](../imaging-advisor.md), [phase advisor](../phase-advisor.md), [crossover advisor](../crossover-advisor.md).

## 15. Winter Garage Checkup — Hardware BOM Safety, Frost-Point Condensation Guard & Acoustic Drift Check

**Goal:** buy no bi-amp kit without tweeter protection, leave frosted equipment off, and find out what the winter did to the sound.

**Situation:** an unheated garage. You plan a bi-amp system for spring, and the parts list has "end caps" for the cable raceway but
maybe no capacitors for the tweeters. The present system stands in freezing fog. A checkup from autumn is the baseline.

The [maintenance advisor](../maintenance-advisor.md) is available from Python only, and the [BOM advisor](../bom-advisor.md) from Python,
from the command `garage-audio bom`, as a read-only
[dashboard panel](../dashboard.md#hardware-bom-budget--signal-chain-compatibility), and through the ops MCP tools `bom_budget_plan`
and `bom_audit`. The [environment
advisor](../environment-advisor.md) also has ops MCP tools.

### Are the tweeters protected?

The same list three times: with end caps only, with capacitors that you state are not there, and with capacitors:

```sh
python3 -B - <<'EOF'
from garage_audio.bom_advisor import audit_bom_plan, evaluate_bom_budget

parts = [
    {'category': 'host_dac', 'name': 'Small computer and four-channel DAC', 'qty': 1, 'unit_price_usd': 280},
    {'category': 'amplification', 'name': 'Four-channel amplifier', 'qty': 1, 'unit_price_usd': 380},
    {'category': 'speakers', 'name': 'Two-way cabinet', 'qty': 2, 'unit_price_usd': 240},
    {'category': 'cables_wiring', 'name': 'Speaker cable and interconnects', 'qty': 1, 'unit_price_usd': 90},
    {'category': 'cables_wiring', 'name': 'Cable raceway with end caps', 'qty': 4, 'unit_price_usd': 6},
    {'category': 'measurement_calibration', 'name': 'Measurement microphone', 'qty': 1, 'unit_price_usd': 75},
]
capacitors = {'category': 'cables_wiring', 'name': 'Tweeter capacitor 33 uF', 'qty': 2, 'unit_price_usd': 8}
plans = {
    'end caps only': {'items': parts},
    'capacitors listed, but stated as absent': {'items': parts + [capacitors], 'tweeter_protection_cap': False},
    'capacitors listed': {'items': parts + [capacitors]},
}
for name, plan in plans.items():
    inputs = {'topology': 'biamp', 'budget_usd': 1500, **plan}
    report = evaluate_bom_budget(inputs)
    audit = audit_bom_plan({'kind': 'bom_budget', 'inputs': inputs, 'result': report})
    print(f"{name}: {report['status']}, {report['verdict']}, {report['total_cost_usd']:g} USD, "
          f"tweeters protected: {report['tweeter_protection_planned']}, genuine: {audit['ok']}")
    for message in report['violations'] + report['warnings']:
        print('  ', message)
EOF
```

```text
end caps only: warn, within_budget, 1329 USD, tweeters protected: False, genuine: True
   No tweeter protection capacitors are planned; biamp needs them before the first power-up.
capacitors listed, but stated as absent: warn, within_budget, 1345 USD, tweeters protected: False, genuine: True
   tweeter_protection_cap is false, so Tweeter capacitor 33 uF in the list does not count; biamp needs tweeter protection capacitors before the first power-up.
capacitors listed: pass, within_budget, 1345 USD, tweeters protected: True, genuine: True
```

**End caps are not capacitors**, and an explicit `tweeter_protection_cap: false` wins over every name in the list. Before the safety
review of PR #128, a name such as "end caps" could count as protection. `within_budget` is only about the money: do not switch on a
bi-amp system before the warning is gone and a capacitor is in series with every tweeter. **Only the name is looked at**, so check the
parts themselves.

### May the equipment be switched on?

A day with freezing fog, and a mild one. No surface temperature is given, so the equipment counts as warm as the air:

```sh
python3 -B - <<'EOF'
from garage_audio.environment_advisor import audit_environment_plan, evaluate_environment

days = {
    'freezing fog': {'ambient_temp_c': -8, 'relative_humidity_pct': 94},
    'mild day': {'ambient_temp_c': 6, 'relative_humidity_pct': 55},
}
for name, climate in days.items():
    report = evaluate_environment({**climate, 'surround_material': 'rubber'})
    frost = report['frost_point_c']
    print(f"{name}: {report['status']}, switch on: {report['power_on_allowed']}, dew point {report['dew_point_c']:.2f}, "
          f"frost point {frost:.2f}, margin {report['dew_point_margin_c']:.2f} degrees C, "
          f"trim {report['recommended_trim_db']} dB, warm-up {report['warm_up_minutes']:g} min, "
          f"genuine: {audit_environment_plan(report)['ok']}")
    for message in report['violations'] + report['warnings']:
        print('  ', message)
EOF
```

```text
freezing fog: fail, switch on: False, dew point -8.80, frost point -7.80, margin -0.20 degrees C, trim -9.0 dB, warm-up 46 min, genuine: True
   Condensation: the coldest surface, at -8.0 degrees C, is not above the frost point of -7.8 degrees C. Do not switch the equipment on.
   At -8 degrees C the surrounds are stiff.
   A relative humidity of 94 % corrodes contacts and circuit boards.
mild day: warn, switch on: True, dew point -2.37, frost point -2.09, margin 8.09 degrees C, trim -2.0 dB, warm-up 18 min, genuine: True
   At 6 degrees C the surrounds are stiff.
```

In the fog the air is 0.8 degrees C above the dew point, but below the frost point: frost forms on the equipment. **That is a lockout.**
Leave everything off and unplugged until it is at least 3 degrees C above the frost point and dry, inside and outside. The trim does not
make it safe; it is for later. On the mild day, hold the level 2 dB back until the surrounds are warm.

### What is due?

Nobody wrote down when the amplifier was last cleaned:

```sh
python3 -B - <<'EOF'
from garage_audio.maintenance_advisor import plan_maintenance_schedule

report = plan_maintenance_schedule({
    'days_since_gfci_test': 33, 'days_since_config_backup': 75, 'days_since_terminal_check': 140,
    'days_since_baseline_sweep': 90, 'environment_class': 'unconditioned_mild',
})
print(report['verdict'], report['severity'], 'no record:', report['not_recorded'])
for state in ('due_now', 'due_soon', 'up_to_date'):
    for row in report[state]:
        print(row['priority'], row['task'], row['status'], row['reason'], row['days_since'], 'of', row['interval_days'])
EOF
```

```text
safety_task_due action_required no record: ['amp_dust_clean']
1 gfci_test due_now interval_reached 33.0 of 30.0
2 terminal_check due_now interval_reached 140.0 of 135.0
3 amp_dust_clean due_now not_recorded None of 135.0
4 config_backup due_soon interval_almost_reached 75.0 of 90.0
5 baseline_sweep up_to_date within_interval 90.0 of 273.75
```

The GFCI test comes first because it is a safety task. **A task without a record is due now**, and its `days_since` is `None`. The
unheated garage shortens the interval of the terminal check from 180 to 135 days. Shut the system down before the GFCI test, because the
test cuts the power.

### Did the sound drift over the winter?

Repeat the checkup on a mild, dry day, with the microphone position, level and profile of the baseline. The end of the block audits the
result, and then an edited copy that hides the drift:

```sh
python3 -B - <<'EOF'
from garage_audio.maintenance_advisor import assess_acoustic_drift, audit_maintenance_plan

inputs = {
    'baseline': {'spl_db': 85, 'thd_pct': 0.4, 'noise_floor_dbfs': -78, 'channel_balance_db': 0.2,
                 'crossover_phase_shift_deg': 5, 'usb_xruns_per_hour': 0},
    'current': {'spl_db': 84.2, 'thd_pct': 0.5, 'noise_floor_dbfs': -77, 'channel_balance_db': -1.3,
                'crossover_phase_shift_deg': 17, 'usb_xruns_per_hour': 0},
}
report = assess_acoustic_drift(inputs)
print(report['verdict'], report['severity'])
for name, row in report['metrics'].items():
    print(' ', name, row['delta'], row['severity'])
for cause in report['likely_causes']:
    print('*', cause)
for step in report['inspection_checklist'][:3]:
    print(step['priority'], 'power off:', step['power_off'], '-', step['action'])

audit = audit_maintenance_plan({'inputs': inputs, 'result': report})
print('as calculated:', audit['ok'], audit['status'], audit['recomputed_verdict'])
report['metrics']['channel_balance_db']['delta'] = -0.5
audit = audit_maintenance_plan({'inputs': inputs, 'result': report})
print('edited:', audit['ok'], audit['status'], audit['violations'])
EOF
```

```text
monitor warn
  spl_db -0.8 ok
  thd_pct 0.1 ok
  noise_floor_dbfs 1.0 ok
  channel_balance_db -1.5 warn
  crossover_phase_shift_deg 12.0 warn
  usb_xruns_per_hour 0.0 ok
* Oxidized binding posts or corroded connectors, a loose speaker cable or a failed driver on one side: the left channel lost level against the other one.
* A replaced driver or a swapped polarity, changed crossover settings or another DSP profile, or a loose tweeter connection: the phase at the crossover moved.
1 power off: True - Turn the whole system off, unplug it from the outlet and wait a few minutes before any wiring is touched.
2 power off: True - Check every speaker cable and binding post for looseness, corrosion and stray strands, at the amplifier and at the speaker.
3 power off: True - Check the polarity of every driver, red to red and black to black, and the connection of the tweeter.
as calculated: True warn monitor
edited: False fail ['metrics.channel_balance_db.delta: does not match the recomputed -1.5.']
```

The left channel is 1.5 dB weaker against the right one than in autumn, and the phase at the crossover moved by 12 degrees. The causes are
hints, not a diagnosis. **Look for the loose connection; do not make up for it with EQ or gain**, and do not take the new values as the
baseline. `True` in the audit only means that the result is genuine. Its `warn` and `monitor` still say that something drifted.

### The same with an agent

On the ops MCP server, `environment_endurance_assess` takes the climate:

```json
{"name": "environment_endurance_assess", "arguments": {"ambient_temp_c": -8, "relative_humidity_pct": 94, "surround_material": "rubber"}}
```

The parts list and the maintenance have no tool and no command. An agent with a shell can run the Python functions.

### Who does what

| | |
|---|---|
| **The agent** | Ops MCP: `environment_endurance_assess` and `environment_plan_audit`, both read-only. With a shell, also the Python functions of all three advisors. It should ask whether the capacitors are really there, treat `power_on_allowed: false` as final, and never invent a date for a task |
| **You** | Check the parts, measure temperature and humidity, test the GFCI outlet, tighten terminals with the plug pulled, measure the checkup, and write down the baseline and the date of each task |
| **Safety** | No tweeter without its capacitor, no power at or below the dew point or frost point, and no wiring work before the system is off, unplugged and has stood for a few minutes |

- **If the GFCI outlet does not trip in its test, stop using it** and call an electrician. Never lift a safety ground.
- **The capacitor does not replace the high-pass in the DSP.** A bi-amped tweeter needs both.
- **`healthy`, `up_to_date` and `within_budget` do not mean safe.** Stop at any scraping, burnt smell or heat.
- **All three advisors calculate from the values you enter** and have been tested with synthetic data only. They play, measure and
  apply nothing, and nothing reminds you of a date.

More: [BOM advisor](../bom-advisor.md), [environment advisor](../environment-advisor.md),
[maintenance advisor](../maintenance-advisor.md), [hardware wiring and safety](hardware-wiring-and-safety.md),
[recipe 12](#12-garage-climate-endurance--off-axis-workbench-coverage) for summer heat and dust.

## 16. Stereo Imaging, Power Circuit & Subwoofer Enclosure Pre-Flight Check

**Goal:** before you hang a panel, plug in an amplifier or cut plywood, know that the seat is centred, the circuit holds and the new
subwoofer does not destroy itself.

**Situation:** the garage of [recipe 14](#14-stereo-imaging--submain-phase-alignment-check), 6 × 5 × 2.6 m. The speakers now stand
1.2 m from their side walls, but a workbench pushed the seat 20 cm to the right. You want to add a passive subwoofer with a second
amplifier. Everything hangs on one 15 A circuit at 120 V, and in winter so does a space heater.

All three advisors read JSON and only calculate. The presets are typical values: **use your nameplates and data sheets.**

### Is the seat in the middle?

```sh
cat > seat.json <<'EOF'
{"room": {"length_m": 6, "width_m": 5, "height_m": 2.6},
 "speakers": {"left": {"x_m": 1.2, "y_m": 1, "z_m": 1.2}, "right": {"x_m": 3.8, "y_m": 1, "z_m": 1.2}},
 "listener": {"x_m": 2.7, "y_m": 3.2, "z_m": 1.2}}
EOF
garage-audio imaging symmetry seat.json
echo "exit $?"
garage-audio imaging reflections seat.json | grep -E 'severe|Verdict'
```

```text
Direct paths: left 2.66 m, right 2.46 m; stereo angle 61 degrees
Left minus right: arrival +0.59 ms, level -0.7 dB
Side wall reflections: +0.41 ms apart
Phantom centre: right, shift moderate
Warning: The right speaker is nearer: it arrives 0.59 ms earlier and is 0.7 dB louder, which pulls the phantom centre to the right
Recommended:
  - Best: move the seat 20 cm to the left, to 2.50 m from the left wall, where both speakers are equally far
  - If nothing can be moved: delay the right speaker by 0.59 ms and turn it down by 0.7 dB. Leave the other speaker as it is
  - Do not combine the two: after moving something, evaluate again before using a delay or trim
Verdict: asymmetric
Advice only: nothing was applied, played or recorded. Never boost a null: move the speaker or the seat, or treat the surface.
exit 0
* left speaker, floor: 2.69 ms, -2.7 dB, first null 186 Hz, severe_comb_filtering
* left speaker, ceiling: 3.50 ms, -3.5 dB, first null 143 Hz, severe_comb_filtering
* right speaker, right wall: 4.88 ms, -4.7 dB, first null 102 Hz, severe_comb_filtering
* right speaker, floor: 2.85 ms, -3.0 dB, first null 176 Hz, severe_comb_filtering
* right speaker, ceiling: 3.69 ms, -3.8 dB, first null 135 Hz, severe_comb_filtering
Verdict: comb_filtering_risk
```

20 cm are enough to pull the voice to the right. **Move the seat back** to 2.50 m; the delay and the trim are only for a seat that
cannot move. The floor and the ceiling are the strongest reflections on both sides, so start with a rug and a ceiling panel.

`imaging symmetry` exits with 0 although the verdict is `asymmetric`: the report was calculated. A script has to read the verdict. The
commands below are different: they exit with 1 if the result is unsafe.

### Does the audio gear fit on the circuit?

The streamer, the DAC, two amplifiers and the lights, 12 m from the panel:

```sh
cat > audio.json <<'EOF'
{"circuit": "us_15a_120v", "length_m": 12,
 "loads": [{"preset": "mini_pc_streamer"}, {"preset": "usb_dac_interface"},
           {"preset": "class_d_stereo_amp", "quantity": 2}, {"preset": "led_shop_lights"}]}
EOF
garage-audio power budget audio.json
echo "exit $?"
```

```text
Circuit: 15 A at 120 V
Running load: 225 W, 2.6 A, 18 % of the breaker; +9.4 A to the 80 % limit
Worst start: led_shop_lights, 9.3 A, 0.6 times the breaker rating
Voltage drop: 0.4 % running, 1.5 % at the worst start (12 m of AWG 14)
Switch on in this order, and off in the reverse order:
  1. led_shop_lights
  2. mini_pc_streamer
  3. usb_dac_interface
  4. class_d_stereo_amp x 2
Recommended:
  - Switch on and off in the order of the sequences, with the volume turned down.
Verdict: PASS
Read-only: nothing was switched or applied. These are planning figures, not an inspection. Keep the safety earth of every device connected and ground-fault protection in service. Let a licensed electrician do all work on fixed wiring, and stop using anything that shocks, smells or gets hot.
exit 0
```

The amplifiers come on last and go off first, so the other devices send no thump into them.

### And with the space heater?

```sh
cat > heater.json <<'EOF'
{"circuit": "us_15a_120v", "length_m": 12,
 "loads": [{"preset": "mini_pc_streamer"}, {"preset": "usb_dac_interface"},
           {"preset": "class_d_stereo_amp", "quantity": 2}, {"preset": "led_shop_lights"},
           {"preset": "space_heater_1500w"}]}
EOF
garage-audio power budget heater.json > heater.txt
echo "exit $?"
grep -E 'Running|Violation|Warning|larger|Verdict' heater.txt
```

```text
exit 1
Running load: 1725 W, 15.1 A, 101 % of the breaker; -3.1 A to the 80 % limit
Violation: Everything together draws 15.1 A, more than the 15 A of the breaker.
Violation: Loads that run for hours draw 15.1 A, above the 12 A (80 % of the breaker, NEC) for continuous loads.
Warning: Peaks of all loads at once reach 27.2 A, above the 15 A of the breaker.
Warning: Nuisance trips are likely: space_heater_1500w shares a GFCI with other loads, and one trip switches everything off.
Warning: The audio gear shares the circuit with space_heater_1500w: clicks, dips and hum are likely.
  - Do not fit a larger breaker or fuse: it protects the wire in the wall.
Verdict: FAIL
```

**The heater needs another circuit, not a larger breaker.** If there is no other circuit, an electrician has to add one. Until then,
the heater and the audio system do not run together.

### Which cabinet?

A sealed 12-inch and a ported 15-inch subwoofer at 150 W, and the ported one again with the 75 mm tube that is still on the shelf:

```sh
garage-audio enclosure compare - <<'EOF'
{"goal": "deepest_bass", "candidates": [
  {"name": "sealed 12", "preset": "sealed_sub_12in", "alignment": "sealed", "input_power_watts": 150},
  {"name": "ported 15", "preset": "ported_sub_15in", "alignment": "ported", "input_power_watts": 150},
  {"name": "ported 15, small tube", "preset": "ported_sub_15in", "alignment": "ported", "input_power_watts": 150,
   "port": {"port_diameter_mm": 75}}]}
EOF
echo "exit $?"
```

```text
Ranking for deepest_bass:
  1. ported 15: PASS, ported, 147.4 liters, f3 24.8 Hz, 115.0 dB at 400 W
  2. sealed 12: PASS, sealed, 40.9 liters, f3 44.0 Hz, 110.5 dB at 278.73 W
  3. ported 15, small tube: FAIL, ported, 147.4 liters, f3 24.8 Hz, 104.7 dB at 37.13 W
     Violation: At 150 W the air in the port reaches 50.2 m/s, above 25 m/s: it chuffs loudly and compresses the bass.
Recommended:
  - ported 15 is the best safe candidate for deepest_bass.
  - Do not build as proposed: ported 15, small tube.
Best safe candidate: ported 15
Read-only: nothing was played or applied. The figures come from a small-signal model of the data sheet values. Set the subsonic high-pass filter before a ported cabinet gets any power, start quietly, and measure the impedance to confirm the tuning.
exit 0
```

The status is 0 because at least one candidate is safe. **It does not mean that all of them are:** the small tube fails.

### Work out the cabinet and audit it

Save the design of the winner, look at it, and check the saved file:

```sh
echo '{"preset": "ported_sub_15in", "alignment": "ported", "input_power_watts": 150}' > sub.json
garage-audio enclosure design sub.json
garage-audio enclosure design sub.json --json > cabinet.json
garage-audio enclosure audit cabinet.json > audit.txt
echo "exit $?"
grep Verdict audit.txt
```

```text
Driver: ported_sub_15in
Cabinet: ported, 147.4 liters, tuned to 23.8 Hz, f3 24.8 Hz
Air in the port: 14.1 m/s
Subsonic high-pass filter: 19 Hz
Highest safe power: 400 W, for 115.0 dB at 1 m
Port: 2 x circular, 100 mm wide, 487 mm long
Inside: 434 x 542 x 694 mm (width x height x depth)
Cone excursion: 6.8 of 14 mm at 150 W
Verdict: PASS
Read-only: nothing was played or applied. The figures come from a small-signal model of the data sheet values. Set the subsonic high-pass filter before a ported cabinet gets any power, start quietly, and measure the impedance to confirm the tuning.
exit 0
Verdict: PASS
```

Two tubes of 100 mm keep the air at 14.1 m/s. **The 19 Hz filter is part of the cabinet**: set it before the subwoofer gets any power.

### See an edited and an unsafe plan fail

First somebody changes the verdict in a saved budget with the heater from `fail` to `pass`. Then somebody copies the cabinet, but
leaves out the filter:

```sh
cat > loads.json <<'EOF'
{"circuit": "us_15a_120v", "loads": [{"preset": "class_d_stereo_amp", "quantity": 2}, {"preset": "space_heater_1500w"}]}
EOF
garage-audio power budget loads.json --json > budget.json
sed 's/"verdict": "fail"/"verdict": "pass"/' budget.json > edited.json
garage-audio power audit edited.json > audit.txt
echo "exit $?"
grep -E 'Violation|Verdict' audit.txt
garage-audio enclosure audit - > audit.txt <<'EOF'
{"preset": "ported_sub_15in", "alignment": "ported", "vb_liters": 147.4, "fb_hz": 23.8,
 "port": {"port_diameter_mm": 100, "port_count": 2}, "input_power_watts": 150}
EOF
echo "exit $?"
grep -E 'Violation|Highest|Verdict' audit.txt
```

```text
exit 1
Verdict from the inputs: FAIL
Violation: The plan claims a different status than its own inputs give, which is fail.
Violation: Loads that run for hours draw 14.0 A, above the 12 A (80 % of the breaker, NEC) for continuous loads.
Verdict: FAIL
exit 1
Highest safe power: 37.52 W, for 104.7 dB at 1 m
Violation: At 150 W the cone moves 28.0 mm at 7 Hz, below its tuning, above the 14 mm of xmax.
Violation: The ported cabinet has no subsonic high-pass filter, and below the tuning nothing holds the cone.
Verdict: FAIL
```

The audits work everything out again, so an edited verdict does not help. Without the filter the same cabinet takes only a fraction of
the power, because nothing holds the cone below the tuning. An unedited budget with the heater fails its audit too: a `pass` here
means genuine and not unsafe.

### The same with an agent

On the Garage Audio MCP server, `garage_operation` takes the same fields as arguments:

```json
{
  "operation": "power.circuit_budget",
  "args": {
    "circuit": "us_15a_120v",
    "length_m": 12,
    "loads": [{"preset": "class_d_stereo_amp", "quantity": 2}, {"preset": "space_heater_1500w"}]
  }
}
```

In its result, **`safe` is the answer**; `ok` only says that the calculation worked. To look at the room and the cabinet yourself,
open the dashboard at `#imaging` and `#enclosure` ([dashboard](../dashboard.md#stereo-imaging-early-reflections--comb-filtering)).

### Who does what

| | |
|---|---|
| **The agent** | Garage Audio MCP: the operations `imaging.stereo_symmetry`, `imaging.early_reflections`, `power.circuit_budget`, `enclosure.compare`, `enclosure.design`, and `imaging.audit_plan`, `power.audit_plan` and `enclosure.audit_plan`. Ops MCP: `imaging_comb_filter`, `imaging_mirror_points`, `power_circuit_budget`, `enclosure_compare`, `enclosure_design` and the audits. All are read-only. It should ask for nameplates and data sheets, and stop at a `fail` |
| **You** | Measure the room, read the nameplates, find out what else hangs on the circuit, move the seat, build the cabinet, set the filter and the limiter, and measure the impedance |
| **Safety** | Nothing here switches, plays or applies anything. No larger breaker, no lifted safety earth, no bypassed GFCI, and no ported cabinet without its subsonic filter |

- **Leave fixed wiring to a licensed electrician.** A `pass` is a planning figure, not an inspection.
- **Switch everything off and unplug it before you connect the subwoofer**, and start quietly.
- **The highest safe power is a limit, not a target.** Set the limiter for the driver with the
  [limiter advisor](../limiter-advisor.md) and check the amplifier with [amplifier matching](../amp-matching.md).
- **Never boost a null or the bass below the tuning.** Move the seat or treat the surface instead.
- **All three advisors calculate from the values you enter** and have been tested with synthetic data only.

More: [imaging advisor](../imaging-advisor.md), [power and grounding advisor](../power-grounding-advisor.md),
[enclosure advisor](../enclosure-advisor.md), [recipe 9](#9-design-a-ported-garage-subwoofer-before-cutting-plywood) for the cabinet
and [recipe 11](#11-shop-ac-power-circuit-budget-ground-loop-triage--niosh-hearing-safety) for hum and noise.

## 17. Long Garage Speaker Wire & Interconnect Run Check

**Goal:** before you pull a cable over the garage ceiling, know that it is thick enough, that its jacket may run there, and that the
signal cable will not pick up the compressor.

**Situation:** the amplifier stands at the front of the garage, and a second pair of speakers goes to the back, 60 ft of cable away.
The speakers are rated at 8 ohm and fall to 6 ohm. On the shelf lies a cheap roll of 16 AWG CCA, which is copper-clad aluminum. The
DAC is 40 ft of cable from the amplifier, and the shortest way for the RCA cable is along the 240 V circuit of the compressor.

The [cabling advisor](../cabling-advisor.md) is available from Python only. It calculates from the values you type in: **take them from
the print on the cable and the data sheets**, and measure along the path of the cable, one way.

### Which speaker wire for the overhead run?

The roll from the shelf against three cables with a CL2 jacket:

```sh
python3 -B - <<'EOF'
from garage_audio.cabling_advisor import evaluate_speaker_run

run = {'length_ft': 60, 'nominal_impedance_ohm': 8, 'min_impedance_ohm': 6, 'continuous_power_w': 100,
       'routing': 'overhead_garage'}
cables = {
    '16 AWG CCA, unrated': {'awg': 16, 'conductor': 'cca', 'jacket_rating': 'none'},
    '16 AWG copper, CL2': {'awg': 16, 'conductor': 'copper', 'jacket_rating': 'cl2'},
    '12 AWG CCA, CL2': {'awg': 12, 'conductor': 'cca', 'jacket_rating': 'cl2'},
    '12 AWG copper, CL2': {'awg': 12, 'conductor': 'copper', 'jacket_rating': 'cl2'},
}
for name, cable in cables.items():
    report = evaluate_speaker_run({**run, **cable})
    print(f"{name}: {report['verdict']}, {report['round_trip_resistance_ohm']:.3f} ohm, "
          f"loss {report['loss_db_min']:.2f} dB, damping factor {report['damping_factor_speaker']:.1f}, "
          f"{report['cable_loss_w']:.1f} W lost")
    print('  ', report['flags'])
print(f"Thinnest copper within the limits: {report['recommended_copper_awg']} AWG")
EOF
```

```text
16 AWG CCA, unrated: do_not_use_as_is, 0.761 ohm, loss 1.04 dB, damping factor 10.0, 8.7 W lost
   ['cca_conductor', 'undersized_gauge', 'excessive_loss', 'unrated_concealed_cable']
16 AWG copper, CL2: improve, 0.482 ohm, loss 0.67 dB, damping factor 15.3, 5.7 W lost
   ['undersized_gauge']
12 AWG CCA, CL2: improve, 0.301 ohm, loss 0.43 dB, damping factor 23.5, 3.6 W lost
   ['cca_conductor', 'undersized_gauge']
12 AWG copper, CL2: suitable, 0.191 ohm, loss 0.27 dB, damping factor 34.7, 2.3 W lost
   []
Thinnest copper within the limits: 13 AWG
```

**Only the 12 AWG copper suits the run.** The CCA from the shelf loses more than 1 dB at 6 ohm, and its jacket has no rating for a
concealed run. Copper of the same gauge is better, but still too thin. 12 AWG CCA has 5.02 % of the 6 ohm as resistance, just over the
limit of 5 %: it behaves like copper that is about 2 AWG thinner. Shops rarely stock 13 AWG, so take the next thicker one, 12 AWG.

The jacket counts on its own. An unrated cable that is thick enough gets `improve`, and `ok` stays `true`. **Do not close a ceiling over
it all the same.**

### Will the signal cable hum?

The RCA cable along the compressor circuit, a balanced XLR line on the same path, and the XLR line on another path without AC wiring
alongside:

```sh
python3 -B - <<'EOF'
from garage_audio.cabling_advisor import evaluate_interconnect_run

cable = {'length_ft': 40, 'source_impedance_ohm': 600, 'load_impedance_ohm': 10000, 'capacitance_pf_per_m': 150}
runs = {
    'RCA along the 240 V circuit': ('unbalanced_rca', 'near_240v_compressor_or_welder'),
    'XLR along the 240 V circuit': ('balanced_xlr', 'near_240v_compressor_or_welder'),
    'XLR on another path': ('balanced_xlr', 'none'),
}
for name, (topology, exposure) in runs.items():
    report = evaluate_interconnect_run({**cable, 'topology': topology, 'parallel_ac_exposure': exposure})
    print(f"{name}: {report['verdict']}, hum risk {report['hum_risk']}, "
          f"{report['attenuation_20khz_db']:.2f} dB lost at 20 kHz")
    for text in report['recommendations']:
        print('  *', text)
EOF
```

```text
RCA along the 240 V circuit: do_not_use_as_is, hum risk high, 0.07 dB lost at 20 kHz
  * Convert the run to a balanced line, with a balanced driver or a DI box at the source.
  * If it has to stay unbalanced, put a line-level isolation transformer in it against ground loops, and never lift a safety ground.
  * Keep the signal cable at least 30 cm (1 ft) away from AC wiring, ballasts and motors, and never in one conduit with AC.
  * Where the signal cable has to cross AC wiring, cross it at 90 degrees.
XLR along the 240 V circuit: improve, hum risk moderate, 0.07 dB lost at 20 kHz
  * Keep the signal cable at least 30 cm (1 ft) away from AC wiring, ballasts and motors, and never in one conduit with AC.
  * Where the signal cable has to cross AC wiring, cross it at 90 degrees.
XLR on another path: suitable, hum risk low, 0.07 dB lost at 20 kHz
  * The cable suits the run. Keep it away from AC wiring if that is ever changed.
```

The treble is no problem in any of them: 0.07 dB. The hum is. **A balanced line helps, but the distance from the 240 V circuit is needed
too**: on the same path the XLR line still has a moderate risk. The line is balanced only if both devices are. An XLR adapter on the
RCA output of the DAC changes nothing; that needs a balanced output, a balanced driver or a DI box.

The hum risk is a rule of thumb, not a measured level, and it does not find a ground loop.

### Can a saved result be trusted?

A result may come from a file, a forum or an agent. The audit works it out again from its inputs. Here it sees the CCA run as it was
calculated, with a verdict that somebody changed, with a claim that it was applied, and cut off in the middle:

```sh
python3 -B - <<'EOF'
import json
from garage_audio.cabling_advisor import audit_cabling_plan, evaluate_speaker_run

inputs = {'awg': 16, 'conductor': 'cca', 'length_ft': 60, 'nominal_impedance_ohm': 8, 'min_impedance_ohm': 6,
          'routing': 'overhead_garage'}
result = evaluate_speaker_run(inputs)
copies = {
    'as calculated': result,
    'verdict edited': {**result, 'verdict': 'suitable'},
    'claims to be applied': {**result, 'applied': True},
    'cut off': json.dumps(result)[:200],
}
for name, copy in copies.items():
    audit = audit_cabling_plan({'inputs': inputs, 'result': copy})
    print(f"{name}: ok {audit['ok']}, {audit['status']}, the run itself: {audit['recomputed_verdict']}")
    for message in audit['violations']:
        print('  ', message)
    skipped = [check['name'] for check in audit['checks'] if check['status'] == 'skipped']
    if skipped:
        print('   skipped:', skipped)
EOF
```

```text
as calculated: ok True, warn, the run itself: do_not_use_as_is
verdict edited: ok False, fail, the run itself: do_not_use_as_is
   verdict: does not match what the inputs give.
claims to be applied: ok False, fail, the run itself: do_not_use_as_is
   payload.result.applied: must be false; this advisor never changes anything.
cut off: ok False, fail, the run itself: None
   the result: must be an object from one of the functions of this module
   skipped: ['read_only', 'figures', 'verdict']
```

**`ok True` means that the result is genuine, not that the cable is good.** The first copy is honest about a bad run, so read
`recomputed_verdict` as well. The audit never raises: what it cannot read fails, and a `skipped` check did not pass.

### The same with an agent

The cabling advisor has no command, no MCP tool, no agent operation and no dashboard panel. An agent that is connected only through MCP
cannot run it. An agent with a shell in the checkout can run the Python blocks above with your values.

### Who does what

| | |
|---|---|
| **The agent** | With a shell only: the three Python functions, all read-only. It should ask for the gauge, the conductor, the jacket rating, the path and the AC wiring alongside, and not guess them. It should stop at `do_not_use_as_is`, and at an unrated cable in a concealed run |
| **You** | Measure the path, read the print on the jacket, look up the lowest impedance and the capacitance, choose a path away from AC wiring, and pull and connect the cable |
| **Safety** | Nothing here plays, measures or applies anything. No unrated cable in a wall or ceiling, no lifted safety ground, and no wiring work while the system has power |

- **Turn the system off, unplug it and wait a few minutes before you touch any wiring.** A short circuit at a binding post can destroy an
  amplifier.
- **Use CL2 or CL3 rated cable for every concealed run**, and never lamp cord or zip cord. That is the usual rule in the US; your local
  code prevails.
- **Never lift a safety ground to cure hum**, not even for a test. Use a balanced line or a line-level isolation transformer.
- **Leave mains wiring to an electrician**, and never run speaker or signal cable in one conduit or box with it.
- **`suitable` does not mean safe.** The advisor judges only the values you enter, and has been tested with synthetic data only. Cheap
  cable is often thinner than printed, or CCA without saying so.

More: [cabling advisor](../cabling-advisor.md), [amplifier matching](../amp-matching.md) for the load and the power,
[hardware wiring and safety](hardware-wiring-and-safety.md), and
[recipe 11](#11-shop-ac-power-circuit-budget-ground-loop-triage--niosh-hearing-safety) for hum that is already there.

## 18. Hardware BOM, Signal-Chain Compatibility & Budget Pre-Purchase Check

**Goal:** before you order anything, know that the parts fit together, that the tweeters get their capacitors, and what you can leave
out if the list costs too much.

**Situation:** you plan a 2.1 bi-amp system for the garage: two two-way speakers with an amplifier channel for every driver, and a
passive 4 ohm subwoofer. That is `biamp_sub`, with five channels. The crossover to the tweeters will be at 2400 Hz. The rack stands 6 m
of cable from the DAC and from the speakers. You want to spend 2050 USD.

**The Docker stack does not support bi-amp together with a subwoofer**: a layout has [at most four outputs](../recipes/README.md#not-supported).
The advisor can plan it all the same, for a CamillaDSP that you configure yourself. There the limits are yours to keep.

The [BOM advisor](../bom-advisor.md) is available from Python, from `garage-audio bom` and the ops MCP tools, and as a read-only
[dashboard panel](../dashboard.md#hardware-bom-budget--signal-chain-compatibility) (`#bom`) with the same rules. It looks up no prices
and no data sheets: **the numbers below are made up, so replace them with those of your own parts.**

### Do the parts fit together?

The same system four times: without a stated capacitor, with a suitable one, with RCA cables, and with a sub amplifier that needs 8 ohm
or more:

```sh
python3 -B - <<'EOF'
from garage_audio.bom_advisor import validate_signal_chain

plan = {
    'topology': 'biamp_sub',
    'dac': {'channels': 8, 'output_type': 'balanced', 'max_output_vrms': 4.0, 'sample_rate_hz': 48000},
    'amps': [
        {'name': 'Four-channel amplifier', 'channels': 4, 'rated_watts_8ohm': 100, 'rated_watts_4ohm': 160,
         'min_load_ohm': 4, 'input_sensitivity_vrms': 1.4, 'input_type': 'balanced'},
        {'name': 'Sub amplifier', 'channels': 1, 'rated_watts_8ohm': 200, 'rated_watts_4ohm': 350,
         'min_load_ohm': 4, 'input_sensitivity_vrms': 1.4, 'input_type': 'balanced'},
    ],
    'speakers': [
        {'name': 'Woofer left', 'role': 'woofer', 'nominal_ohm': 8, 'rms_watts': 120, 'sensitivity_db_1w1m': 88},
        {'name': 'Woofer right', 'role': 'woofer', 'nominal_ohm': 8, 'rms_watts': 120, 'sensitivity_db_1w1m': 88},
        {'name': 'Tweeter left', 'role': 'tweeter', 'nominal_ohm': 8, 'rms_watts': 60, 'sensitivity_db_1w1m': 92},
        {'name': 'Tweeter right', 'role': 'tweeter', 'nominal_ohm': 8, 'rms_watts': 60, 'sensitivity_db_1w1m': 92},
        {'name': 'Subwoofer', 'role': 'sub', 'nominal_ohm': 4, 'rms_watts': 300, 'sensitivity_db_1w1m': 90},
    ],
    'cables': {'interconnect_length_m': 6, 'speaker_run_m': 6, 'speaker_awg': 14},
    'f_protect_hz': 600,
}
stated = {'measurement_mic': True, 'gfci_circuit': True}
fitted = {**stated, 'tweeter_protection_cap_uf': 33}
main_amplifier, sub_amplifier = plan['amps']
variants = {
    'no capacitor stated': {'bringup_accessories': stated},
    '33 uF for each tweeter': {'bringup_accessories': fitted},
    '33 uF, but RCA cables': {
        'bringup_accessories': fitted, 'cables': {**plan['cables'], 'interconnect_type': 'unbalanced'}},
    '33 uF, but a sub amplifier for 8 ohm or more': {
        'bringup_accessories': fitted, 'amps': [main_amplifier, {**sub_amplifier, 'min_load_ohm': 8}]},
}
for name, change in variants.items():
    report = validate_signal_chain({**plan, **change})
    protection = report['tweeter_protection']
    tweeter = protection['tweeters'][0]
    print(f"{name}: {report['status']}, compatible: {report['compatible']}")
    print(f"   capacitor: {tweeter['recommended_cap_uf']:.2f} uF recommended, installed {protection['installed_cap_uf']}, "
          f"suitable: {tweeter['installed_ok']}")
    for message in report['violations'] + report['warnings']:
        print('  *', message)
EOF
```

```text
no capacitor stated: warn, compatible: True
   capacitor: 33.16 uF recommended, installed None, suitable: None
  * A series tweeter protection capacitor must be installed before the first power-up; none is stated.
33 uF for each tweeter: pass, compatible: True
   capacitor: 33.16 uF recommended, installed 33.0, suitable: True
33 uF, but RCA cables: warn, compatible: True
   capacitor: 33.16 uF recommended, installed 33.0, suitable: True
  * 6 m of unbalanced interconnect pick up interference from tools and motors in a garage.
33 uF, but a sub amplifier for 8 ohm or more: fail, compatible: False
   capacitor: 33.16 uF recommended, installed 33.0, suitable: True
  * Subwoofer: 4 ohm is below the minimum load of 8 ohm of Sub amplifier.
```

**`compatible: True` does not mean safe to switch on.** The first plan is compatible and could still destroy both tweeters: a missing
capacitor is a warning, not a failure. `suitable: None` means that there was nothing to check. The 33 uF capacitor suits because
`f_protect_hz` is 600 Hz, [two octaves below the crossover](hardware-wiring-and-safety.md#size-the-capacitor). The default of 1000 Hz
does not know your crossover. Use a non-polarised type.

RCA cables would only get a warning, but 6 m of them pick up the noise of tools and motors. The last plan fails: **never connect a speaker
below the minimum load of its amplifier.**

The advisor fills the amplifier channels in the order in which the roles first appear. List the amplifiers in the same order, and check
`amp_name` of every speaker in the result.

### Does the list fit the budget?

The list includes the tweeter capacitors, but somebody marked them as optional. It is checked as it is, with the statement that there are
no capacitors, and with 100 USD less to spend:

```sh
python3 -B - <<'EOF'
from garage_audio.bom_advisor import evaluate_bom_budget

items = [
    {'category': 'host_dac', 'name': 'Small computer', 'qty': 1, 'unit_price_usd': 120},
    {'category': 'host_dac', 'name': 'Eight-channel balanced DAC', 'qty': 1, 'unit_price_usd': 260},
    {'category': 'amplification', 'name': 'Four-channel amplifier', 'qty': 1, 'unit_price_usd': 380},
    {'category': 'amplification', 'name': 'Sub amplifier', 'qty': 1, 'unit_price_usd': 240},
    {'category': 'speakers', 'name': 'Two-way speaker', 'qty': 2, 'unit_price_usd': 260},
    {'category': 'speakers', 'name': 'Passive subwoofer', 'qty': 1, 'unit_price_usd': 280},
    {'category': 'cables_wiring', 'name': 'Speaker cable and XLR cables', 'qty': 1, 'unit_price_usd': 110},
    {'category': 'cables_wiring', 'name': 'Tweeter capacitor 33 uF', 'qty': 2, 'unit_price_usd': 8, 'required': False},
    {'category': 'cables_wiring', 'name': 'Spare XLR cables', 'qty': 1, 'unit_price_usd': 35, 'required': False},
    {'category': 'measurement_calibration', 'name': 'Measurement microphone', 'qty': 1, 'unit_price_usd': 75},
    {'category': 'acoustic_treatment', 'name': 'Absorber panel', 'qty': 4, 'unit_price_usd': 35, 'required': False},
]
plans = {
    'the list': {'budget_usd': 2050},
    'the list, capacitors stated as absent': {'budget_usd': 2050, 'tweeter_protection_cap': False},
    'the list, 100 USD less': {'budget_usd': 1950},
}
for name, change in plans.items():
    report = evaluate_bom_budget({'topology': 'biamp_sub', 'items': items, **change})
    print(f"{name}: {report['status']}, {report['verdict']}")
    print(f"   cost {report['total_cost_usd']:.2f}, budget {report['budget_usd']:.2f}, "
          f"difference {report['budget_delta_usd']:+.2f} USD")
    print(f"   drop {[row['name'] for row in report['drop_candidates']]}, then {report['cost_after_drops_usd']:.2f} USD")
    print(f"   tweeter protection planned: {report['tweeter_protection_planned']}")
    for message in report['violations'] + report['warnings']:
        print('  *', message)
EOF
```

```text
the list: warn, over_budget_optional
   cost 2176.00, budget 2050.00, difference +126.00 USD
   drop ['Absorber panel'], then 2036.00 USD
   tweeter protection planned: True
  * The cost of 2176.00 USD is 126.00 USD over the budget.
the list, capacitors stated as absent: warn, over_budget_optional
   cost 2176.00, budget 2050.00, difference +126.00 USD
   drop ['Absorber panel'], then 2036.00 USD
   tweeter protection planned: False
  * The cost of 2176.00 USD is 126.00 USD over the budget.
  * tweeter_protection_cap is false, so Tweeter capacitor 33 uF in the list does not count; biamp_sub needs tweeter protection capacitors before the first power-up.
the list, 100 USD less: fail, over_budget
   cost 2176.00, budget 1950.00, difference +226.00 USD
   drop ['Absorber panel', 'Spare XLR cables'], then 2001.00 USD
   tweeter protection planned: True
  * The cost of 2176.00 USD is 226.00 USD over the budget; even without the optional items it is 2001.00 USD.
```

With 2050 USD, leaving out the absorber panels is enough. They can follow later. With 1950 USD, even dropping the spare cables too leaves
the list over the budget, so a required part has to become cheaper. **The capacitors are never suggested for dropping**, although
they are marked as optional: do not save on them.

`tweeter_protection_cap: false` wins over the name in the list. Without that field **only the name is looked at**, so check that the
capacitors really are in the basket. The budget check knows nothing about the signal chain either: run both.

### Can a saved result be trusted?

A result may come from a file, a forum or an agent. The audit works it out again from its inputs. Here it sees a signal chain
without a capacitor, with simpler ratings than above, as it was calculated, with the warning removed, with a claim that it was applied, and cut off in the middle:

```sh
python3 -B - <<'EOF'
import json
from garage_audio.bom_advisor import audit_bom_plan, validate_signal_chain

amplifier = {'rated_watts_8ohm': 100, 'rated_watts_4ohm': 160, 'min_load_ohm': 4, 'input_sensitivity_vrms': 1.4,
             'input_type': 'balanced'}
speakers = [('Woofer left', 'woofer', 8, 88), ('Woofer right', 'woofer', 8, 88), ('Tweeter left', 'tweeter', 8, 92),
            ('Tweeter right', 'tweeter', 8, 92), ('Subwoofer', 'sub', 4, 90)]
inputs = {
    'topology': 'biamp_sub',
    'dac': {'channels': 8, 'output_type': 'balanced', 'max_output_vrms': 4.0, 'sample_rate_hz': 48000},
    'amps': [{'name': 'Four-channel amplifier', 'channels': 4, **amplifier},
             {'name': 'Sub amplifier', 'channels': 1, **amplifier}],
    'speakers': [{'name': name, 'role': role, 'nominal_ohm': ohm, 'rms_watts': 100, 'sensitivity_db_1w1m': sensitivity}
                 for name, role, ohm, sensitivity in speakers],
    'bringup_accessories': {'measurement_mic': True, 'gfci_circuit': True},
    'f_protect_hz': 600,
}
result = validate_signal_chain(inputs)
copies = {
    'as calculated': result,
    'warning removed': {**result, 'status': 'pass', 'warnings': []},
    'claims to be applied': {**result, 'applied': True},
    'cut off': json.dumps(result)[:200],
}
for name, copy in copies.items():
    audit = audit_bom_plan({'kind': 'signal_chain', 'inputs': inputs, 'result': copy})
    print(f"{name}: ok {audit['ok']}, {audit['status']}, the plan itself: {audit['recomputed_status']}")
    for message in audit['violations']:
        print('  *', message)
    skipped = [check['name'] for check in audit['checks'] if check['status'] == 'skipped']
    if skipped:
        print('   skipped:', skipped)
EOF
```

```text
as calculated: ok True, warn, the plan itself: warn
warning removed: ok False, fail, the plan itself: warn
  * the inputs give the status warn, which the result does not state. A series tweeter protection capacitor must be installed before the first power-up; none is stated.
  * status: does not match what the inputs give.
  * warnings: is not a list of 1 entries.
claims to be applied: ok False, fail, the plan itself: warn
  * plan.result.applied: must be false; this advisor never changes anything.
cut off: ok False, fail, the plan itself: None
  * plan.result: must be an object
   skipped: ['read_only', 'inputs', 'figures', 'verdict']
```

**`ok True` means that the result is genuine, not that the plan is good.** The first copy is honest about the missing capacitor, so read
`recomputed_status` and the `warnings` as well. The audit never raises: what it cannot read fails, and a `skipped` check did not pass. It
cannot tell whether the inputs describe your real parts.

### The same with an agent

The BOM advisor also has the command `garage-audio bom`, with `chain`, `budget` and `audit`, and the agent operations
`bom.validate_signal_chain`, `bom.evaluate_budget` and `bom.audit_plan` (PR #140). Since PR #137 the ops MCP server has three read-only
tools for it:
`bom_check_compatibility`, `bom_budget_plan` and `bom_audit` ([ops MCP](../ops-mcp.md)). They take the same inputs as the Python
functions, and wrap the result with a `safe` flag. For the signal chain and the budget, `safe` is `false` not only on a failure, but also
when the tweeter protection or the electrical safety check warns. So a chain without a stated capacitor is `compatible`, but not `safe`.
`bom_audit` wants `{"plan": ...}`: either `kind`, `inputs` and `result`, or the whole answer of one of the other two tools. It is `safe`
only if the result is genuine and the plan itself is safe. An agent with a shell in the checkout can also run the Python blocks above
with your values. In the dashboard, **Ask the agent about this signal chain** and **Ask the agent about this budget** send the
calculated result to Chat, with the request to advise first and not to order, apply or play anything. That needs an operator session and
a chat that is ready.

### Who does what

| | |
|---|---|
| **The agent** | The ops MCP tools `bom_check_compatibility`, `bom_budget_plan` and `bom_audit`, the command `garage-audio bom`, the agent operations `bom.*`, or with a shell the three Python functions, all read-only. It should ask for the values of the data sheets and the crossover frequency, and not guess them. It should stop at `fail`, and at every warning about the tweeters |
| **You** | Read the data sheets, look up the prices with tax and shipping, decide what to leave out, order the parts, and check the capacitors when they arrive |
| **Safety** | Nothing here buys, plays, measures or applies anything. No bi-amp system without a capacitor in series with each tweeter, and no speaker below the minimum load of its amplifier |

- **Install the capacitors before the first power-up.** They do not replace the high-pass in the DSP: a bi-amped tweeter needs both.
- **Use a circuit with ground-fault protection, and never lift a safety ground** to cure hum.
- **`pass` and `within_budget` do not mean safe to switch on.** Go through the
  [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) first.
- **The advisor judges only the values you enter**, and has been tested with synthetic data only. It uses the nominal impedance. If a
  speaker is close to the minimum load, also use the stricter [amplifier matching](../amp-matching.md#minimum-impedance).

More: [BOM advisor](../bom-advisor.md), its
[dashboard panel](../dashboard.md#hardware-bom-budget--signal-chain-compatibility) (`#bom`),
[cabling advisor](../cabling-advisor.md),
[recipe 15](#15-winter-garage-checkup--hardware-bom-safety-frost-point-condensation-guard--acoustic-drift-check) for more on capacitors
in a parts list, and [recipe 17](#17-long-garage-speaker-wire--interconnect-run-check) for the cables.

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
