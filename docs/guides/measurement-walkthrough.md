# Try the measurement workflow with example data

Go through the whole path from a microphone calibration to a checked, cut-only room correction, before you buy a USB DAC or a
measurement microphone. It needs a laptop with Python 3.13 or newer and a checkout; the commands themselves run in seconds.

> **All files in [`examples/measurements/`](../../examples/measurements/) are SYNTHETIC EXAMPLE DATA.** They were calculated, so that
> anybody can try the pipeline offline before connecting real hardware. They describe no real microphone, room, speaker or device.
> **Never use them for a real measurement or a real system**, and do not take the results as advice for your garage.

| File | What it imitates | Used in |
|---|---|---|
| [example-usb-mic-90deg.cal](../../examples/measurements/example-usb-mic-90deg.cal) | The 90° calibration of a USB measurement microphone | Steps 1 and 2 |
| [example-sub-alignment.json](../../examples/measurements/example-sub-alignment.json) | A sub that arrives about 4.5 ms after the main speakers | Between steps 2 and 3 |
| [example-2car-garage-raw.json](../../examples/measurements/example-2car-garage-raw.json) | The response of a 2-car garage at one seat, without EQ | Steps 3 and 5 |
| [example-2car-garage-tune-session.json](../../examples/measurements/example-2car-garage-tune-session.json) | The same garage, left and right, for `garage-audio tune` | Step 3, optional |
| [example-2car-garage-tuned-camilladsp.json](../../examples/measurements/example-2car-garage-tuned-camilladsp.json) | A CamillaDSP configuration with the fitted cuts | Step 4 |

The calibration, the response and the CamillaDSP file say so themselves. The other two have formats that refuse extra fields; the
tune session states `"source": "synthetic"`, and the sub alignment is labelled only here and by its name.

## Setup

Run everything in **one shell, in the root of the checkout**:

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }
work=$(mktemp -d)       # outside of the checkout
garage-audio version
```

Nothing here needs the network, audio hardware, root or an installed package. Nothing plays or records sound, or changes a sound
configuration. All results go to `$work`.

## Step 1: check the microphone calibration

Every measurement microphone deviates a little from flat. Its calibration file says how much, and a wrong or damaged file ends up in
every correction you make.

```sh
garage-audio mic-check calibration --file examples/measurements/example-usb-mic-90deg.cal --expected-orientation 90deg
```

```text
Microphone calibration: PASS
  [pass] Sens Factor is -1.35 dB
  [pass] Orientation is 90deg, expected 90deg
  [pass] Every row is numeric
  [pass] 132 calibration points
  [pass] Lowest frequency is 10.346 Hz
  [pass] Highest frequency is 20000 Hz
  [pass] Frequencies rise strictly
  [pass] Largest offset is 4.27 dB
  [pass] Largest step between neighbouring points is 0.44 dB
Read-only: nothing was played, recorded or applied. Keep sweep playback at or below -12 dBFS.
```

`--expected-orientation 90deg` makes the check fail if the file says that it is for 0°. Your own file can be in order and still get a
warning, for example if it starts above 20 Hz. All checks and limits: [measurement QA](../measurement-qa.md#calibration-file).

## Step 2: plan the sweep and the reflection gate

The [sweep advisor](../sweep-advisor.md) has no command, so call it from Python. This plans a sweep at -18 dBFS, well below the
ceiling of -12 dBFS, for a garage with 48 dBA of background noise:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio.sweep_advisor import plan_measurement_sweep

sweep = {'mode': 'measurement', 'sweep_level_dbfs': -18, 'sample_rate_hz': 48000, 'sweep_length_samples': 262144,
         'averages': 1, 'ambient_noise_dba': 48, 'expected_spl_at_mic_dba': 72, 'sub_low_hz': 20, 'high_hz': 20000}
plan = plan_measurement_sweep(sweep)
print('one short sweep:', plan['status'], '| ceiling', plan['max_allowed_level_dbfs'], 'dBFS | margin',
      plan['margin_to_ceiling_db'], 'dB | SNR', round(plan['effective_snr_db'], 1), 'dB')
for text in plan['recommendations']:
    print('-', text)

better = plan_measurement_sweep({**sweep, 'sweep_length_samples': 524288, 'averages': 4})
print('longer, 4 times:', better['status'], '| level', better['inputs']['sweep_level_dbfs'], 'dBFS | SNR',
      round(better['effective_snr_db'], 1), 'dB |', round(better['total_sweep_time_s']), 's of sweeps')
EOF
```

```text
one short sweep: pass | ceiling -12.0 dBFS | margin 6.0 dB | SNR 31.4 dB
- At the same level, use a sweep of 1048576 samples with 1 average for an effective SNR of 37.3 dB.
- At the same level, use a sweep of 262144 samples with 3 averages for an effective SNR of 36.1 dB.
longer, 4 times: pass | level -18.0 dBFS | SNR 40.4 dB | 44 s of sweeps
```

