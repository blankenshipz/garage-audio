# PA feedback notch engine

A microphone, an amplifier and a loudspeaker in one room are a loop. Where the loop gain reaches 0 dB, it howls. This engine takes the layout
and the ringing frequencies you found, and gives the gain you can expect, a small bank of cut-only notches, and the trim that is still needed
if notches are not enough. The code is in `garage_audio/pa_feedback_notch_engine.py` (standard library only).

It is read-only: it plays nothing and applies nothing. `--emit-yaml` prints a CamillaDSP configuration for you to check and load yourself.

**A howl can damage hearing and tweeters within seconds.** Raise the gain slowly from zero, keep a hand on the mute, and keep ears away from
the loudspeakers. A limiter does not stop feedback, it only keeps the howl from getting louder.

Related pages: the [feedback margin advisor](feedback-margin-advisor.md) judges a layout with the room included, and the
[acoustic feedback howl guard](acoustic-feedback-howl-guard.md) deals with howls as well.

## Why a concrete garage rings

Bare concrete, a steel door and a car reflect nearly everything, so the RT60 is long and the critical distance Dc is short. In a garage of
90 m³ with an RT60 of 1.2 s it is only 0.49 m. Beyond Dc the microphone hears mostly sound from all directions, which has two effects:

- Moving the loudspeaker further away helps less than the free-field formula says.
- The null of the microphone helps less, because reflections come in at its front.

The engine reports Dc and adds a note, but **does not correct PAG for the room**. Use the feedback margin advisor for that. Absorption near
the microphone and behind the talker helps every frequency at once, which no notch does.

## Place the microphone first

1. Get close. Half the distance from mouth to microphone gives 6 dB, more than most notch banks.
2. Keep the microphones behind the line of the loudspeakers.
3. Put the loudspeaker into the null. The angle is 0 when the front of the microphone points at the loudspeaker.
4. Mute what is not used. Every doubling of the open microphones costs 3 dB.

| Pattern | a | At 90° | At 125° | At 180° | Put the monitor |
|---|---|---|---|---|---|
| `cardioid` | 0.5 | -6.0 dB | -13.4 dB | null | straight behind |
| `supercardioid` | 0.366 | -8.7 dB | null | -11.4 dB | to the side of the rear, at about 125° |
| `omnidirectional` | 1 | 0 dB | 0 dB | 0 dB | nowhere: there is no null |

A hand around the grille makes any of them nearly omnidirectional.

## Formulas

D0 is talker to listener, D1 microphone to loudspeaker, D2 loudspeaker to listener and Ds talker to microphone, all in metres.

| Value | Formula |
|---|---|
| Critical distance | `Dc = 0.057 * sqrt(V / RT60)` |
| Polar response | `20 log10(abs(a + (1 - a) cos(angle)))`, zero or negative, not below -30 dB |
| Polar rejection | its magnitude; PAG credits at most 12 dB, because real nulls fill up |
| Open microphones | `10 log10(NOM)` |
| PAG | `20 log10(D0) + 20 log10(D1) - 20 log10(Ds) - 20 log10(D2) - 10 log10(NOM) - FSM + credited rejection` |
| NAG | `20 log10(D0 / Ds)`: the listener hears what the microphone hears |
| Headroom | `PAG - NAG` |
| FSM before notches | `-max(loop gain)` |
| FSM after notches | `-max(residual loop gain)` |
| GBF | PAG at an FSM of 0 dB, plus what the notches gained. The trim is not in it |

PAG is the free-field PAG of the feedback margin advisor. NAG is stricter: the advisor uses an equivalent acoustic distance instead of Ds.
A negative headroom does not mean that the PA howls. It means that the listener gets less level than the microphone.

## Ring out the room

1. Set up everything as in use: microphones open, doors as they will be, people in place if possible.
2. Raise the gain slowly until one frequency just starts to ring, then go back a little.
3. Note its frequency, how far the loop gain is from 0 dB, and how wide the peak is. -2 dB means that 2 dB more would howl.
4. Repeat for the next one. Give each as `--peak FREQ_HZ,LOOP_GAIN_DB,BANDWIDTH_HZ`.
5. Load the notches at low gain and ring out again. Peaks move when people, microphones or the temperature change.

## Notches or a trim

Each peak above `-target` needs a notch, and the worst get one first:

- Gain = `max(max_notch_cut_db, -(loop gain + target))`, never above 0 dB.
- Q = frequency / bandwidth, from 4 to 25. If it is clamped, a note says so: then the skirts of the peak can still ring.
- The residual at each peak counts all notches with their RBJ response at 48 kHz. The high-pass is not counted.

A few narrow notches take out the ringing and leave the voice alone. More than six (`EXCESSIVE_NOTCH_COUNT_WARN`) say that the loop is too hot
everywhere: move something, or mute a microphone. If the notches run out or reach their depth limit, only less gain helps. The engine then
gives a **broadband trim** of exactly the shortfall. The emitted configuration already contains it as the filter `broadband_trim`, so do not
turn down the preamplifier by the same amount again.

