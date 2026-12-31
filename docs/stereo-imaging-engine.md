# Stereo imaging engine

A singer who should stand between the speakers sits in the left one instead, or sounds hollow and comes from nowhere. In a garage that is
normal: the bench is off to one side, one speaker is in a corner and the other beside the bay door, and a cable is quickly swapped. This engine
calculates **what pulls the image off the centre, by how much, and which cuts and delay bring it back**. It prints the correction as a
CamillaDSP 4.1 configuration that never boosts. The code is in `garage_audio/stereo_imaging_engine.py` (standard library only).

It is read-only: it plays nothing, opens no audio device, does not use the network and applies nothing. The only file it reads is the one you name
with `--input`. Every report is marked `"applied": false` and `"live_sound_changed": false`.

## Try it in 30 seconds

No microphone and no installation: run these from the root of the checkout, with Python 3.13 or later.

```sh
# 1. What is wrong with a bench that is much closer to the left speaker?
python3 -m garage_audio.stereo_imaging_engine analyze --preset off_center_workbench_itd_warn
# 2. What would fix it?
python3 -m garage_audio.stereo_imaging_engine recenter --preset off_center_workbench_itd_warn
# 3. Print it as a CamillaDSP configuration. Nothing is loaded.
python3 -m garage_audio.stereo_imaging_engine emit-yaml --preset off_center_workbench_itd_warn
```