**Get more signal-to-noise ratio (SNR) with time, never with level.** Twice the length or twice the averages give 3 dB. The second plan
gains 9 dB at the same -18 dBFS. Averages help against steady noise, not against hum, a passing car or a rattle.

Now the gate, for a microphone 1 m in front of a speaker. The sound that bounces off the floor arrives a little later, and the gate keeps
only what came before it. The script also checks the calibration file for a measurement at the seat:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from pathlib import Path
from garage_audio.sweep_advisor import plan_reflection_gate, validate_mic_calibration

gate = plan_reflection_gate({'mic_distance_m': 1.0, 'speaker_height_m': 1.2, 'mic_height_m': 1.2, 'ceiling_height_m': 2.7,
                             'nearest_side_wall_m': 1.5, 'driver_diameter_mm': 165})
print('gate:', gate['status'], '| first reflection:', gate['first_reflection_surface'], 'after', round(gate['t_gate_ms'], 2), 'ms')
print('gated data valid from', round(gate['f_min_gated_hz']), 'Hz, nearfield data up to', round(gate['f_splice_hz']), 'Hz')

text = Path('examples/measurements/example-usb-mic-90deg.cal').read_text(encoding='utf-8')
report = validate_mic_calibration({'text': text, 'orientation': '90deg', 'measurement_type': 'room_omni'})
print('calibration:', report['status'], '|', report['point_count'], 'points |', report['orientation'], 'for', report['measurement_type'])
EOF
```

```text
gate: pass | first reflection: floor after 4.66 ms
gated data valid from 214 Hz, nearfield data up to 661 Hz
calibration: pass | 132 points | 90deg for room_omni
```

- **Below the lower limit of the gate, gated data says nothing.** For the bass, use a nearfield measurement of the driver, or an ungated
  one at the seat.
- **The gate is for judging a speaker, not a room.** The room correction in step 3 needs the reflections, so its measurement is not gated.
- **The two need different calibration files.** For the gated measurement, the microphone points at the speaker (0°). At the seat, it
  points at the ceiling (90°), like the example file.

## Have a sub? Align it first

A sub that arrives late cancels the main speakers around the crossover. Fix this before the EQ, because it changes the response that you
correct. In the example, the crossover is at 80 Hz:

```sh
garage-audio phase summation examples/measurements/example-sub-alignment.json
```

```text
Sum of sub and main at 80 Hz: -7.4 dB, 7.4 dB below an in-phase sum, +129 degrees apart
With the recommended change: -0.0 dB, 0.0 dB below an in-phase sum
Warning: sub and main lose 7.4 dB at 80 Hz against an in-phase sum.
Recommended:
  - Add 4.4601 ms of delay to the main channel.
  - Expected at 80 Hz: -0.0 dB instead of -7.4 dB. Measure again before keeping the change.
  - Never fill a cancellation with an EQ boost: it costs headroom and the null remains.
Verdict: cancellation
Advice only: nothing was applied, played or recorded. Never fill a cancellation with an EQ boost, and measure again before keeping a change.
```

The file holds the measured phase of the main speakers minus that of the sub. The main speakers are ahead, so **they** get the delay: a
delay is never negative, and the late sub cannot be moved forward. The exit status is 0, because the advisor did its job; the verdict is
about the system. More: [phase advisor](../phase-advisor.md#the-sub-arrives-late).

## Step 3: fit cuts to the room

`example-2car-garage-raw.json` imitates the response at the seat after the alignment. A target says how the result should sound. List
them, then fit:

```sh
garage-audio target list --state-dir "$work/state"
garage-audio target synthesize --measurement examples/measurements/example-2car-garage-raw.json --target harman-garage \
  --state-dir "$work/state"
```

The end of the output is the plan:

```text
Cut-only plan for harman-garage: 3 bands. Nothing was applied.
       55.0 Hz   -8.77 dB  Q 4.98
      109.9 Hz   -6.29 dB  Q 5.70
      169.5 Hz   -2.75 dB  Q 7.65
RMS error 2.63 -> 2.35 dB, highest peak +8.77 -> +1.19 dB (predicted).
```

The two strong resonances near 55 and 110 Hz get the deepest cuts, and a smaller one near 170 Hz a mild one. The highest peak above the
target falls from 8.8 to 1.2 dB. **The RMS error hardly improves, and that is honest:** it also counts the dips, and they stay.

The same plan as JSON has the filters in the form that CamillaDSP uses:

```sh
garage-audio target synthesize --measurement examples/measurements/example-2car-garage-raw.json --target harman-garage \
  --state-dir "$work/state" --json > "$work/plan.json"
