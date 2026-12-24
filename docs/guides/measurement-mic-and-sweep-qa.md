# Measurement microphone calibration, sweep QA and noise-floor guide

How to get a room measurement you can trust in a real garage: which microphone and calibration file, where to put it, how quiet it has to
be, how long to sweep, and when to throw a recording away. A small script checks your plan before anything plays, and your numbers
afterwards.

> **The one rule: a measurement sweep never goes above -12 dBFS, and direct speaker identification never above -20 dBFS.** No option,
> setting or approval raises these ceilings. If the signal is too weak, take more time, make less noise or move the microphone. Do not play
> louder.

> **Status:** the presets use typical noise levels, plausible sound levels and a **made-up example calibration**. **Nothing on this page was
> measured with a real microphone.** A `PASS` with a preset says nothing about your microphone or garage.

| You want to | Go to |
|---|---|
| Choose USB or XLR | [USB or XLR microphone](#usb-or-xlr-microphone) |
| Pick the 0° or the 90° file | [Point the microphone to match its file](#point-the-microphone-to-match-its-file) |
| Set up the stand | [Placement and stand](#placement-and-stand) |
| Know whether the garage is quiet enough | [Noise floor](#noise-floor) |
| Choose sweep length and averages | [Sweep level, length and averages](#sweep-level-length-and-averages) |
| Judge a recording | [Check the captured sweep](#check-the-captured-sweep) |
| Check a plan | [Run the checker](#run-the-checker) |
| Find out what went wrong | [Troubleshoot a bad capture](#troubleshoot-a-bad-capture) |

Files: [`check_sweep_readiness.py`](../../examples/measurement-qa/check_sweep_readiness.py), standard library only, and [its
tests](../../examples/measurement-qa/test_sweep_readiness.py). The script plays and records nothing, uses no network and writes nothing.
These modules make the judgements:

| Module | Functions | Judges |
|---|---|---|
| [`garage_audio.sweep_advisor`](../sweep-advisor.md) | `plan_measurement_sweep`, `validate_mic_calibration`, `plan_reflection_gate`, `audit_sweep_plan` | The plan, before the sweep |
| [`garage_audio.noise_floor_advisor`](../noise-floor-advisor.md) | `evaluate_noise_floor`, `noise_presets`, `audit_noise_plan` | The background noise |
| [`garage_audio.measurement_qa`](../measurement-qa.md) | `audit_calibration_file`, `audit_sweep_quality`, `audit_measurement_session` | The calibration file and the recordings |

The script uses all of them except `plan_reflection_gate` and `audit_measurement_session`, which are covered
[below](#repeat-it-and-compare).

## Safety first

- **Ceilings are not targets.** Start quietly and go up in small steps, only as far as needed. dBFS is not loudness: your amplifier decides
  how loud -12 dBFS is.
- **Protect your ears.** Wear hearing protection or leave the garage during a sweep. Warn everybody, and keep children and pets out.
- **Stop at once** if a driver rattles, scrapes or smells. A tweeter without its crossover, or a ported sub without its [subsonic
  filter](subwoofer-enclosure-and-subsonic-protection.md#wire-the-subsonic-filter), can be destroyed below the ceiling too.
- **Phantom power on last, gain at minimum first**, with the amplifier turned down. The [steps are below](#xlr-gain-staging).
- **Run cables and stands where nobody trips**, and out of the path of the garage door.
- **Do not switch off anything that has to run**, such as ventilation while a car or a fuel heater runs, or a freezer you may forget.

## USB or XLR microphone

Both need to be **omnidirectional measurement microphones**. A vocal microphone or a phone has a response of its own that ends up in every
correction, and phones are [not supported](dac-and-mic-compatibility.md#measurement-microphones).

| | USB, for example a UMIK-1 | XLR, for example an ECM8000 on an audio interface |
|---|---|---|
| Power | From USB | 48 V phantom power from the interface |
| Gain | Set in the device or the operating system | The preamp knob of the interface |
| Calibration | Two files for **its own serial number**, 0° and 90° | Often none, or a generic one for the model. An individual calibration is a separate purchase |
| Clock | Its own, not that of the DAC | That of the interface, if this is also the DAC |
| Good for | Levels and EQ | The same, and timing with a loopback cable |
| Without a calibration file | Level check and sweep are refused: `calibration_required` | Allowed, but the result is uncorrected |
| Script | `--mic usb`; `--no-calibration` is a `FAIL` | `--mic xlr`; `--no-calibration` is a `WARN` |

**Take USB** if you want EQ and little to set up. **Take XLR** if you already own an interface with a phantom-powered input, or need exact
timing. In the Docker stack a loopback is [not available](../ops-mcp-measurement.md#worker-mode-docker-stack-workerurl-set), and timing has
low confidence with either kind.

A generic file describes the average microphone of a model, not yours. It is better than nothing, but do not make fine treble corrections
from it.

### XLR gain staging

1. Turn the input gain to **minimum** and the amplifier down.
2. Switch **direct monitoring** off. It can send the microphone to the speakers, a feedback path that the DSP limits do not see.
3. Connect the microphone, then switch on **48 V, only for its input**. Never use it on an input with a loopback cable. If one switch feeds
   several inputs, unplug the loopback first.
4. Play the quiet test sweep and raise the gain until its peak is between about **-20 and -10 dBFS**, a rule of thumb. The checks accept -35
   dBFS up to just below -3 dBFS.
5. **Do not touch the gain again** in this session. Otherwise the sweeps cannot be compared.

Turn off automatic gain control, noise suppression, and any EQ or compressor on the input, also with a USB microphone.

**More gain does not repair a noisy garage.** It raises the noise and the sweep alike. It only helps if the recording is so quiet that the
noise of the preamp itself counts.

### The calibration file

A file lists the deviation of the microphone in dB for each frequency. Two functions read it, and the stricter answer counts:

| | `measurement_qa.audit_calibration_file` | `sweep_advisor.validate_mic_calibration` |
|---|---|---|
| Points | Warning below 20, failure below 10 | Failure below 2 |
| Lowest frequency | Warning above 20 Hz, failure above 25 Hz | Warning above 20 Hz |
| Highest frequency | Warning below 20 kHz, failure below 18 kHz | Warning below 16 kHz |
| Size of a correction | Warning above 15 dB, failure above 25 dB | Failure above 20 dB |
| Orientation | Failure if the file says something else than you expect, warning if it says nothing | Warning if it does not suit the measurement |

**No check can tell whose file it is.** Compare the serial number of the file with the one printed on the microphone. Do not edit a file to
make a check pass; download it again.

## Point the microphone to match its file

A measurement microphone hears treble differently from the front and from the side. So there are two files, and **the file has to match the
direction in which you point the microphone:**

| File | Point the microphone | Use it for | `--measurement-type` |
|---|---|---|---|
| **90°** | Straight up, at the **ceiling** | The room at the seat, several speakers, room EQ | `room_omni` |
| **0°** | At the **speaker** | One speaker on its axis, nearfield or gated | `on_axis_speaker` |

- **For room correction use 90°.** Sound arrives from both speakers and from every wall. Pointing up treats them alike.
- **A mix-up looks plausible.** Bass and midrange hardly change, but the treble is off, often by several dB at the top. The EQ then corrects
  an error that only exists in the file.
- **Only have a 0° file?** Point the microphone at one speaker and measure that one alone. For the room, limit the correction to the bass,
  where the two files hardly differ.
- **`--cal-orientation` says which file you have.** Do not change it to silence a warning. If a file names its orientation and you state the
  other one, the script fails.

The repository has a synthetic 90° file to try this with. The script passes it, and fails it if you call it a 0° file. The output is
shortened to three lines:

```sh
python3 examples/measurement-qa/check_sweep_readiness.py \
  --calibration-file examples/measurements/example-usb-mic-90deg.cal --cal-orientation 0deg | grep -E '^  (FAIL|WARN)|^Result'
```

```text
  FAIL    orientation: Orientation is 90deg, expected 0deg
  WARN    orientation: The calibration is for 0deg; the measurement type room_omni expects 90deg.
Result: FAIL
```

For your own microphone, use its real file. For a sweep at the seat:

```sh
python3 examples/measurement-qa/check_sweep_readiness.py --calibration-file /path/to/your-90deg.txt --cal-orientation 90deg
```

The script shows only the name of the file, not its folder. File names of a UMIK-1 often contain the serial number, so remove it before you
post the output.

## Placement and stand

- **Capsule at the listening position, at ear height,** where the middle of your head would be. In a garage without a seat, use the place
  where you stand most, at the height of your ears there.
- **Use a tripod or a microphone stand. Never hold it.** Your body reflects sound, and your hand adds rumble and movement.
- **Put the stand on the floor, not on the workbench.** A bench carries the vibration of a vise, a grinder, a laptop fan or a speaker that
  stands on it. If there is no other way, put a folded towel or a foam pad under the tripod.
- **Keep it off anything that shakes:** the sub, its platform, a shelf with a speaker, the compressor and its hose.
- **Leave space around the capsule.** A bench top, a car or a wall close by reflects into the measurement. Keep a chair back below the
  capsule.
- **Secure the cable.** Tape it to the stand with a loose loop, so that it neither pulls nor taps. A USB extension cable lets the computer
  stay away.
- **Mark the position** of the stand with tape on the floor, and write down the height. You need the same place for the measurement after
  the change.
- **Measure with the garage as you use it:** car in or out, door open or closed. Changing it changes the bass.
- **For room EQ, measure more than one spot**, a few positions around the seat. A correction for one spot can be worse 30 cm away.

If something rattles during the sweep, find it first: the [vibration advisor](../vibration-advisor.md#rattle-sources) lists the usual
sources.

## Noise floor

### Typical garage noise

The noise floor advisor has presets (`noise_presets`). They are **typical estimates, not measurements**. The last columns are for a sweep of
262144 samples (5.46 s at 48 kHz) that reaches 75 dBA at the microphone:

| Preset | Noise | Ambient | Effective SNR, 1 average | 4 averages |
|---|---|---|---|---|
| `idle_garage` | Doors closed, nothing running | 40.5 dBA | 41.9 dB | 47.9 dB |
| `mini_split_hvac` | Mini-split | 48.1 dBA | 34.3 dB | 40.3 dB |
| `box_fan` | Box fan nearby | 59.0 dBA | 23.3 dB, warning | 29.3 dB |
| `open_bay_street` | Bay open to the street | 61.9 dBA | 20.5 dB, warning | 26.5 dB |
| `dust_collector` | Dust collector | 86.7 dBA | Fails: buried in the noise | Fails: buried in the noise |
| `air_compressor` | Piston compressor | 84.6 dBA | Fails: buried in the noise | Fails: buried in the noise |
| `table_saw` | Table saw | 98.4 dBA | Fails: buried in the noise | Fails: buried in the noise |

- **Loud tools end the measurement.** The sweep is below the noise there, and that fails no matter how many averages you take.
- **A real tool or unit can easily be 10 dB louder or quieter** than its preset. Measure your own.

To try your own case, change the preset: `--noise-preset open_bay_street --expected-spl-at-mic-dba 75 --averages 4`.

### Find and reduce it

| Source | Typical sound | Before the sweep |
|---|---|---|
| Mini-split or HVAC | Hum and a broad hiss that changes with the fan speed | Switch it off and wait until the fan and the outdoor unit have stopped |
| Refrigerator or freezer | Hum at the mains frequency and its multiples. **It cycles** | Sweep between two cycles. If you unplug it, set an alarm for plugging it in again |
| Air compressor | Loud, and it **starts by itself** when the pressure falls | Switch it off at the unit, not only at the tool. A leaking hose hisses on |
| Box fan, dust collector, air cleaner | Broad noise, strong in the midrange | Off |
| Street traffic with the bay open | Low rumble with peaks as cars pass | Close the bay. If you listen with it open, wait for a gap or measure at a quiet hour |
| Lamps, chargers, computers | Buzz or a high whine | Off, or further away |
| Wind and rain | Rumble and patter on the door | Another day |

**Switch things off in the breaker panel only if you know what else is on that circuit.**

### Measure it

1. Leave everything as it will be during the sweep. Put a sound level meter at the position of the microphone.
2. Read the **slow, A-weighted** level for about a minute, long enough to catch a refrigerator or a car. Give it to the script as
   `--ambient-dba`.
3. Read the **C-weighted** level too. If dBC is more than **20 dB** above dBA, `evaluate_noise_floor` warns of rumble. A-weighting hides
   bass, so a good value in dBA can still be a bad one at 40 Hz.
4. Play a quiet test sweep and read its level for `--expected-spl-at-mic-dba`. It has to belong to the sweep level that you state.

A phone app gives a rough idea only. Without any meter, start with a preset, and trust the recorded signal-to-noise ratio afterwards. On a
running system, `measure_noise_check` records about 3 seconds from the measurement microphone, without playing anything.

### Why 25 dB matters

The signal-to-noise ratio (SNR) is how far the sweep stands above the noise. Noise adds to the sweep, or takes away from it, depending on
its phase. For a steady noise at exactly that level, the error at one frequency is at most:

| SNR in the band | Error up to |
|---|---|
| 35 dB | +0.2 / -0.2 dB |
| **25 dB** | **+0.5 / -0.5 dB** |
| 15 dB | +1.4 / -1.7 dB |
| 10 dB | +2.4 / -3.3 dB |

**An automatic EQ cannot tell noise from a room mode.** In a band with a low SNR, it chases the noise: the hum of a compressor looks like a
resonance and gets a cut that nobody needs, and the next measurement asks for a different one. Noise also fills dips, so they look shallower
than they are.

There are two different judgements, and two different numbers:

| | Before: `sweep_advisor` | After: `measurement_qa` |
|---|---|---|
| Number | Effective SNR, calculated from dBA, length and averages | Recorded SNR: input peak minus noise floor, in dBFS, or a ratio per band |
| Good | **35 dB**, the target (`TARGET_SNR_DB`) | 25 dB or more |
| Passes, with advice to improve | 25 to below 35 dB | |
| Warning | Below **25 dB** (`MIN_SNR_DB`) | Below **25 dB** (`SNR_DB`) |
| Failure | The sweep is not above the ambient noise | Below **15 dB** |

Do not compare the two directly. The first is a cautious index for planning, the second a rough value from one recording. **Neither
broadband figure shows a single bad band.** Give `measurement_qa` the [ratio per band](../measurement-qa.md#bands) if you have it, because
in a garage the bass is usually the worst.

The `measure_sweep` tool has limits of its own: `target_snr_db` 35 and `min_snr_db` **20** by default. So it asks for a new sweep only if
the median of the octave bands is below 20 dB, where this page already warns below 25 dB. You can raise `min_snr_db` to 25 in its
[configuration](../ops-mcp-measurement.md#configuration).

## Sweep level, length and averages

### Level

| Mode | Hard ceiling | For |
|---|---|---|
| `measurement` | **-12 dBFS** | Sweeps that measure the response |
| `identify` | **-20 dBFS** | Finding out which speaker is on which output |

Exactly at the ceiling passes, and 0.001 dB above fails. A better SNR does not make up for it. Your own configuration can set lower limits,
never higher ones: the `measure_sweep` tool stops at -18 dBFS [by default](../ops-mcp-measurement.md#safety-code-enforced). With that
default, it refuses the -15 dBFS of the XLR preset below.

### Length and averages

**Get SNR with time, not with level.** The sweep advisor calculates, with `T` in seconds:

```text
T               = samples / sample rate
base SNR        = expected level at the microphone - ambient noise      both in dBA
processing gain = 10 * log10(T) + 10 * log10(averages)                  in dB
effective SNR   = base SNR + processing gain
```

**Twice the length or twice the averages give 3 dB.** Going from -20 to -12 dBFS would give 8 dB, and so does 6.3 times the time, without
any risk for a tweeter. At 48 kHz:

| Samples | Seconds | 1 average | 2 averages | 4 averages | 8 averages |
|---|---|---|---|---|---|
| 131072 | 2.73 | 4.4 dB | 7.4 dB | 10.4 dB | 13.4 dB |
| **262144** | **5.46** | **7.4 dB** | 10.4 dB | 13.4 dB | 16.4 dB |
| 524288 | 10.92 | 10.4 dB | 13.4 dB | 16.4 dB | 19.4 dB |
| 1048576 | 21.85 | 13.4 dB | 16.4 dB | 19.4 dB | 22.4 dB |

- **The formula is for steady, random noise.** Neither length nor averages remove a hum, a passing car, a dropped wrench or a rattle.
- **Averages count only if the recordings are averaged in sync**, sample by sample, before the analysis. Some measurement programs do that.
  **`measure_average` does not:** it averages the finished responses, usually from several positions. That evens out the positions but does
  not lower the noise. For such sweeps, leave `--averages` at 1.
- **`measure_sweep` has a limit on length too:** 6 seconds by default, at most 10, or 20 if you raise the limit. If the script suggests more
  than your tool can do, reduce the noise instead.
- **Very long sweeps need one clock.** With two clocks that differ by 50 ppm, the drift is 0.27 ms after 5.46 s, but 2.18 ms after 43.69 s.
- **A sub gets a shorter range**, such as `--start-hz 20 --stop-hz 200`. The advisor does not take the range into account for the SNR.

## Check the captured sweep

After a quiet test sweep, look at the recording and give the script what you see. `audit_sweep_quality` judges it:

| Option | Good | Warning | Failure |
|---|---|---|---|
| `--peak-input-dbfs`, too high | Below -3 dBFS | From -3 dBFS | From **-0.5 dBFS: clipped or about to clip** |
| `--peak-input-dbfs`, too low | -35 dBFS or more | Below -35 dBFS | Below -45 dBFS |
| `--recorded-noise-floor-dbfs`, as SNR | 25 dB or more | Below 25 dB | Below 15 dB |
| `--loopback-drift-ms`, either way | Up to 0.5 ms | Above 0.5 ms | Above 2 ms |
| `--timing-jitter-ms`, either way | Up to 0.5 ms | Above 0.5 ms | Above 2 ms |
| `--thd-pct` | Up to 2 % | Above 2 % | Above 5 % |

The sweep level itself is judged once more, against -12 dBFS. All these options need the peak. Read the noise floor from a silent part of
the **same** recording, with the same gain. What you do not give is `SKIPPED`, which does **not** mean passed.

**Clipping.** A clipped sweep cannot be repaired. The missing peaks turn into distortion that lands all over the response. Lower the
microphone gain, not the recording afterwards, and sweep again. A flat top in the waveform is clipping too, even if its peak is at -6 dBFS:
then something before the converter is overloaded.

**Dropouts and timing.** A lost buffer shifts everything after it: 1024 samples at 48 kHz are 21.3 ms. In the response this looks like
ripple or a second impulse. A **loopback** makes it visible: connect a spare output of the interface to a spare line input, record it along
with the microphone, and compare:

- **Drift** is how much the delay changes from the start to the end. A steady drift means two clocks, a jump means a dropout.
- **Jitter** is how much the arrival varies between repeated sweeps.
- At 48 kHz, the warning at 0.5 ms is 24 samples, and the failure at 2 ms is 96.

**A USB microphone has no loopback input and runs on its own clock.** Its levels are fine for EQ. Do not set delays or judge phase from it.

This is a clean recording with some drift, from an XLR microphone. The output is shortened: `...` marks left out lines, and blank lines are
left out too:

```sh
python3 examples/measurement-qa/check_sweep_readiness.py --mic xlr \
  --peak-input-dbfs -14 --recorded-noise-floor-dbfs -58 --loopback-drift-ms 0.8; echo $?
```

```text
Sweep readiness check
Preset: quiet-garage-umik1 (USB microphone of the UMIK-1 kind, pointed at the ceiling with its 90deg file, doors closed)
Changed: --loopback-drift-ms, --mic, --peak-input-dbfs, --recorded-noise-floor-dbfs
Overall: WARN
...
  Effective SNR   44.89 dB with a processing gain of +7.4 dB (warning below 25, target 35)
  Recorded SNR    44 dB
...
[WARN] Captured sweep (measurement_qa)
  PASS    playback_level: Playback level is -18.0 dBFS, the ceiling is -12 dBFS
  PASS    input_overload: Input peak is -14 dBFS
  PASS    input_level: Input peak is -14 dBFS
  PASS    snr_broadband: Signal-to-noise ratio is 44 dB (broadband)
  WARN    loopback_drift: Loopback drift is 0.8 ms
  SKIPPED timing_jitter: Timing jitter was not given
  SKIPPED thd: Distortion was not given
...
Warnings:
  - Loopback drift is 0.8 ms
Recommendations:
...
  - Use a loopback reference and one clock for playback and capture
...
Result: WARN
0
```

### Repeat it and compare

One good sweep can still be a lucky one. Take **three or more without moving anything**, and let `audit_measurement_session` compare them.
It takes 2 to 16 sweeps and warns if they are more than 1.5 dB apart, and fails above 3 dB. For a gated measurement of one speaker,
`plan_reflection_gate` tells from which frequency it is valid. Run this from the root of the checkout:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from pathlib import Path
from garage_audio import measurement_qa, sweep_advisor

text = Path('examples/measurements/example-usb-mic-90deg.cal').read_text(encoding='utf-8')
calibration = measurement_qa.audit_calibration_file(text, expected_orientation='90deg')

def sweep(peak, bass, mid):
    return {'playback_level_dbfs': -18, 'peak_input_dbfs': peak, 'noise_floor_dbfs': -58,
            'bands': {'bass': {'signal_db': bass, 'noise_db': 45}, 'mid': {'signal_db': mid, 'noise_db': 34}}}

good = [sweep(-14.0, 74.0, 72.0), sweep(-14.1, 74.3, 72.1), sweep(-13.9, 73.8, 71.9)]
moved = [*good[:2], sweep(-13.0, 78.0, 72.2)]
for name, sweeps in (('good', good), ('moved', moved)):
    report = measurement_qa.audit_measurement_session(sweeps, calibration_report=calibration)
    print(name, report['verdict'], 'ready for PEQ:', report['ready_for_peq'])
    for problem in report['violations']:
        print('-', problem)

gate = sweep_advisor.plan_reflection_gate({
    'mic_distance_m': 1, 'speaker_height_m': 1.2, 'mic_height_m': 1.2, 'ceiling_height_m': 2.7,
    'nearest_side_wall_m': 1.5, 'driver_diameter_mm': 165})
print('gate:', gate['status'], gate['first_reflection_surface'], gate['t_gate_ms'], 'ms, valid from', gate['f_min_gated_hz'], 'Hz')
EOF
```

```text
good pass ready for PEQ: True
moved fail ready for PEQ: False
- Sweeps are up to 4 dB apart, with a standard deviation of 2.22785 dB (bass)
- Sweep 3: +3.7 dB from the median of the session (bass)
gate: pass floor 4.664723 ms, valid from 214.375 Hz
```

**`ready_for_peq` tolerates warnings.** It is `True` for an SNR between 15 and 25 dB, too. For an automatic EQ, ask for more: no SNR warning
in any band that you want to correct. A room EQ for the seat uses **ungated** sweeps.

## Run the checker

Run every command from the root of the checkout. `echo $?` prints the exit status as the last line.

| Preset | What it shows | Verdict |
|---|---|---|
| `quiet-garage-umik1` (default) | USB microphone, 90° file, pointed up, doors closed | `PASS` |
| `xlr-interface-workshop` | XLR microphone whose 0° file does not suit a room measurement | `WARN` |
| `noisy-hvac-sweep` | A short, quiet sweep while the mini-split runs | `WARN` |
| `clipped-unsafe-sweep` | -6 dBFS and a clipped recording, on purpose | `FAIL` |

A value you do not give comes from the preset. `--help` lists every option, and `--list-presets` the presets.

| Exit | Status | Meaning |
|---|---|---|
| 0 | `PASS` | No advisor found a problem |
| 0 | `WARN` | It can work, but read every warning first |
| 1 | `FAIL` | Do not play this sweep, or do not use this recording |
| 2 | Refused | An option or a value is invalid. Nothing was judged |

**A `WARN` exits with 0 too.** A script that only looks at the exit status does not see it. Read `status` from `--json` instead.

### Quiet garage: PASS

```sh
python3 examples/measurement-qa/check_sweep_readiness.py; echo $?
```

```text
Sweep readiness check
Preset: quiet-garage-umik1 (USB microphone of the UMIK-1 kind, pointed at the ceiling with its 90deg file, doors closed)

Overall: PASS

Key figures:
  Sweep level     -18.0 dBFS; ceiling -12 dBFS for the mode measurement; margin 6 dB
  Sweep           20 to 20000 Hz, 262144 samples at 48000 Hz (5.46 s), averages: 1
  Microphone      usb, for room_omni; calibration: made-up example, 90deg
  Ambient noise   40.5 dBA (preset idle_garage, NC-34)
  Expected level  78 dBA at the microphone
  Base SNR        37.52 dB
  Effective SNR   44.89 dB with a processing gain of +7.4 dB (warning below 25, target 35)

[PASS] Sweep level and signal-to-noise ratio (sweep_advisor)
  PASS    level_ceiling: The sweep level of -18.0 dBFS is within the hard ceiling of -12 dBFS for the mode measurement.
  PASS    ambient_noise: The sweep is 37.5 dB above the ambient noise at the microphone.
  PASS    effective_snr: The effective SNR is 44.9 dB.

[PASS] Microphone calibration
  PASS    sens_factor: Sens Factor is -1.4 dB
  PASS    orientation: Orientation is 90deg, expected 90deg
  PASS    row_format: Every row is numeric
  PASS    row_count: 31 calibration points
  PASS    coverage_low: Lowest frequency is 20 Hz
  PASS    coverage_high: Highest frequency is 20000 Hz
  PASS    monotonic: Frequencies rise strictly
  PASS    offset_bounds: Largest offset is 2.5 dB
  PASS    offset_steps: Largest step between neighbouring points is 0.92 dB
  PASS    format: All 31 points are pairs of numbers.
  PASS    frequencies: The frequencies rise strictly and are in range.
  PASS    corrections: No correction is beyond 20 dB.
  PASS    coverage: The calibration covers 20 to 20000 Hz.
  PASS    orientation: The calibration is for 90deg; the measurement type room_omni expects 90deg.
  SKIPPED spl_offset: No offset of an SPL calibrator is given.

[PASS] Background noise (noise_floor_advisor)
  PASS    tool_noise: The noise is below 80 dBA.
  PASS    niosh_dose: The session uses 0.0 % of the daily noise dose of NIOSH.
  PASS    combined_level: Noise and music together are 78.0 dBA.
  PASS    noise_criterion: The background is NC-34; the 1000 Hz band governs.
  PASS    rumble: C minus A is 12.1 dB: no strong rumble.
  PASS    dynamic_range: 44.5 dB are left between the noise and the ceiling of 85 dBA.
  PASS    masking: The music stands clear of the noise.

[SKIPPED] Captured sweep (measurement_qa)
  SKIPPED captured_sweep: There is no captured sweep. After a test sweep, give --peak-input-dbfs and --recorded-noise-floor-dbfs.

[PASS] Audit of the advisor results
  PASS    sweep_plan: The result agrees with its inputs.
  PASS    noise_floor: The result agrees with its inputs.
  PASS    mic_calibration: The result agrees with its inputs.

Options for the target SNR of 35 dB:
  - not needed

Violations:
  - none

Warnings:
  - none

Recommendations:
  - Measure the noise with a sound level meter: the preset is a typical estimate.

Notes:
  - The calibration is made up, to show the check. It is not the one of your microphone: give that with --calibration-file.
  - Ceilings are not targets. Start quietly, and stop at once if a driver sounds distressed.

Result: PASS
0
```

37.5 dB above the noise and 7.4 dB of processing gain are more than enough, so there is no reason to play louder. Two lines still need your
attention: the noise is an estimate, and **the calibration is made up**. The captured sweep is `SKIPPED`, because nothing has been recorded
yet.

### XLR in the workshop: WARN

In the shortened outputs from here on, `...` marks left out lines, and blank lines are left out too.

```sh
python3 examples/measurement-qa/check_sweep_readiness.py --preset xlr-interface-workshop; echo $?
```

```text
Sweep readiness check
Preset: xlr-interface-workshop (XLR microphone of the ECM8000 kind on an audio interface; its generic 0deg file does not suit the measurement of a whole room)
Overall: WARN
...
  Sweep level     -15.0 dBFS; ceiling -12 dBFS for the mode measurement; margin 3 dB
...
  Microphone      xlr, for room_omni; calibration: made-up example, 0deg
...
  Effective SNR   40.38 dB with a processing gain of +10.4 dB (warning below 25, target 35)
[PASS] Sweep level and signal-to-noise ratio (sweep_advisor)
...
[WARN] Microphone calibration
  SKIPPED sens_factor: There is no Sens Factor header
  PASS    orientation: Orientation is 0deg, expected 0deg
...
  WARN    orientation: The calibration is for 0deg; the measurement type room_omni expects 90deg.
...
[PASS] Background noise (noise_floor_advisor)
...
[SKIPPED] Captured sweep (measurement_qa)
...
[PASS] Audit of the advisor results
...
Warnings:
  - The calibration is for 0deg; the measurement type room_omni expects 90deg.
Recommendations:
  - Use the 90deg calibration file and point the microphone accordingly.
...
Result: WARN
0
```

There are two checks called `orientation`. The first says that the file is what you stated. The second says that it is the wrong one for a
room. Level and noise are fine. To repair it, use a 90° file and point the microphone up, or measure one speaker on its axis with
`--measurement-type on_axis_speaker`. Both pass.

### Sweep over the mini-split: WARN

```sh
python3 examples/measurement-qa/check_sweep_readiness.py --preset noisy-hvac-sweep; echo $?
```

```text
Sweep readiness check
Preset: noisy-hvac-sweep (a short, quiet sweep while the mini-split air conditioner is running)
Overall: WARN
...
  Sweep level     -20.0 dBFS; ceiling -12 dBFS for the mode measurement; margin 8 dB
  Sweep           20 to 20000 Hz, 131072 samples at 48000 Hz (2.73 s), averages: 1
...
  Ambient noise   48.1 dBA (preset mini_split_hvac, NC-40)
  Expected level  68 dBA at the microphone
  Base SNR        19.93 dB
  Effective SNR   24.29 dB with a processing gain of +4.4 dB (warning below 25, target 35)
[WARN] Sweep level and signal-to-noise ratio (sweep_advisor)
...
  WARN    effective_snr: The effective SNR is 24.3 dB; at least 35 dB is recommended.
[PASS] Microphone calibration
...
[WARN] Background noise (noise_floor_advisor)
...
  WARN    masking: The noise is less than 10 dB below the listening level or above it at 63 Hz and masks the music there.
[SKIPPED] Captured sweep (measurement_qa)
...
[PASS] Audit of the advisor results
...
Options for the target SNR of 35 dB:
  - longer sweep: 2097152 samples, averages: 1, 43.7 s in total, effective SNR 36.34 dB
  - more averages: 131072 samples, averages: 12, 32.8 s in total, effective SNR 35.09 dB
...
Warnings:
  - The effective SNR is 24.3 dB; at least 35 dB is recommended.
  - The noise is less than 10 dB below the listening level or above it at 63 Hz and masks the music there.
Recommendations:
  - At the same level, use a sweep of 2097152 samples with 1 average for an effective SNR of 36.3 dB.
  - At the same level, use a sweep of 131072 samples with 12 averages for an effective SNR of 35.0 dB.
  - Reduce the noise: switch off fans and tools that are not needed, or close the bay door. Otherwise accept the masking; do not play louder.
...
Result: WARN
0
```

The effective SNR misses 25 dB by 0.7 dB. The hum also masks the lowest bass, which is exactly where a room EQ works. **Switch the
mini-split off first.**

If it has to run, take more time. This is the longer sweep that the script suggests:

```sh
python3 examples/measurement-qa/check_sweep_readiness.py --preset noisy-hvac-sweep --sweep-length-samples 2097152; echo $?
```

```text
Sweep readiness check
Preset: noisy-hvac-sweep (a short, quiet sweep while the mini-split air conditioner is running)
Changed: --sweep-length-samples
Overall: WARN
...
  Sweep level     -20.0 dBFS; ceiling -12 dBFS for the mode measurement; margin 8 dB
  Sweep           20 to 20000 Hz, 2097152 samples at 48000 Hz (43.69 s), averages: 1
...
  Base SNR        19.93 dB
  Effective SNR   36.34 dB with a processing gain of +16.4 dB (warning below 25, target 35)
[PASS] Sweep level and signal-to-noise ratio (sweep_advisor)
...
  PASS    effective_snr: The effective SNR is 36.3 dB.
[PASS] Microphone calibration
...
[WARN] Background noise (noise_floor_advisor)
...
  WARN    masking: The noise is less than 10 dB below the listening level or above it at 63 Hz and masks the music there.
[SKIPPED] Captured sweep (measurement_qa)
...
[PASS] Audit of the advisor results
...
Options for the target SNR of 35 dB:
  - not needed
...
  - Reduce the noise: switch off fans and tools that are not needed, or close the bay door. Otherwise accept the masking; do not play louder.
...
Result: WARN
0
```

At the same -20 dBFS, the SNR rises from 24.29 to 36.34 dB, above the target. **The result is still `WARN`:** the noise at 63 Hz has not
gone away. This sweep lasts 43.7 seconds, more than `measure_sweep` allows. With `--averages 4` instead, the effective SNR is 30.32 dB:
enough for no SNR warning, but below the target.

### Too loud and clipped: FAIL

```sh
python3 examples/measurement-qa/check_sweep_readiness.py --preset clipped-unsafe-sweep; echo $?
```

```text
Sweep readiness check
Preset: clipped-unsafe-sweep (a sweep above the ceiling whose recording clipped: a deliberate FAIL)

Overall: FAIL

Key figures:
  Sweep level     -6.0 dBFS; ceiling -12 dBFS for the mode measurement; margin -6 dB
  Sweep           20 to 20000 Hz, 262144 samples at 48000 Hz (5.46 s), averages: 1
  Microphone      xlr, for on_axis_speaker; calibration: made-up example, 0deg
  Ambient noise   48.0 dBA (as given)
  Expected level  92 dBA at the microphone
  Base SNR        44.00 dB
  Effective SNR   51.37 dB with a processing gain of +7.4 dB (warning below 25, target 35)
  At the ceiling  45.37 dB effective SNR
  Recorded SNR    52 dB

[FAIL] Sweep level and signal-to-noise ratio (sweep_advisor)
  FAIL    level_ceiling: The sweep level of -6.0 dBFS is above the hard ceiling of -12 dBFS for the mode measurement.
  PASS    ambient_noise: The sweep is 38.0 dB above the ambient noise at the microphone once lowered to -12 dBFS.
  PASS    effective_snr: The effective SNR is 45.4 dB once lowered to -12 dBFS.

[PASS] Microphone calibration
  SKIPPED sens_factor: There is no Sens Factor header
  PASS    orientation: Orientation is 0deg, expected 0deg
  PASS    row_format: Every row is numeric
  PASS    row_count: 31 calibration points
  PASS    coverage_low: Lowest frequency is 20 Hz
  PASS    coverage_high: Highest frequency is 20000 Hz
  PASS    monotonic: Frequencies rise strictly
  PASS    offset_bounds: Largest offset is 1 dB
  PASS    offset_steps: Largest step between neighbouring points is 0.37 dB
  PASS    format: All 31 points are pairs of numbers.
  PASS    frequencies: The frequencies rise strictly and are in range.
  PASS    corrections: No correction is beyond 20 dB.
  PASS    coverage: The calibration covers 20 to 20000 Hz.
  PASS    orientation: The calibration is for 0deg; the measurement type on_axis_speaker expects 0deg.
  SKIPPED spl_offset: No offset of an SPL calibrator is given.

[WARN] Background noise (noise_floor_advisor)
  PASS    tool_noise: The noise is below 80 dBA.
  PASS    niosh_dose: The session uses 0.1 % of the daily noise dose of NIOSH.
  WARN    combined_level: Noise and music together are 92.0 dBA, at or above the limit of 85 dBA that NIOSH recommends for 8 hours.
  SKIPPED noise_criterion: An NC rating needs the octave bands.
  SKIPPED rumble: The C minus A index needs ambient_dbc or the octave bands.
  PASS    dynamic_range: 37.0 dB are left between the noise and the ceiling of 85 dBA.
  PASS    masking: The music stands clear of the noise.

[FAIL] Captured sweep (measurement_qa)
  FAIL    playback_level: Playback level is -6.0 dBFS, the ceiling is -12 dBFS
  FAIL    input_overload: Input peak is 0 dBFS: clipped or about to clip
  PASS    input_level: Input peak is 0 dBFS
  PASS    snr_broadband: Signal-to-noise ratio is 52 dB (broadband)
  SKIPPED loopback_drift: Loopback drift was not given
  SKIPPED timing_jitter: Timing jitter was not given
  SKIPPED thd: Distortion was not given

[PASS] Audit of the advisor results
  PASS    sweep_plan: The result agrees with its inputs.
  PASS    noise_floor: The result agrees with its inputs.
  PASS    mic_calibration: The result agrees with its inputs.

Options for the target SNR of 35 dB:
  - not needed

Violations:
  - The sweep level of -6.0 dBFS is above the hard ceiling of -12 dBFS for the mode measurement.
  - Playback level is -6.0 dBFS, the ceiling is -12 dBFS
  - Input peak is 0 dBFS: clipped or about to clip

Warnings:
  - Noise and music together are 92.0 dBA, at or above the limit of 85 dBA that NIOSH recommends for 8 hours.

Recommendations:
  - Lower the sweep to -12 dBFS or less. No setting or approval lifts this ceiling.
  - Lower the playback by at least 7.1 dB.
  - Reducing the dynamic range with a limiter that only lowers peaks also helps.
  - Wear hearing protection for as long as it is this loud.
  - Keep sweep playback level at or below -12 dBFS
  - Lower mic preamp gain

Notes:
  - The calibration is made up, to show the check. It is not the one of your microphone: give that with --calibration-file.
  - Ceilings are not targets. Start quietly, and stop at once if a driver sounds distressed.

Result: FAIL
1
```

- **The SNR is excellent, and it does not matter.** 52 dB of a clipped recording are worthless, and no SNR excuses -6 dBFS.
- **There are two separate mistakes.** The playback is too loud for the speakers, and the gain is too high for the input. Fixing only one of
  them is still a `FAIL`.
- `--preset clipped-unsafe-sweep --sweep-level-dbfs -18 --peak-input-dbfs -14` repairs both and passes.
- `Lower the playback by at least 7.1 dB` comes from the 85 dBA ceiling of the noise floor advisor. It is a second reason to go down, and
  does not replace the ceiling.

### Identify mode above -20 dBFS: FAIL

-18 dBFS is fine for a measurement, but too loud to identify a speaker. At that point you do not know yet whether a tweeter is on the
output:

```sh
python3 examples/measurement-qa/check_sweep_readiness.py --mode identify --sweep-level-dbfs -18; echo $?
```

```text
Sweep readiness check
Preset: quiet-garage-umik1 (USB microphone of the UMIK-1 kind, pointed at the ceiling with its 90deg file, doors closed)
Changed: --mode, --sweep-level-dbfs
Overall: FAIL
...
  Sweep level     -18.0 dBFS; ceiling -20 dBFS for the mode identify; margin -2 dB
...
[FAIL] Sweep level and signal-to-noise ratio (sweep_advisor)
  FAIL    level_ceiling: The sweep level of -18.0 dBFS is above the hard ceiling of -20 dBFS for the mode identify.
...
[PASS] Microphone calibration
...
[PASS] Background noise (noise_floor_advisor)
...
[SKIPPED] Captured sweep (measurement_qa)
...
[PASS] Audit of the advisor results
...
Violations:
  - The sweep level of -18.0 dBFS is above the hard ceiling of -20 dBFS for the mode identify.
...
Recommendations:
  - Lower the sweep to -20 dBFS or less. No setting or approval lifts this ceiling.
...
Result: FAIL
1
```

`--mode identify --sweep-level-dbfs -20` passes.

### JSON

`--json` prints the whole report. This excerpt ends after the inputs of the preset, and `...` stands for the rest:

```sh
python3 examples/measurement-qa/check_sweep_readiness.py --json
```

```text
{
  "schema_version": 1,
  "applied": false,
  "live_sound_changed": false,
  "preset": "quiet-garage-umik1",
  "about": "USB microphone of the UMIK-1 kind, pointed at the ceiling with its 90deg file, doors closed",
  "status": "PASS",
  "exit_code": 0,
  "section_status": {
    "sweep_plan": "PASS",
    "calibration": "PASS",
    "noise_floor": "PASS",
    "captured_sweep": "SKIPPED",
    "advisor_audit": "PASS"
  },
  "overrides": [],
  "inputs": {
    "ambient_dba": null,
    "noise_preset": "idle_garage",
    "calibration_file": null,
    "peak_input_dbfs": null,
    "recorded_noise_floor_dbfs": null,
    "loopback_drift_ms": null,
    "timing_jitter_ms": null,
    "thd_pct": null,
    "mode": "measurement",
    "sample_rate": 48000,
    "sweep_length_samples": 262144,
    "averages": 1,
    "start_hz": 20.0,
    "stop_hz": 20000.0,
    "mic": "usb",
    "cal_orientation": "90deg",
    "measurement_type": "room_omni",
    "sweep_level_dbfs": -18.0,
    "expected_spl_at_mic_dba": 78.0,
    "no_calibration": false
  },
  ...
```

| Field | Use |
|---|---|
| `status`, `exit_code` | The verdict |
| `section_status` | The verdict of each part |
| `figures` | The SNR, the margin to the ceiling and `options_for_target_snr` |
| `checks`, `violations`, `warnings`, `recommendations` | What was found, and what to do |
| `advisors`, `audits` | The complete reports of the modules |

`audits` holds the results of `audit_sweep_plan` and `audit_noise_plan`. Their `ok` means that a report agrees with its inputs, **not that
the plan is safe**. Use `status` for that.

### Invalid value: exit status 2

```sh
python3 examples/measurement-qa/check_sweep_readiness.py --sweep-level-dbfs nan; echo $?
```

```text
error: argument --sweep-level-dbfs: must be a finite number, not 'nan'
2
```

An invalid value gives one line that starts with `error:`. It goes to stderr, and stdout stays empty apart from the `2` of `echo`. A level
such as -6 dBFS is valid input: it is judged, and fails with 1.

## Troubleshoot a bad capture

**Change one thing at a time, and sweep again.** Never repair a bad capture with EQ.

| What you see | Likely cause | Do this |
|---|---|---|
| Peak at -0.5 dBFS or above, or flat tops | Input overloaded | Lower the microphone gain, or the sweep |
| Peak below -35 dBFS | Gain too low, or the wrong input | Check the input, raise the **gain**, or move closer. Not above the sweep ceiling |
| Digital silence | Microphone muted, wrong device or channel, or no phantom power | Check the device and channel, then 48 V |
| SNR below 25 dB in every band | Noise, or a sweep that is too quiet or too short | Switch off the sources, close the bay, sweep longer |
| Low SNR only in the bass | HVAC, traffic, or a stand that picks up vibration | Compare dBC with dBA, move the stand off the bench |
| Narrow peaks at 50 or 60 Hz and multiples | Mains hum from a refrigerator, a compressor or a ground loop | Record without a sweep. If the peaks stay, they are not the room |
| The same, but only while the interface is connected to the amplifier | Ground loop | See [hum](sound-troubleshooting.md#hum) |
| Clicks, ripple, or a second impulse | Dropout | Close other programs, use a larger buffer and a direct USB port without a hub |
| Drift that grows steadily | Two clocks | One interface for playback and recording, or a shorter sweep |
| Distortion above 2 % | Driver, amplifier or input overloaded, or a rattle | Lower the sweep, then look for the rattle |
| Treble too bright or too dull | Wrong calibration file, or the microphone points the wrong way | Compare the file, the serial number and the direction |
| Sweeps differ by more than 1.5 dB | Microphone, door, car or gain changed, or a noise came and went | Repeat without touching anything |
| A deep, narrow dip that stays | A cancellation in the room, not a bad capture | Move the speaker or the seat. [Never boost it](measurement-walkthrough.md#why-the-dips-stay) |

For the messages of the `measure_*` tools, see [poor sweeps](sound-troubleshooting.md#poor-sweeps).

## Before you build an EQ

1. The calibration file is for **this** serial number, and the microphone points the way the file expects.
2. The microphone is on a stand on the floor, at ear height, and its position is marked.
3. Compressor, refrigerator, HVAC and fans are quiet, and the bay is as you listen.
4. The sweep is at or below **-12 dBFS**, and everybody nearby is warned.
5. The script passes with **your** file, your noise and your levels, or you have understood every warning.
6. The recorded peak is between -35 and -3 dBFS, and the SNR is at least 25 dB in every band you want to correct.
7. Three sweeps agree within 1.5 dB.
8. You have saved the state before the change, to compare it afterwards.

## What this does not check

- **The real level.** The script believes the numbers you type in. It cannot see the amplifier, and it does not know what your drivers can
  take.
- **The recording.** It reads no audio file. Clipping, drift and noise are only judged from your values.
- **The bass.** The plan uses one broadband figure in dBA. The real SNR below 100 Hz can be much worse.
- **The microphone.** A plausible file can belong to another unit, and a damaged capsule passes every check on paper.
- **The room.** Reflections, modes and the choice of positions are not part of it. See [room acoustics](../room-acoustics.md).
- **Absolute loudness.** Without a calibrator, a level in dB SPL from a microphone is an estimate. Never use it to decide what is safe for
  your ears.

**A `PASS` means that the numbers fit, not that the sweep is safe at any volume setting.**

## Run the tests

```sh
python3 -m unittest examples/measurement-qa/test_sweep_readiness.py -v
```

There are 76 tests. They need no audio device and no network. The last lines, where the time varies:

```text
Ran 76 tests in 3.675s

OK
```

## Where next

- [UMIK-1 checklist](../../examples/hardware-profiles/umik1-calibration-checklist.md): to print and tick off before a session
- [Measurement walkthrough](measurement-walkthrough.md): from the calibration file to a checked correction, with example data
- [DAC and microphone compatibility](dac-and-mic-compatibility.md#measurement-microphones): what to connect, and what to ask an agent
- [Measurement QA](../measurement-qa.md), [sweep advisor](../sweep-advisor.md) and [noise floor advisor](../noise-floor-advisor.md): every
  limit and field
- [Room measurement](../ops-mcp-measurement.md): the tools that really play and record
- [Measure, improve, verify](measure-improve-verify.md): what to do with a good measurement