**Then try your own pair.** Measure both speakers from your seat, put about ten points of each into a file as in [your own speakers](#your-own-speakers), and
compare the result with what you hear.

## When to use it

| Where | What you hear | What it finds | Preset |
|---|---|---|---|
| **A workbench off to one side** | Everything comes from the near speaker | 1.87 ms and 2.3 dB toward the left: delay and turn down the left | `off_center_workbench_itd_warn` |
| **One speaker in a corner, one beside the open bay** | Bass on one side, voices still centred | Up to 5.9 dB more bass on the left: cuts below 250 Hz, no trim | `corner_vs_open_bay_ild_warn` |
| **Swapped + and - on one speaker** | Thin bass, voices from nowhere | r_LR of -1.00: check the wires first | `inverted_polarity_right_fail` |
| **One speaker 1 m further away** | The far speaker seems to be off | 3 ms, far past the 1 ms where the image collapses, although both are equally loud | `haas_collapse_3ms_warn` |
| **A 2.1 system that was corrected before** | Whether it is still right | Delay, trim and cut of the right main hold: `PASS` | `balanced_garage_2_1_recentered` |

- **Open and closed bay door are two rooms.** The door changes the bass of the speaker beside it. Measure and solve both, and do not use the cuts of one for the other.
- **In a 2.1 system, only the mains are judged.** A delay on one main also moves it against the subwoofer. Check the crossover again afterwards with the
  [phase advisor](phase-advisor.md).
- **One seat wins.** What centres the image at the bench moves it away from the centre everywhere else.

To plan positions before you own a measurement, start with the [imaging advisor](imaging-advisor.md) and the
[placement guide](guides/speaker-placement-and-imaging-guide.md). To measure, see the [measurement walkthrough](guides/measurement-walkthrough.md).

## Real outputs

The outputs in this section are complete and unchanged, with the exit status as the last line. The test suite runs every command again and compares.

### All presets

```sh
python3 -m garage_audio.stereo_imaging_engine presets; echo "exit $?"
```

```text
Presets:
  PASS  symmetric_studio_clean           equilateral triangle with a matched pair
  WARN  off_center_workbench_itd_warn    listener at the bench, much closer to the left speaker
  WARN  corner_vs_open_bay_ild_warn      left speaker in a corner, right one beside the open bay
  FAIL  inverted_polarity_right_fail     right speaker with swapped + and -
  WARN  haas_collapse_3ms_warn           right speaker about 1 m further away
  FAIL  excessive_delay_fail             second speaker 8 m further away, at the open door
  FAIL  positive_trim_boost_fail         attempt to boost the quieter speaker
  PASS  balanced_garage_2_1_recentered   mains above a subwoofer, right one closer, louder and near a wall, already corrected
exit 0
```

### An off-center workbench: WARN

```sh
python3 -m garage_audio.stereo_imaging_engine analyze --preset off_center_workbench_itd_warn; echo "exit $?"
```

```text
Stereo imaging: WARN (off_center_workbench_itd_warn)
  Arrival         left 3.154 ms, right 5.024 ms, without delay settings
  ITD             +1.871 ms, +89.8 samples (+ is left first)
  ILD             broadband +2.30 dB, voices +2.30 dB (+ is left louder)
  Voices          |ILD| 2.30 dB mean, 2.30 dB max
  63 to 250 Hz    |ILD| 2.30 dB mean, 2.30 dB max
  r_LR aligned    broadband +1.00, bass +1.00, voices +1.00, treble +1.00
  r_LR raw        broadband -0.02
  Phantom centre  38.1 deg toward left, of 38.1 deg
  Hz        left dB  right dB    ILD dB
  63          85.27     82.97     +2.30
  80          85.86     83.56     +2.30
  100         86.12     83.82     +2.30
  125         86.23     83.93     +2.30
  160         86.27     83.97     +2.30
  200         86.29     83.99     +2.30
  250         86.30     84.00     +2.30
  315         86.30     84.00     +2.30
  400         86.30     84.00     +2.30
  500         86.30     84.00     +2.30
  630         86.30     84.00     +2.30
  800         86.30     84.00     +2.30
  1000        86.30     84.00     +2.30
  1250        86.30     84.00     +2.30
  1600        86.30     84.00     +2.30
  2000        86.30     84.00     +2.30
  2500        86.30     84.00     +2.30
  3150        86.30     84.00     +2.30
  4000        86.30     84.00     +2.30
  5000        86.30     84.00     +2.30
  6300        86.30     84.00     +2.30
  8000        86.30     84.00     +2.30
  10000       86.30     84.00     +2.30
  12500       86.30     84.00     +2.30
  16000       86.30     84.00     +2.30
Checks:
  [WARN] HAAS_PRECEDENCE_COLLAPSE_WARN: The left speaker arrives 1.87 ms first, so the whole stage collapses into it (precedence effect).
         -> Delay the left speaker or sit at the same distance from both.
  [WARN] PHANTOM_CENTER_PULL_WARN: From 300 Hz to 3 kHz the speakers differ by 2.30 dB on average, mostly louder on the left, which pulls voices off the centre.
         -> Turn the louder speaker down and point both at the seat in the same way.
Read-only: nothing was changed and no sound was played. This is a calculation from stated values. Check any configuration before you load it, and start with the volume turned down.
exit 0
```

The time alone already puts the image fully into the left speaker, so turning down the left alone would not help.

### The same bench, re-centered: PASS

```sh
python3 -m garage_audio.stereo_imaging_engine recenter --preset off_center_workbench_itd_warn; echo "exit $?"
```

```text
Stereo re-centering: PASS (off_center_workbench_itd_warn)
  Before          WARN
  left            trim -2.30 dB, delay 1.8709 ms, polarity normal
  right           trim 0.00 dB, delay 0.0000 ms, polarity normal
                                before     after
  abs_itd_ms                     1.871     0.000
  broadband_ild_db               2.300     0.000
  vocal_mean_abs_ild_db          2.300     0.000
  boundary_max_abs_ild_db        2.300     0.000
  phantom_pull_deg              38.132    -0.003
  r_lr_raw                      -0.018     1.000
  r_lr_aligned                   1.000     1.000
Checks with the correction:
  [INFO] STEREO_IMAGE_OK_INFO: Time, level and polarity of both speakers match.
Use emit-yaml for the configuration.
Read-only: nothing was changed and no sound was played. This is a calculation from stated values. Check any configuration before you load it, and start with the volume turned down.
exit 0
```

The rest of -0.003 degrees comes from rounding the delay to 0.1 µs.

### The configuration for it

```sh
python3 -m garage_audio.stereo_imaging_engine emit-yaml --preset off_center_workbench_itd_warn; echo "exit $?"
```

```yaml
# Stereo re-centering for CamillaDSP 4.1. Cut-only; not applied.
# Replace both device placeholders, and check the file before loading it with the volume turned down.
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  left_trim:
    type: Gain
    parameters:
      gain: -2.3
      scale: dB
      inverted: false
  left_delay:
    type: Delay
    parameters:
      delay: 1.8709
      unit: ms
      subsample: true
  left_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
  right_trim:
    type: Gain
    parameters:
      gain: 0.0
      scale: dB
      inverted: false
  right_delay:
    type: Delay
    parameters:
      delay: 0.0
      unit: ms
      subsample: true
  right_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0]
    names: [left_trim, left_delay, left_limiter]
  - type: Filter
    channels: [1]
    names: [right_trim, right_delay, right_limiter]
exit 0
```

Both device names are placeholders on purpose, so CamillaDSP cannot start with this file until you have put in your own.

### A corner against an open bay: PASS after cuts

```sh
python3 -m garage_audio.stereo_imaging_engine recenter --preset corner_vs_open_bay_ild_warn; echo "exit $?"
```

```text
Stereo re-centering: PASS (corner_vs_open_bay_ild_warn)
  Before          WARN
  left            trim 0.00 dB, delay 0.1000 ms, polarity normal
                  cut -1.54 dB at 63.1 Hz, Q 4.3
                  cut -1.11 dB at 79.4 Hz, Q 6
                  cut -5.42 dB at 100 Hz, Q 1.5
                  cut -1.09 dB at 125.9 Hz, Q 6
                  cut -1.30 dB at 158.5 Hz, Q 6
                  cut -1.41 dB at 199.5 Hz, Q 2
  right           trim 0.00 dB, delay 0.0000 ms, polarity normal
                                before     after
  abs_itd_ms                     0.100     0.000
  broadband_ild_db               1.132     0.008
  vocal_mean_abs_ild_db          0.038     0.110
  boundary_max_abs_ild_db        5.905     0.306
  phantom_pull_deg               4.800    -0.313
  r_lr_raw                       0.468     0.987
  r_lr_aligned                   1.000     0.987
Checks with the correction:
  [INFO] STEREO_IMAGE_OK_INFO: Time, level and polarity of both speakers match.
Use emit-yaml for the configuration.
Read-only: nothing was changed and no sound was played. This is a calculation from stated values. Check any configuration before you load it, and start with the volume turned down.
exit 0
```

No trim is used: the voices match already, and only the bass of the left speaker is too loud.

### Swapped wires: FAIL

```sh
python3 -m garage_audio.stereo_imaging_engine analyze --preset inverted_polarity_right_fail; echo "exit $?"
```

```text
Stereo imaging: FAIL (inverted_polarity_right_fail)
  Arrival         left 5.000 ms, right 5.300 ms, without delay settings
  ITD             +0.300 ms, +14.4 samples (+ is left first)
  ILD             broadband +0.00 dB, voices +0.00 dB (+ is left louder)
  Voices          |ILD| 0.00 dB mean, 0.00 dB max
  63 to 250 Hz    |ILD| 0.00 dB mean, 0.00 dB max
  r_LR aligned    broadband -1.00, bass -1.00, voices -1.00, treble -1.00
  r_LR raw        broadband -0.28
  Phantom centre  13.6 deg toward left, of 30.0 deg
  Hz        left dB  right dB    ILD dB
  63          82.97     82.97     +0.00
  80          83.56     83.56     +0.00
  100         83.82     83.82     +0.00
  125         83.93     83.93     +0.00
  160         83.97     83.97     +0.00
  200         83.99     83.99     +0.00
  250         84.00     84.00     +0.00
  315         84.00     84.00     +0.00
  400         84.00     84.00     +0.00
  500         84.00     84.00     +0.00
  630         84.00     84.00     +0.00
  800         84.00     84.00     +0.00
  1000        84.00     84.00     +0.00
  1250        84.00     84.00     +0.00
  1600        84.00     84.00     +0.00
  2000        84.00     84.00     +0.00
  2500        84.00     84.00     +0.00
  3150        84.00     84.00     +0.00
  4000        84.00     84.00     +0.00
  5000        84.00     84.00     +0.00
  6300        84.00     84.00     +0.00
  8000        84.00     84.00     +0.00
  10000       84.00     84.00     +0.00
  12500       84.00     84.00     +0.00
  16000       84.00     84.00     +0.00
Checks:
  [FAIL] LR_POLARITY_INVERTED_FAIL: Without the time of flight the speakers work against each other (broadband: r_LR -1.00, median phase difference 180 deg). Bass and voices in the centre cancel.
         -> Check the wires of both speakers for swapped + and -. If the wiring cannot be changed, invert one channel.
Read-only: nothing was changed and no sound was played. This is a calculation from stated values. Check any configuration before you load it, and start with the volume turned down.
exit 1
```

`recenter` offers an inversion of the right channel for this. **Swap the wires instead if you can.** The engine sees only that the two speakers differ, not which one is
wrong, and an inversion in the DSP becomes a new fault as soon as somebody corrects the cable.

### Too far apart: refused

```sh
python3 -m garage_audio.stereo_imaging_engine emit-yaml --preset excessive_delay_fail; echo "exit $?"
```

```text
error: refused: Aligning the speakers takes 23.5 ms of delay, above the limit of 20 ms.
exit 1
```

Only the error is printed, on stderr. Nothing goes to stdout, so there is no half-finished file to load.

## Your own speakers

Measure both speakers one after the other, from the seat, with the same level and microphone position. Then state the arrival times and points of
`[freq_hz, spl_db, phase_deg]`:

```sh
cat > my-pair.json <<'JSON'
{
  "phase_reference": "arrival",
  "t_left_ms": 4.1,
  "t_right_ms": 5.3,
  "left_response":  [[63, 89, 0], [125, 87, 0], [250, 85, 0], [500, 84, 0], [1000, 84, 0],
                     [2000, 84, 0], [4000, 83, 0], [8000, 82, 0], [16000, 79, 0]],
  "right_response": [[63, 82, 0], [125, 83, 0], [250, 83, 0], [500, 82, 0], [1000, 82, 0],
                     [2000, 82, 0], [4000, 81, 0], [8000, 80, 0], [16000, 77, 0]]
}
JSON
python3 -m garage_audio.stereo_imaging_engine analyze --input my-pair.json
python3 -m garage_audio.stereo_imaging_engine recenter --input my-pair.json
```

This made-up pair has 1.2 ms, 2 dB of level and a corner in the bass, and `recenter` ends with `PASS`. To see a complete file, print the inputs of a preset with
`presets --preset NAME`.

| Field | Rule |
|---|---|
| `left_response`, `right_response` | 2 to 16384 points with rising frequency that cover 63 Hz to 16 kHz, no gap wider than an octave |
| `t_left_ms`, `t_right_ms` | Arrival times, 0 to 2000 ms; only their difference counts. Or give the positions instead |
| `left_pos_m`, `right_pos_m`, `listener_pos_m` | `[x, y, z]` in m, all three; `speed_of_sound_mps` is 343 if not given |
| `half_angle_deg` | Half the angle between the speakers with arrival times, 30 if not given. With positions it is calculated |
| `phase_reference` | `common` or `arrival`, see [below](#phase-reference) |
| `left_trim_db`, `left_delay_ms`, `left_inverted`, `left_peq` and the same for `right` | Settings that were **not** active during the measurement. They are calculated on top of it |
| `limiter_dbfs`, `sweep_ceiling_dbfs`, `identify_ceiling_dbfs`, `play_cap_minutes`, `sample_rate_hz` | See [the hard bounds](#hard-safety-bounds) and [the options](#options) |

If a setting was active while you measured, it is already in the response. Do not state it again, or it counts twice.

## Signs and physics

**Positive always means left.**

| Value | Definition | Positive |
|---|---|---|
| ILD, the level difference | `L - R` in dB | The left is louder |
| ITD, the time difference | `t_right - t_left` in ms; samples are `ITD * sample rate / 1000` | The left arrives first |
| Phantom pull | Degrees off the centre | The image moves to the left |

### Level

The response is interpolated over log frequency and averaged as power in each of the 25 third-octave bands from 63 Hz to 16 kHz. *Broadband* is the mean over all bands,
*voices* are the bands from 315 Hz to 2.5 kHz, and *boundary* those from 63 to 250 Hz, where a corner or a wall adds level.

### Time

Sound takes about 2.9 ms for 1 m. At 48 kHz, 1 ms is 48 samples. If the same sound comes from both sides, the ear follows the first arrival. From about 1 ms the later speaker no longer moves the image: this is the
**precedence or Haas effect**. The later speaker still adds loudness and space, but it is not heard as a place.

### Phantom centre

Time and level pull together or against each other. The engine uses a simple summing localization law:

```text
time alone    sin(90 deg * |ITD| / 1.0 ms)  * half angle       all of it from 1.0 ms
level alone   sin(90 deg * |ILD| / 16.5 dB) * half angle       all of it from 16.5 dB, ILD of the voices
same side     both added, at most the half angle
opposed       1 dB takes back 0.125 ms; what is left counts alone
```

For speakers at 30 degrees to each side:

| ITD | ILD of the voices | Image |
|---|---|---|
| +0.25 ms | 0 dB | 11.5 degrees left |
| +0.5 ms | 0 dB | 21.2 degrees left |
| +1 ms or more | 0 dB | 30 degrees left, in the speaker |
| 0 ms | +1.5 dB | 4.3 degrees left |
| 0 ms | +6 dB | 16.2 degrees left |
| +0.5 ms | -4 dB | Centred: time and level cancel |
| +0.5 ms | -6 dB | 5.7 degrees right |

A balance control can therefore hide a small time difference, but the timbre of the two sides still differs. Correct time with delay and level with trim.

### Phase and polarity

`r_LR` is the mean cosine of the phase difference, each octave with the same weight: 1 in phase, 0 unrelated or in quadrature, -1 inverted.

- **aligned** is without the time of flight. It shows the speakers alone, and the polarity is judged by it.
- **raw** is what meets at the seat. A time difference alone brings it near 0; that is no wiring fault.

### Phase reference

State what your phase data contains. The wrong choice makes a delay look like a phase fault, or hides one.

| `phase_reference` | Use it if | Typical |
|---|---|---|
| `common` (default) | The phase holds the **total**, with the time of flight of each speaker from one common start | Two channels with a loopback as timing reference |
| `arrival` | Each phase is relative to the arrival of its **own** speaker | The peak of each impulse response was moved to t = 0 |

Only these two names are accepted. For what other tools call *total* phase, use `common`.

### Judgements

| Code | When | Status |
|---|---|---|
| `LR_POLARITY_INVERTED_FAIL` | Aligned r_LR of -0.5 or less, or a median phase difference of 135 degrees or more, over 63 Hz to 16 kHz or 63 Hz to 3 kHz | `FAIL` |
| `HAAS_PRECEDENCE_COLLAPSE_WARN` | ITD above 1.0 ms | `WARN` |
| `PHANTOM_CENTER_PULL_WARN` | Mean \|ILD\| of the voices above 1.5 dB | `WARN` |
| `ASYMMETRIC_BOUNDARY_LOADING_WARN` | \|ILD\| above 3.0 dB in any band from 63 to 250 Hz | `WARN` |
| `LOW_PHASE_COHERENCE_INFO` | Aligned r_LR below 0 in one range only, often a single driver or crossover | Information |
| `STEREO_IMAGE_OK_INFO` | None of the warnings and failures above | Information |

The worst one is the status of the report. A violated [hard bound](#hard-safety-bounds) is always a `FAIL`.

## How the solver corrects

1. **Delay only the closer speaker**, by the ITD of the pair. The other one stays at 0 ms. There is never a negative delay, and stated delays are solved anew.
2. **Invert one channel** only if the polarity is judged as inverted. An inversion you stated is taken back first.
3. **Turn down only the louder speaker**, by the median ILD, which a peak in the bass hardly moves.
4. **Cut what is left** with at most 6 peaking filters for each channel, each at most 12 dB deep and 24 dB together, and only on the channel that is louder there. A hole in the quieter
   channel is matched by a cut in the other one and never filled.
5. **Calculate the result again and check the configuration.** If the image would still fail or a rule is broken, the correction is refused.

Your own trims and PEQ cuts are kept. A channel never has more than 16 filters.

## Hard safety bounds

Outside of these, `analyze` reports a `FAIL` and `recenter` and `emit-yaml` refuse, with exit status 1 and no configuration.

| Bound | Allowed | Code |
|---|---|---|
| Every trim and PEQ gain | 0.0 dB or less | `POSITIVE_GAIN_FAIL` |
| Delay of a channel, also the one that is needed | 0.0 to 20.0 ms | `NEGATIVE_DELAY_FAIL`, `EXCESSIVE_DELAY_FAIL` |
| Limiter | -12.0 to -0.1 dBFS | `LIMITER_OUT_OF_BOUNDS_FAIL` |
| Measurement sweep | -12.0 dBFS or less | `SWEEP_CEILING_FAIL` |
| Signal that identifies a speaker | -20.0 dBFS or less | `IDENTIFY_CEILING_FAIL` |
| Play cap | 240 min or less | `PLAY_CAP_FAIL` |

- **The bounds apply to numbers.** `true`, `NaN`, infinities, texts and absurd values are refused with exit status 2 and never judged.
- **Input is limited** to 1 MiB of JSON with at most 32 levels. A name that is there twice or unknown is refused.
- **Every configuration is read back and checked** before it is printed, by the rules here and by the [DSP linter](dsp-linter.md). Both channels end with a limiter. This is not a
  test with CamillaDSP itself: run `camilladsp --check` on the file once you have put in your devices.
- **Sweep, identify level and play cap are only checked as numbers.** The engine plays nothing and stops nothing.

These are rules of the whole project: see [safety invariants](guides/safety-invariants.md).

## Presets

| Preset | Situation | `analyze` | Exit | `recenter`, `emit-yaml` | Exit |
|---|---|---|---|---|---|
| `symmetric_studio_clean` | Equilateral triangle with a matched pair | `PASS` | 0 | `PASS` | 0 |
| `off_center_workbench_itd_warn` | Bench much closer to the left speaker | `WARN` | 0 | `PASS` | 0 |
| `corner_vs_open_bay_ild_warn` | Left in a corner, right beside the open bay | `WARN` | 0 | `PASS` | 0 |
| `inverted_polarity_right_fail` | Right with swapped + and - | `FAIL` | 1 | `PASS`, right inverted | 0 |
| `haas_collapse_3ms_warn` | Right about 1 m further away | `WARN` | 0 | `PASS` | 0 |
| `excessive_delay_fail` | Second speaker 8 m further away | `FAIL` | 1 | Refused | 1 |
| `positive_trim_boost_fail` | Attempt to boost the quieter speaker | `FAIL` | 1 | Refused | 1 |
| `balanced_garage_2_1_recentered` | 2.1 system, already corrected | `PASS` | 0 | `PASS` | 0 |

All of them are made up and only show the calculation. They are no measurements of real speakers.

## Command line

```text
python3 -m garage_audio.stereo_imaging_engine COMMAND [options]
```

| Command | Result |
|---|---|
| `analyze` | Judges the pair |
| `recenter` | Calculates the correction, with before and after |
| `emit-yaml` | Prints the CamillaDSP configuration of that correction |
| `presets` | Lists the presets; with `--preset NAME` it prints the inputs of one as JSON, ready for `--input` |

### Options

`analyze`, `recenter` and `emit-yaml` need exactly one of the first three. `presets` takes only `--preset` and `--json`.

| Option | Meaning |
|---|---|
| `--preset NAME` | One of the [presets](#presets) |
| `--all` | Every preset |
| `--input FILE` | JSON object with your inputs; `-` reads standard input |
| `--json` | Print JSON |
| `--t-left-ms`, `--t-right-ms` | Arrival times; they replace positions |
| `--left-trim-db`, `--right-trim-db`, `--left-delay-ms`, `--right-delay-ms` | Settings on top of the measurement |
| `--limiter-dbfs` | Limiter in the configuration, default -1 |
| `--sample-rate-hz` | 44100 to 384000, default 48000 |
| `--sweep-ceiling-dbfs`, `--identify-ceiling-dbfs`, `--play-cap-minutes` | Checked against the bounds; defaults -18, -24 and 240 |

An option replaces the value of the preset or the file.

### Exit status

| Status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`; for `recenter` and `emit-yaml`: there is a safe correction |
| 1 | `FAIL` or refused; with `--all`: at least one |
| 2 | Invalid values, an unreadable file or wrong arguments; one line on stderr, with `--json` also `code` and `message` on stdout |

`--all` always ends with 1, as two presets are refused on purpose. The status stays the same if the reader leaves early, as in `analyze --all | head`.

## From Python

```python
from garage_audio.stereo_imaging_engine import analyze_stereo_imaging, solve_stereo_recenter

report = analyze_stereo_imaging('haas_collapse_3ms_warn')
print(report.status, report.metrics.itd_ms)              # WARN 3.0
solution = solve_stereo_recenter('haas_collapse_3ms_warn')
print(solution.status, solution.left.delay_ms)           # PASS 3.0
```

Both take the [fields of the file](#your-own-speakers) as keyword arguments, and `to_dict()` gives plain JSON. Invalid values raise `StereoImagingError`, a `ValueError`.

## Limits

- **The phantom pull is an estimate** for voices from a simple law. Ears, room and recording change it. Trust your ears on a mono voice.
- **One microphone position is matched.** Narrow differences at high frequencies move with the head, so do not chase them.
- **Direct sound and reflections are not separated.** An early reflection from the bench or a metal door is in the response like any other level.
- **A calculated PASS is no measurement.** Load the configuration yourself with the volume turned down, measure again, and keep the old one to go back.