Only the peaks you give are judged. One that you did not find is not in the result.

## Examples

Run them from the root of the checkout. `...` stands for lines left out.

Two ringing modes, solved by two notches:

```sh
python3 -m garage_audio.pa_feedback_notch_engine --preset garage_karaoke_2_ringing_modes
```

```text
PA feedback notch engine: garage_karaoke_2_ringing_modes
  Distances          D0 4 m, D1 2 m, D2 3 m, Ds 0.05 m
  Microphone         cardioid, speaker at 120 degrees, 12.0 dB rejection (12.0 dB credited)
  Open microphones   1, penalty 0.00 dB
  Critical distance  0.49 m
  Gain               PAG 40.54 dB, NAG 38.06 dB, headroom 2.48 dB, GBF 51.55 dB
  Stability margin   1.00 dB before, 6.01 dB after notches, 6.01 dB with trim (target 6 dB)
  Notches            2 of 2 needed
      2800.0 Hz   -5.00 dB  Q 17.50
      1250.0 Hz   -4.00 dB  Q 13.89
  Broadband trim     0.00 dB
  High-pass          100 Hz Butterworth, order 4
  Limiter            -1 dBFS, last in the pipeline
  Flags              LOW_STABILITY_MARGIN_WARN, PA_LOOP_STABLE
...
```

Four open microphones and ten ringing modes, more than eight notches can solve:

```sh
python3 -m garage_audio.pa_feedback_notch_engine --preset multi_mic_panel_4_open_mics_trim
```

```text
PA feedback notch engine: multi_mic_panel_4_open_mics_trim
  Distances          D0 7 m, D1 2.5 m, D2 5 m, Ds 0.3 m
  Microphone         supercardioid, speaker at 125 degrees, 30.0 dB rejection (12.0 dB credited)
  Open microphones   4, penalty 6.02 dB
  Critical distance  0.57 m
  Gain               PAG 21.32 dB, NAG 27.36 dB, headroom -6.04 dB, GBF 30.86 dB
  Stability margin   0.50 dB before, 4.04 dB after notches, 6.00 dB with trim (target 6 dB)
  Notches            8 of 10 needed
       630.0 Hz   -5.50 dB  Q 12.60
      3000.0 Hz   -5.20 dB  Q 15.00
      1600.0 Hz   -5.00 dB  Q 13.33
       400.0 Hz   -4.50 dB  Q 11.43
      1000.0 Hz   -4.00 dB  Q 12.50
      2200.0 Hz   -3.50 dB  Q 14.67
       250.0 Hz   -3.00 dB  Q 10.00
      4100.0 Hz   -2.50 dB  Q 15.77
  Broadband trim     -1.96 dB
  High-pass          100 Hz Butterworth, order 4
  Limiter            -1 dBFS, last in the pipeline
  Flags              LOW_STABILITY_MARGIN_WARN, EXCESSIVE_NOTCH_COUNT_WARN, BROADBAND_TRIM_REQUIRED, PA_LOOP_STABLE
...
```

An omnidirectional microphone in front of the loudspeaker. The untreated loop already howls:

```sh
python3 -m garage_audio.pa_feedback_notch_engine --preset omni_talkback_severe_feedback_runaway
```

```text
...
  Microphone         omnidirectional, speaker at 30 degrees, 0.0 dB rejection (0.0 dB credited)
...
  Gain               PAG 3.54 dB, NAG 23.52 dB, headroom -19.98 dB, GBF 18.55 dB
  Stability margin   -3.00 dB before, 6.01 dB after notches, 6.01 dB with trim (target 6 dB)
...
  Flags              FEEDBACK_RUNAWAY_IMMINENT, LOW_STABILITY_MARGIN_WARN, OMNI_MIC_HIGH_RING_RISK, MIC_IN_FRONT_OF_SPEAKER_WARN, PA_LOOP_STABLE
...
```

Your own values replace those of the preset (without `--preset`, of the karaoke one), so give all that differ. All peaks are replaced together:

```sh
python3 -m garage_audio.pa_feedback_notch_engine --polar-pattern supercardioid --d0-m 5 --d1-m 2.5 --d2-m 3.5 --ds-m 0.05 --angle-deg 125 \
  --room-volume-m3 100 --rt60-s 1.4 --nom 2 --peak 800,-1.5,50 --peak 2500,-4,140
```