python3 - "$work/plan.json" <<'EOF'
import json, sys

plan = json.load(open(sys.argv[1]))['plan']
for item in plan['camilladsp_filters']:
    print(json.dumps(item))
print('every gain at or below 0 dB:', all(band['gain_db'] <= 0 for band in plan['bands']))
print('cut_only_verified:', plan['safety_checks']['cut_only_verified'])
EOF
```

```text
{"type": "Biquad", "parameters": {"type": "Peaking", "freq": 54.96, "gain": -8.769, "q": 4.982}}
{"type": "Biquad", "parameters": {"type": "Peaking", "freq": 109.92, "gain": -6.291, "q": 5.699}}
{"type": "Biquad", "parameters": {"type": "Peaking", "freq": 169.51, "gain": -2.745, "q": 7.653}}
every gain at or below 0 dB: True
cut_only_verified: True
```

### Why the dips stay

The example has deep dips near 75 and 138 Hz. No filter touches them, and **Garage Audio never boosts a null**:

- **A null is a cancellation.** At that spot, a reflection arrives in opposite phase and removes the direct sound. A boost raises the
  reflection just as much, so the null remains.
- **It costs a lot.** 10 dB more takes 10 times the amplifier power, and over 3 times the cone travel. That uses up the headroom, and
  can overdrive the driver.
- **It sounds worse elsewhere.** A null belongs to one spot. A step away, the boost is plainly audible.

Move the speaker, the sub or the seat, or treat the surface that reflects. If that is not possible, leave the dip: a narrow one is much
less audible than a peak. [Room acoustics](../room-acoustics.md) helps to find the wall behind a null.

### Optional: the guided session

`garage-audio tune` takes you through the same work step by step, and saves the result. Offline, it changes only its own records:

```sh
tune_state="$work/tune"
garage-audio tune start --profile-name example-garage --measurement-level -30 --state-dir "$tune_state"
garage-audio tune next --state-dir "$tune_state"      # preflight
garage-audio tune next --state-dir "$tune_state" --input examples/measurements/example-2car-garage-tune-session.json
garage-audio tune next --state-dir "$tune_state"      # analyse
garage-audio tune next --state-dir "$tune_state"      # build the candidate
garage-audio tune ab candidate --state-dir "$tune_state"
garage-audio tune commit --state-dir "$tune_state"
```

Every command prints the state of the session. From the last one, for the left speaker:

```text
... (shortened)
  left: +3.1 dB at 36 Hz, stable, can be cut
  left: +11.2 dB at 53 Hz, stable, can be cut
  left: +8.3 dB at 113 Hz, stable, can be cut
  left: +4.2 dB at 172 Hz, stable, can be cut
  left: a 10.8 dB dip at 76 Hz; do not equalise it, move the speaker or the seat
  left: cut 6 dB at 54.741 Hz, Q 4.302
  left: cut 6 dB at 109.361 Hz, Q 5.906
  left: cut 4.285 dB at 171.974 Hz, Q 10
  left: cut 3.177 dB at 38.104 Hz, Q 1.807
Saved: guided-tuning-profiles/example-garage.json
Offline session: the live sound configuration is not changed.
... (shortened)
```

It cuts at the same resonances, but not by the same amount. This is a different fit: it aims at a flat line instead of
`harman-garage`, allows at most four cuts of 6 dB per channel, and works from a separate file for each speaker. Use one of the two
results, never both. More: [guided room tuning](../guided-room-tuning.md).

## Step 4: lint the configuration

Before a filter gets near a speaker, check the whole chain.
[example-2car-garage-tuned-camilladsp.json](../../examples/measurements/example-2car-garage-tuned-camilladsp.json) is derived from the
starter profile [21-bookshelf-sealed-sub.yml](../../examples/dsp-profiles/21-bookshelf-sealed-sub.yml). It is JSON, because the linter
reads only that. What was changed:

- The placeholder EQ is gone. The three cuts of step 3 are **before the mixer**, so that the sub and the main speakers get the same EQ
  and stay in phase at the crossover.
- The placeholder delay of the sub is gone. The bookshelves have the 4.46 ms from the alignment.
- The crossover, the subsonic high-pass and the limiter are the same. **The limiter is still the last filter of every output.**

Check that the file really holds the fitted cuts, then lint it:

```sh
python3 - "$work/plan.json" examples/measurements/example-2car-garage-tuned-camilladsp.json <<'EOF'
import json, sys

plan, config = (json.load(open(path)) for path in sys.argv[1:])
cuts = [config['filters'][name] for name in config['pipeline'][0]['names']]
print('same cuts as in the plan:', cuts == plan['plan']['camilladsp_filters'])
EOF
garage-audio lint-dsp check examples/measurements/example-2car-garage-tuned-camilladsp.json --speaker-mode 2.1
```

```text
same cuts as in the plan: True
CamillaDSP configuration at 48000 Hz
  Output 0 (bookshelf_left): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 1 (bookshelf_right): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 2 (sub): peak -0.60 dB at 29.51 Hz, limiter -0.5 dBFS, high-pass 20 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Read-only: nothing was changed and no sound was played.
