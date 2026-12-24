# DSP workflow from placement to backup

One tuning job from start to finish: place the speakers, check the microphone, plan the cuts, lint the result, set the limiter,
and notice when the sound drifts. Every step has a check that must pass before the next one starts.

| Step | Question | Tool |
|---|---|---|
| [1. Room](#1-place-the-speakers-and-check-the-room) | What can only moving things fix? | `room-modes`, placement advisor |
| [2. Measurement](#2-check-the-microphone-and-the-sweeps) | Can I trust the numbers? | `mic-check` |
| [3. Target](#3-choose-a-target-and-plan-the-cuts) | Which peaks are worth a cut? | `target` |
| [4. Lint](#4-lint-and-compare-the-configuration) | Is the new configuration safe, and what changes? | `lint-dsp` |
| [5. Limiter](#5-calibrate-the-limiter) | What does the driver survive? | `limiter` |
| [6. Upkeep](#6-watch-for-drift-and-keep-a-copy) | Is it still as good as on the first day? | Acoustic history, `bundle` |

> **All numbers here are synthetic.** The commands were run and the output is real, but nobody has measured a room or heard a
> result with this workflow. See [what is verified](#what-is-verified-and-what-is-not).

**Wire first.** This page assumes a system that was wired and identified as in
[hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md).

## What the agent can do, and what it cannot

The project is built so that an agent can do the work directly, because the limits do not depend on the agent.

| The agent can do this directly | Hard boundary, whoever asks |
|---|---|
| Run every planner and check on this page | A plan applies nothing. It is marked `"applied": false`, or says so in its text |
| Apply and change EQ: `dsp_filters_apply`, `dsp_eq_set` | **Cut-only:** each filter from -12 to 0 dB, at most 6 per speaker. No boost can be expressed |
| Play measurement signals: `measurement_start` | **-12 dBFS at most**, and -18 dBFS without a tuning policy file. The owner can only lower it |
| Identify a speaker: `speaker_identify` | **-20 dBFS at most.** The worker chooses the frequency |
| Apply a layout and change the crossover: `audio_layout_apply`, `audio_biamp_crossover_set` | **Bi-amp tweeter high-pass of 800 Hz or more**, or the owner's higher floor. No tool lowers the floor |
| Set trims and delays: `audio_speaker_align_set` | Trims from -24 to 0 dB. **Delays from 0 to 20 ms, never negative** |
| Undo and save: `dsp_revert`, `dsp_snapshot_save` | The limiter stays the last step on every output. There is no "off" |
| Play, pause and stop | **Playback stops after 4 hours.** Nothing extends it |

**Only you can** wire the system, place the microphone, stay in the room during sweeps, set the amplifier gain, state the ratings of
your drivers, edit the root-owned policies, and judge the result by ear.

- **A change needs no approval by default**, stops playback, and is heard at the next Play. The owner can switch changes or
  measurements off in the [tuning policy](../operations/install.md#10b-tuning-policy). The ops MCP server can also
  [ask a human first](../ops-mcp.md#human-approval).
- **The device worker enforces the right column on the Docker stack.** With a CamillaDSP configuration of your own, most of it is
  up to you. Every limit and its scope: [the limits](architecture-and-safety.md#the-limits).

## Before you start

The commands need a checkout and Python 3.13 or newer, but no audio hardware and no network. They play nothing and apply
nothing. Run this once in the checkout, in bash or zsh. It defines the command for this terminal and moves to a practice directory
outside the repository:

```sh
repo="$PWD"
garage-audio() { PYTHONPATH="$repo" python3 -B -m garage_audio.cli "$@"; }
mkdir -p ../garage-audio-tuning
cd ../garage-audio-tuning
```

For a single command, `PYTHONPATH=. python3 -B -m garage_audio.cli ...` in the checkout does the same. The steps build on each
other, so run them in order. Some output is an excerpt; `... (shortened)` marks lines left out in the middle.

**The example:** stereo with two ported 6-inch bookshelf speakers in a garage of 6 x 4 x 3 m.

## 1. Place the speakers and check the room

**EQ cannot fill a null.** The reflected sound cancels the direct sound, also after a boost. So move things first, as long as it
costs nothing.

```sh
garage-audio room-modes analyze --length 6 --width 4 --height 3 --front-wall 0.6 --side-wall 1.0
```

```text
Room 6.00 m (19.7 ft) x 4.00 m (13.1 ft) x 3.00 m (9.8 ft), 72.0 m3
Schroeder frequency: 167 Hz (RT60 0.5 s, assumed)
... (shortened)
     28.58 Hz  (1,0,0)   axial length
     42.88 Hz  (0,1,0)   axial width
     51.53 Hz  (1,1,0)   tangential
... (shortened)
  - Axial modes (0,0,1) and (2,0,0) coincide at 57.17 Hz.
... (shortened)
Predicted SBIR nulls: 143 Hz (front wall, 0.60 m (2.0 ft)), 86 Hz (side wall, 1.00 m (3.3 ft)).
```

The [placement advisor](../placement-advisor.md) searches for a better position. It has no command, but works from Python:

```sh
PYTHONPATH="$repo" python3 -B - <<'EOF'
from garage_audio.placement_advisor import optimize_placement

best = optimize_placement({'length_m': 6, 'width_m': 4, 'height_m': 3}, top_n=1)['candidates'][0]
print('score', best['score'])
for note in best['setup_notes'][:3]:
    print('-', note)
EOF
```

```text
score 96.0
- Put both speakers 0.71 m from the front wall and 0.40 m from their side walls, measured to the middle of the front baffle, 3.20 m apart.
- Bring their acoustic centre to 1.10 m above the floor.
- Put the seat in the middle of the width, 3.48 m from the front wall and 2.52 m from the rear wall, ears at 1.10 m.
```

The score compares placements in an empty box. It does not predict the sound, and it knows no doors, cars or workbenches.

**Go on when** the speakers and the seat are where they will stay. If the room rings, treat it before you EQ it:
[treatment planner](../treatment-planner.md). More: [room modes and boundary nulls](../room-acoustics.md).

## 2. Check the microphone and the sweeps

A correction built on a bad sweep makes the sound worse. Three checks, in this order.

**The calibration file.** Use the one that belongs to the serial number of your microphone: the 90° file if it points at the
ceiling, the 0° file if it points at the speaker.

```sh
cat > mic-90deg.txt <<'EOF'
"Sens Factor =-1.378dB, 90deg"
20,-0.42
25,-0.30
31.5,-0.20
40,-0.10
50,-0.05
63,0.00
80,0.02
100,0.05
160,0.03
250,0.00
400,-0.03
630,0.01
1000,0.05
1600,0.10
2500,0.15
4000,0.22
6300,0.30
8000,0.36
10000,0.41
12500,0.45
16000,0.48
20000,0.50
EOF
garage-audio mic-check calibration --file mic-90deg.txt --expected-orientation 90deg
```

```text
Microphone calibration: PASS
  [pass] Sens Factor is -1.378 dB
  [pass] Orientation is 90deg, expected 90deg
```

**One sweep.** This recording is clean, but it was played at -6 dBFS. It fails with exit status 1:

```sh
garage-audio mic-check sweep --playback-level-dbfs -6 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

```text
Sweep quality: FAIL
  [fail] Playback level is -6.0 dBFS, the ceiling is -12 dBFS
```

**No option raises the -12 dBFS.** If the microphone hears too little, raise its preamp gain or move it closer.

**The session.** Take at least three sweeps without touching anything, and compare them:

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
garage-audio mic-check session --session-json session.json --calibration-file mic-90deg.txt \
  --expected-orientation 90deg
```

```text
Measurement session: PASS
  Ready for PEQ: yes, 3 sweeps, calibration pass
  bass: standard deviation 0.152753 dB over 3 sweeps [pass]
  mid: standard deviation 0.1 dB over 3 sweeps [pass]
```

**Go on when** it says `Ready for PEQ: yes` and you have read the warnings. It means that nothing failed. It does not mean that the
microphone was in the right place, and the check believes the levels you enter. More: [measurement QA](../measurement-qa.md).

On the running system, the ops MCP server can [measure](../ops-mcp-measurement.md) through the device worker. Or measure with
another program and enter the values.

## 3. Choose a target and plan the cuts

A measurement is a file with frequencies and levels. This one has a peak at 50 Hz, a smaller one at 160 Hz and a dip at 100 Hz:

```sh
cat > measurement.json <<'EOF'
{
  "freqs_hz": [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000],
  "db": [71, 75, 79, 84, 87, 82, 76, 72, 74, 79, 77, 73, 74, 75, 74, 75, 74, 74, 75, 74, 73]
}
EOF
garage-audio room-modes classify --measurement measurement.json --length 6 --width 4 --height 3 \
  --front-wall 0.6 --side-wall 1.0
```

```text
3 clear peaks or dips found. Nothing was applied.
      50.0 Hz    +6.7 dB  room_mode_peak  -> cut_only_peq_candidate
... (shortened)
     100.0 Hz    -5.3 dB  modal_null  -> reposition_only (do not boost)
... (shortened)
     160.0 Hz    +4.6 dB  room_mode_peak  -> cut_only_peq_candidate
```

So two peaks may get a cut, and the dip needs a move. Use 1/12 octave or finer for a real measurement; this file is coarse to
keep it short.

`garage-audio target list` shows the built-in curves. Work out a plan within the limits of the device worker, with at most 6
filters up to 1000 Hz, and no cut deeper than 6 dB for a first try:

```sh
garage-audio target synthesize --measurement measurement.json --target harman-garage \
  --max-bands 6 --max-freq 1000 --max-cut-db -6
garage-audio target synthesize --measurement measurement.json --target harman-garage \
  --max-bands 6 --max-freq 1000 --max-cut-db -6 --json > plan.json
```

```text
Cut-only plan for harman-garage: 2 bands. Nothing was applied.
       50.0 Hz   -6.00 dB  Q 1.97
      160.0 Hz   -2.31 dB  Q 3.86
RMS error 3.49 -> 2.42 dB, highest peak +9.00 -> +2.98 dB (predicted).
```

- **The dip at 100 Hz stays.** A target above 0 dB is not a boost either: it only means that less is cut there.
- **"Predicted" is filter math for one position.** Measure several positions around the seat, and do not cut what only one shows.
- **Two or three cuts are normal.** Many narrow filters follow the measurement, not the room.

[Target curves](../target-curves.md) explains the calculation. To be led through measuring, proposing, comparing and saving in one
session, use `garage-audio tune` instead: [guided room tuning](../guided-room-tuning.md). It fits its own cuts.

## 4. Lint and compare the configuration

Turn the plan into complete configurations with the compiler of this project: one without the cuts, one with them, and one in which
somebody tried to fill the dip with 9 dB:

```sh
PYTHONPATH="$repo" python3 -B - <<'EOF'
import json
from garage_audio.audio_config import compile_graph

with open('plan.json') as file:
    bands = json.load(file)['plan']['bands']
cuts = [{'freq': band['freq_hz'], 'q': band['q'], 'gain': band['gain_db']} for band in bands]
before = {'schema': 2, 'layout': '2.0', 'outputs': {'main_left': 1, 'main_right': 2}, 'headroom_db': -6}
after = {**before, 'correction': {'main_left': cuts, 'main_right': cuts}}

def save(name, content):
    with open(name, 'w') as file:
        json.dump(content, file, indent=2)

save('spec.json', after)
save('before.json', compile_graph(before, '/unused', channels=2))
graph = compile_graph(after, '/unused', channels=2)
save('after.json', graph)

boost = {'freq': 100, 'q': 2, 'gain': 9}
try:
    compile_graph({**before, 'correction': {'main_left': [boost]}}, '/unused', channels=2)
except ValueError as error:
    print('The compiler refuses the boost:', error)

# So somebody edits the CamillaDSP configuration by hand instead:
graph['filters']['fill'] = {'type': 'Biquad', 'parameters': {'type': 'Peaking', **boost}}
graph['pipeline'].insert(-1, {'type': 'Filter', 'channels': [0, 1], 'names': ['fill']})
save('boosted.json', graph)
EOF
```

```text
The compiler refuses the boost: invalid cut-only correction
```

**Check** the new one:

```sh
garage-audio lint-dsp check after.json --speaker-mode stereo
```

```text
Verdict: PASS
... (shortened)
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
```

**`skipped` does not mean passed.** With bi-amp, name every tweeter output with `--tweeter-channel`, as in the
[wiring guide](hardware-wiring-and-safety.md#2-lint-the-configuration). For a ported sub, use `--ported-sub-channel` with
`--port-tuning-hz`.

**Look at the response** where the plan works:

```sh
garage-audio lint-dsp response after.json --frequencies-hz 50 --frequencies-hz 100 --frequencies-hz 160 --frequencies-hz 1000
```

```text
Output 0: peak -6.00 dB at 0 Hz, lowest -12.02 dB at 50 Hz
       Hz        dB  degrees
       50    -12.02     -1.4
      100     -6.81      8.3
      160     -8.50      6.9
     1000     -6.01      1.7
```

The headroom takes off 6 dB everywhere, and the cuts come on top. The skirts of the cuts also lower the dip a little.

**Compare** old and new. This is the change you want to see:

```sh
garage-audio lint-dsp diff before.json after.json
```

```text
Before: PASS, after: PASS
  Output 0: at most +0.00 dB louder and -6.02 dB quieter
  Output 1: at most +0.00 dB louder and -6.02 dB quieter
Safer or equal: yes
Verdict: PASS
```

And this one you do not. It exits with 1:

```sh
garage-audio lint-dsp diff after.json boosted.json
```

```text
Before: PASS, after: FAIL
  Output 0: at most +9.00 dB louder and +0.00 dB quieter
  Output 1: at most +9.00 dB louder and +0.00 dB quieter
New violation: Output 0: the chain reaches +2.20 dB at 100.4 Hz; the limit is 0 dB.
New violation: Output 1: the chain reaches +2.20 dB at 100.4 Hz; the limit is 0 dB.
Safer or equal: no
Verdict: FAIL
```

**Go on when** the diff says `Safer or equal: yes`, or you know why it does not. The linter reads files, not the running system, and
a pass is not an approval. More: [DSP linter](../dsp-linter.md).

## 5. Calibrate the limiter

The default ceiling of -1 dBFS keeps the digital signal in range, but knows nothing about your driver. For a better one, you need
the continuous power rating and impedance of the speaker, its port tuning, and the **voltage gain of the amplifier**. The gain
matters most: 6 dB more than stated is four times the power.

```sh
garage-audio limiter design --driver-preset bookshelf_6in --amp-power 100 --amp-gain-db 26 --safety-margin-db 3.1
garage-audio limiter design --driver-preset bookshelf_6in --amp-power 100 --amp-gain-db 26 --safety-margin-db 3.1 \
  --json > limiter.json
```

```text
Limiter plan for a fullrange, ported (bookshelf_6in). Nothing was applied.
  Driver           60 W into 8 ohm: at most 21.91 Vrms, peaks of 69.28 V
... (shortened)
  Limiter ceiling  -8.31 dBFS, set by the thermal limit with a margin of 3.1 dB
... (shortened)
  High-pass        37.5 Hz, 24 dB/octave (subsonic_hpf, required)
```

Why 3.1 dB: the limiter clips. A signal driven far into it becomes a square wave, which heats up to twice as much as the sine that
the ceiling is calculated for. The larger margin covers that, and the plan warns that it is outside the usual range.
[Details](../limiter-advisor.md#a-clamping-limiter-and-heat).

**Heat and excursion** in the worst case, a sine at full scale:

```sh
garage-audio limiter simulate --plan-json limiter.json --digital-drive-dbfs 0 --frequency-hz 30 --frequency-hz 100
```

```text
  Limiter          ceiling -8.31 dBFS, takes off 8.31 dB, margin -8.31 dB
  Heat             49.02 W, 81.7 % of 60 W, headroom 0.88 dB
... (shortened)
       30 Hz       28.60 W, excursion risk moderate: below the port tuning of 50 Hz, and the high-pass takes off only 8.4 dB
      100 Hz       49.02 W, excursion risk low: within the range where the driver is controlled
Warning: The limiter takes off 8.31 dB. The CamillaDSP Limiter clamps, so this is audible distortion.
```

The coil stays within its rating. **The cone is another matter:** below the port tuning, only the high-pass helps, and excursion is
estimated as a risk, not calculated.

**Audit** the plan, and again after every edit. Somebody puts the ceiling back to -1 dBFS:

```sh
garage-audio limiter audit --plan-json limiter.json
python3 -B - <<'EOF'
import json

with open('limiter.json') as file:
    plan = json.load(file)['plan']
plan['limiter']['clip_limit'] = -1
with open('edited.json', 'w') as file:
    json.dump(plan, file)
EOF
garage-audio limiter audit --plan-json edited.json
```

```text
Safety audit: passed
... (shortened)
Safety audit: FAILED
  - limiter.clip_limit: -1 dBFS lets more through than the driver takes, which is -5.21 dBFS
```

### Put it to use

**The agent cannot set the limiter.** Protection belongs to the owner: on the Docker stack, a person writes the values into the
root-owned [tuning policy](../operations/install.md#10b-tuning-policy) and checks the file. Here that would be
`protection.limiter_db` -8.31 and `protection.mains_highpass_hz` 37.5. Four things to know:

- **One limiter level holds for all outputs.** With a sub or bi-amp, design a plan for every driver and use the lowest ceiling.
- **The worker takes -12 to -0.1 dBFS.** If a plan needs less, use an analog pad or less amplifier gain.
- **Its protective high-pass falls by 12 dB per octave**, not by the 24 of the plan, so it takes off less below the port tuning.
- **Lower the headroom too.** With a headroom of -6 dB, loud peaks reach the ceiling of -8.31 dBFS and are clipped. With -9 dB,
  they mostly stay below it. A limiter is for accidents, not a volume control.

Compile that and compare it with step 4. The option for ported subs also checks these ported speakers:

```sh
PYTHONPATH="$repo" python3 -B - <<'EOF'
import json
from garage_audio.audio_config import DEFAULT_PROTECTION, compile_graph

with open('spec.json') as file:
    final = {**json.load(file), 'headroom_db': -9}
protection = {**DEFAULT_PROTECTION, 'limiter_db': -8.31, 'mains_highpass_hz': 37.5}
with open('final-spec.json', 'w') as file:
    json.dump(final, file, indent=2)
with open('final.json', 'w') as file:
    json.dump(compile_graph(final, '/unused', protection, channels=2), file, indent=2)
EOF
garage-audio lint-dsp diff after.json final.json
garage-audio lint-dsp check final.json --speaker-mode stereo \
  --ported-sub-channel 0 --ported-sub-channel 1 --port-tuning-hz 50
```

```text
Safer or equal: yes
Verdict: PASS
... (shortened)
  Output 0: peak -9.00 dB at 2.4e+04 Hz, limiter -8.31 dBFS, high-pass 37.5 Hz
  Output 1: peak -9.00 dB at 2.4e+04 Hz, limiter -8.31 dBFS, high-pass 37.5 Hz
Verdict: PASS
... (shortened)
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
```

A tweeter always needs `--tweeter-hpf-hz` with 800 Hz or more, otherwise `limiter design` refuses. More:
[limiter advisor](../limiter-advisor.md), or the
[dashboard panel](../dashboard.md#speaker-protection-and-limiter-calibration).

### Apply, listen, measure again

Nothing has been applied so far. On the running system:

1. **Agent:** saves a way back with `dsp_snapshot_save`.
2. **Agent:** applies the cuts with `dsp_filters_apply`, or with
   [`room_apply_correction`](../ops-mcp-room-correction.md#7-apply) on the ops MCP server. Playback stops.
3. **You:** amplifier down, press Play, and raise it slowly.
4. **Both:** measure again at the **same** positions and level, with the correction active, and compare. Keep the change only if
   the peaks are lower and nothing else got worse. Otherwise use `dsp_revert`.

The full procedure with pass criteria: [measure, improve, verify](measure-improve-verify.md#commissioning-order-l1-to-l7).

## 6. Watch for drift and keep a copy

### Drift

Pin the measurement of the accepted tuning as the reference, and measure again once a month, or after you moved something. In this
example, the bass below 100 Hz is 4 dB weaker the next month:

```sh
mkdir -p -m 700 state
PYTHONPATH="$repo" python3 -B - <<'EOF'
import json
from garage_audio.acoustic_history import AcousticHistoryStore

with open('measurement.json') as file:
    measured = json.load(file)
pairs = list(zip(measured['freqs_hz'], measured['db']))
history = AcousticHistoryStore('state/acoustic-history.json')
history.record_snapshot('Accepted tuning', [{'freq_hz': f, 'db': db} for f, db in pairs],
                        recorded_at='2026-01-05T18:00:00Z', pin_as_reference=True)
history.record_snapshot('Monthly check', [{'freq_hz': f, 'db': db - 4 if f < 100 else db} for f, db in pairs],
                        recorded_at='2026-02-05T18:00:00Z')
report = history.detect_drift()
print(report['status'])
for finding in report['findings']:
    print(finding['severity'] + ':', finding['explanation'])
for action in report['recommended_actions']:
    print('-', action)
EOF
```

```text
drift_detected
warning: The level at 20 Hz moved -4.0 dB from the reference
- Run diagnostics_analyze to inspect room response
- Check for moved speakers, furniture or microphone position, then measure again
```

**Do not answer drift with more EQ.** Look for the cause first: a moved speaker, an open door, a loose cable, a changed gain. Drift
only means something if the microphone, its position and the level were the same.

On the running system, an agent uses the operations `acoustic.record`, `acoustic.pin_reference` and `acoustic.drift`, and the
dashboard [shows the result](../dashboard.md#acoustic-history-and-drift). **Nothing measures or checks by itself.** More:
[acoustic history](../acoustic-history.md).

### A portable copy

A bundle holds scenes, DSP snapshots, room profiles and guided-tuning profiles, without values of the host. This stores the
configuration of step 5 as a snapshot, as `dsp_snapshot_save` does on the real system, and exports it:

```sh
PYTHONPATH="$repo" python3 -B - <<'EOF'
import json
from garage_audio.dsp_snapshots import SnapshotStore

with open('final-spec.json') as file:
    SnapshotStore('state/dsp-snapshots.json').save('Workshop tuning', json.load(file), 1)
EOF
garage-audio bundle export --state-dir state --name workshop --output workshop.json
garage-audio bundle validate workshop.json
garage-audio bundle diff workshop.json --state-dir other
```

```text
  dsp_snapshots: 1
... (shortened)
The bundle is valid.
... (shortened)
An import would change this. Nothing was written.
... (shortened)
  dsp_snapshots: 1 added, 0 updated, 0 unchanged, 0 removed if replace
```

`export` never replaces a file, and a snapshot name can be used only once. To repeat this step, start in a new directory.

- **An import only stores records.** Nothing is heard until somebody applies a snapshot, and then the same limits hold.
- **A correction belongs to one room and one pair of speakers.** Measure again after you move it.
- **A bundle is not a full backup.** Measurements, the acoustic history, the active configuration, and the device and tuning policies
  are not in it. Use [`garage-audio backup`](../operations/backup-restore.md) for these, with `--worker-evidence` for the active
  configuration, and keep that file private.
- **Read a bundle before you share it.** Names and notes are in it.

More: [profile bundles](../profile-bundles.md).

## What is verified and what is not

- **In software:** every command with output on this page was run, on synthetic values. The planners, the compiler and the limits
  are tested with fakes and calculated data.
- **On real hardware:** only stereo playback, on one reference system. **Measuring, corrections, subs, bi-amp and the limiter have not
  been confirmed with speakers.** No improvement from a capture, a correction and a new measurement is claimed.
- **A passed check** says that the numbers are within the limits, if the values you entered are right. It is not a measurement, not a
  hearing limit and not full protection of a driver.

More: [what this does not promise](architecture-and-safety.md#what-this-does-not-promise).

## Where next

- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md)
- [Use-case cookbook](use-cases.md): several subs, quiet listening, two rooms, DIY speakers
- [What an agent can help you do](agent-workflows.md): example prompts
- [Planning and tuning symptoms](troubleshooting.md#planning-and-tuning-symptoms-offline-tools): when a check fails