```text
PA feedback notch engine: garage_karaoke_2_ringing_modes with other angle_deg, d0_m, d1_m, d2_m, ds_m, nom, peaks, polar_pattern, room_volume_m3, rt60_s
  Distances          D0 5 m, D1 2.5 m, D2 3.5 m, Ds 0.05 m
  Microphone         supercardioid, speaker at 125 degrees, 30.0 dB rejection (12.0 dB credited)
  Open microphones   2, penalty 3.01 dB
  Critical distance  0.48 m
  Gain               PAG 40.07 dB, NAG 40.00 dB, headroom 0.07 dB, GBF 50.57 dB
  Stability margin   1.50 dB before, 6.00 dB after notches, 6.00 dB with trim (target 6 dB)
  Notches            2 of 2 needed
       800.0 Hz   -4.50 dB  Q 16.00
      2500.0 Hz   -2.00 dB  Q 17.86
  Broadband trim     0.00 dB
  High-pass          100 Hz Butterworth, order 4
  Limiter            -1 dBFS, last in the pipeline
  Flags              LOW_STABILITY_MARGIN_WARN, PA_LOOP_STABLE
...
```

The CamillaDSP configuration. Set the device names, run `camilladsp --check`, and put it only on the microphone bus:

```sh
python3 -m garage_audio.pa_feedback_notch_engine --preset garage_karaoke_2_ringing_modes --emit-yaml
```

```text
# PA feedback notch bank. Set the device names and run camilladsp --check before use.
...
filters:
...
      freq: 100.0
...
  feedback_notch_1:
...
      freq: 2800.0
      gain: -5.0
      q: 17.5
  feedback_notch_2:
...
      freq: 1250.0
      gain: -4.0
      q: 13.8889
...
      clip_limit: -1.0
...
pipeline:
...
    names: [vocal_highpass, feedback_notch_1, feedback_notch_2, output_limiter]
...
    names: [vocal_highpass, feedback_notch_1, feedback_notch_2, output_limiter]
```

An unsafe request gives no report and exit code 2:

```sh
python3 -m garage_audio.pa_feedback_notch_engine --preset unsafe_limiter_0db
```

```text
error: limiter_db: must be a finite number from -12 to -0.1 dBFS
```

`--json` prints the report as JSON, together with `--emit-yaml` also the YAML in `camilladsp_yaml`. `--list-presets` lists the presets.

## Flags

| Flag | When |
|---|---|
| `FEEDBACK_RUNAWAY_IMMINENT` | A peak is at 0 dB or above before the notches |
| `LOW_STABILITY_MARGIN_WARN` | The FSM before the notches is below the target |
| `OMNI_MIC_HIGH_RING_RISK` | The microphone is omnidirectional |
| `MIC_IN_FRONT_OF_SPEAKER_WARN` | The angle is below 60° |
| `EXCESSIVE_NOTCH_COUNT_WARN` | More than 6 peaks need a notch |
| `BROADBAND_TRIM_REQUIRED` | The notches alone do not reach the target |
| `PA_LOOP_STABLE` | The target is reached after the notches **and the trim** |

The trim always covers the shortfall, so `PA_LOOP_STABLE` is always there and says nothing about the loop as it is now. Read it together with
the others: with `BROADBAND_TRIM_REQUIRED` it holds only with the trim, and with `FEEDBACK_RUNAWAY_IMMINENT` the loop howls until the
notches are loaded. A report with warnings still ends with exit code 0.

## Safety bounds

Anything outside raises `PaFeedbackNotchError`, a `ValueError`, or ends the command with exit code 2. NaN, infinities, booleans and texts are
refused everywhere.

| Value | Allowed | Default |
|---|---|---|
| `allow_positive_notch_boost` | only `False` | `False` |
| `polar_pattern` | `cardioid`, `supercardioid`, `omnidirectional` | |
| `d0_m`, `d1_m`, `d2_m`, `ds_m` | 0.001 to 1000 m | |
| `angle_deg` | 0 to 180 | |
| `room_volume_m3` | 0.1 to 1000000 m³ | |
| `rt60_s` | 0.01 to 60 s | |
| `nom` | 1 to 128, whole | 1 |
| `target_fsm_db` | 3 to 30 dB | 6 |
| `max_notches` | 1 to 12, whole | 8 |
| `max_notch_cut_db` | -60 to 0 dB | -12 |
| `vocal_hpf_hz` | 40 to 300 Hz; 80 to 120 Hz is usual | 100 |
| `limiter_db` | -12 to -0.1 dBFS | -1 |
| `peaks` | 1 to 256 | |
| Peak frequency | 20 to 20000 Hz | |
| Peak loop gain | -200 to 60 dB | |
| Peak bandwidth | 0.01 to 20000 Hz | |

The configuration always has the Butterworth high-pass, only cuts, and the Limiter as the last step. It is not given out unless the DSP linter
of this repository finds no violation and no warning.

## From Python

```python
from garage_audio.pa_feedback_notch_engine import analyze, emit_yaml

report = analyze('garage_karaoke_2_ringing_modes', nom=2)
print(report['flags'], report['notches'])
print(emit_yaml(report))
```