```

- **`skipped` does not mean passed.** This system has no output for a tweeter alone, and no ported sub. If yours does, name it with
  `--tweeter-channel` or `--ported-sub-channel` and `--port-tuning-hz`.
- **A pass is not a permission to play loud.** The linter does not know your speakers, amplifiers or wiring.
- `garage-audio dsp-linter` does the same with the [configuration and options in one JSON object](../dsp-linter.md#command-with-json-input).

For the other starter profiles, and for converting YAML to JSON, see [starter DSP profiles](starter-dsp-profiles.md#check-a-profile).

## Step 5: move on to your real garage

### Safety first

| Limit | Value |
|---|---|
| Measurement sweep | **-12 dBFS** at most |
| Identifying a speaker directly | **-20 dBFS** at most |
| Gain of an EQ band | 0 dB at most |
| Limiter | Always on, the last step of every output |

- **These are ceilings, not targets.** Start quiet, with the amplifiers turned down, and go up in small steps. dBFS is not loudness: your
  amplifier decides how loud -12 dBFS is.
- **Wear ear protection** during sweeps, warn everybody else, and keep children and pets out. Keep a hand near the power switch, and stop
  at once if a driver rattles, scrapes or smells.
- If the microphone hears too little, raise its preamp gain, or use a longer sweep. Do not raise the sweep above the ceiling.
- Go through the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) before the first sound.

### Point the microphone to match its file

| Measurement | Microphone | Calibration file |
|---|---|---|
| In the room, at the seat | Points at the **ceiling** | **90°** |
| One speaker, on-axis or nearfield | Points at the **speaker** | **0°** |

Use the files made for the serial number of **your** microphone. The two differ in the treble, so a mix-up gives a wrong tonal balance,
and no later step can notice it. Repeat step 1 with your own file.

### Measure, change one thing, measure again

1. **Save the state before the change.** Keep the measurement as a snapshot in the [acoustic history](../acoustic-history.md), and the DSP
   configuration too: on a running system, an agent does that with `dsp_snapshot_save`.
2. Measure at the seat three times, and check the sweeps with
   [`mic-check session`](../measurement-qa.md#session-repeatability). Go on only if it is ready for PEQ.
3. Repeat steps 3 and 4 with your own files.
4. Apply **one** change. Which paths exist, and what they check: [measure, improve, verify](measure-improve-verify.md).
5. **Measure again**, with the same microphone, position and level, save that as well, and compare. If it is not better, go back.

You can try the comparison now. The second snapshot is only the prediction of step 3, and its label says so:

```sh
PYTHONPATH=. python3 -B - "$work" <<'EOF'
import json, sys
from garage_audio.acoustic_history import AcousticHistoryStore

work = sys.argv[1]
curve = json.load(open(f'{work}/plan.json'))['plan']['predicted_curve']
history = AcousticHistoryStore(f'{work}/history')

def save(label, levels, **options):
    bands = [{'freq_hz': freq, 'db': level} for freq, level in zip(curve['freqs_hz'], levels)]
    return history.record_snapshot(label, bands, source='synthetic', **options)['id']

before = save('Example garage, no EQ', curve['before_db'], pin_as_reference=True)
after = save('Example garage, PREDICTED with cuts', curve['after_db'])
change = history.compare_snapshots(before, after)
print(change['verdict'], '| largest shift', round(change['max_shift_db'], 1), 'dB at', change['max_shift_hz'], 'Hz')
EOF
```

```text
improved | largest shift -8.9 dB at 54.96 Hz
```

**A prediction is not a result.** In your garage, only the second measurement counts, and your ears.

On a running system, the dashboard and the agents keep this history for you. `garage-audio backup` saves the records to one private file:
[backup and restore](../operations/backup-restore.md#making-a-backup).

## Clean up

```sh
rm -r "$work"
```

## What is verified and what is not

- **Verified:** every command on this page was run in this order and ended with exit status 0. The output is real; shortened parts are
  marked.
- **Not verified:** anything acoustic. The data is synthetic, and the example configuration was not loaded into CamillaDSP or played.

## Where next

- [Hardware buying guide](hardware-buying-guide.md): what to look for in a DAC and a microphone
- [First-time setup checklist](first-time-setup-checklist.md): from the first cable to the first sweep
- [DSP workflow from placement to backup](dsp-workflow-end-to-end.md): the same path in more detail, with the limiter and drift
- [Safety invariants](safety-invariants.md): what the project enforces, and where
