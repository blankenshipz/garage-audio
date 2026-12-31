# Safe calibration sweeps

A measurement sweep is the most dangerous sound you will play in your garage: a steady tone at every frequency, with
nobody at the volume control. This tool checks a sweep or a channel-identify tone before you play it. It refuses what
can hurt a driver, and tells you how long to sweep, how often to repeat it and how long to record.

It only calculates. It opens no audio device or network connection, writes no file and changes nothing. It needs
Python and this repository, no other packages.

## Quick start

1. Pick the example closest to your job:

```console
$ python3 -m garage_audio.sweep_calibration_safety_engine presets
full_range_quiet_garage_5s           pass     full-range speaker, quiet garage at night, 20 Hz to 20 kHz in 5 s
ported_sub_sweep_22hz_to_200hz       pass     ported sub tuned to 30 Hz, swept from just above its 21 Hz floor
biamp_tweeter_sweep_1200hz_to_20khz  pass     bi-amped tweeter alone, protected at 1200 Hz
noisy_shop_hvac_multi_avg            pass     live concrete garage with a fridge and HVAC at 48 dBA, averaged
channel_identify_pink_tone           pass     short pink tone, 1 to 4 kHz, to find out which speaker a channel feeds
unsafe_sweep_above_minus12_dbfs      refused  a sweep at -6 dBFS, which is refused
unsafe_identify_above_minus20_dbfs   refused  an identify tone at -14 dBFS, which is refused
unsafe_tweeter_sweep_below_800hz     refused  a bi-amped tweeter swept from 300 Hz, which is refused
```

2. Check it with your own numbers. Any option replaces the value of the preset:

   ```bash
   python3 -m garage_audio.sweep_calibration_safety_engine plan --preset full_range_quiet_garage_5s \
     --level-dbfs -24 --sensitivity-db 86 --amp-watts 50 --mic-distance-m 2 --rt60-s 0.7 --duration-s 8
   ```

3. Turn the amplifier down, play the identify tone first, then the sweep at a low level, and raise it step by step.
4. Stop at once if a driver buzzes, clicks or smells.

| Exit status | Meaning |
| --- | --- |
| 0 | pass |
| 1 | allowed, with warnings: the measurement may be poor |
| 2 | refused, or wrong arguments; no plan and no configuration is given |

## Safety bounds

These are fixed. No option lifts them, and an unsafe value is refused, not lowered for you.

| What | Bound |
| --- | --- |
| measurement sweep | at most -12 dBFS peak |
| channel-identify tone | at most -20 dBFS peak |
| start for a bi-amped tweeter | at least 800 Hz and at least `--tweeter-protection-hz` |
| start for a ported box | at least 18 Hz and at least 0.7 x `--sub-fb-hz` |
| limiter | -12 to -0.1 dBFS on every output |
| EQ and trim | 0 dB or below |
| low-shelf Q | at most 0.7071 |
| recording after the sweep | at least 1.5 x RT60 |
| peak level at the microphone | at most `--mic-max-spl-db` |
| end of the sweep | above its start and below half the sample rate |

```console
$ python3 -m garage_audio.sweep_calibration_safety_engine plan --preset unsafe_sweep_above_minus12_dbfs
error: Refused: a measurement sweep at -6 dBFS is above the hard ceiling of -12 dBFS.
```

```console
$ python3 -m garage_audio.sweep_calibration_safety_engine plan --preset unsafe_tweeter_sweep_below_800hz
error: Refused: a bi-amped tweeter must not be driven below 800 Hz; the start is 300 Hz.
```

**Why -12 dBFS.** A sweep has a crest factor of only 3 dB, music has 10 to 20 dB. At the same peak level a sweep heats a
voice coil far more, so it needs a much lower peak level than the music you are used to.

**Why -20 dBFS to identify.** You do not know yet which driver a channel feeds. It could be a bare tweeter. For the
same reason keep the start of the tone at 800 Hz or above until you know; the preset uses 1 to 4 kHz. A subwoofer
will hardly play that: identify it last, when the tweeters are known.

**Why the start matters.** Below its crossover a tweeter moves too far and burns out. Below its tuning a ported woofer
has no air spring to hold it back. The tool only knows what you tell it, so state the speaker type truthfully: a
tweeter that is entered as `full_range` is not protected.

The bounds are digital levels. What reaches the driver also depends on the gain of your amplifier.

## The Farina sweep

The sweep rises exponentially from `f1` to `f2` in `T` seconds, so every octave takes the same time:

* `L = T / ln(f2 / f1)`
* `f(t) = f1 * exp(t / L)`

Playing it backwards through a matching inverse filter (deconvolution) turns the recording into an impulse response.
Distortion does not end up in it. The k-th harmonic of the speaker lands earlier, **before** the linear impulse
response, by

* `delta_t_k = L * ln(k)`

```console
$ python3 -m garage_audio.sweep_calibration_safety_engine plan --preset full_range_quiet_garage_5s
Verdict: PASS
Signal: measurement, full_range, 20 to 20000 Hz, 5 s at -18 dBFS peak (6 dB below the hard ceiling)
Farina: L = 0.7238 s; harmonics before the linear response:
  H2  0.502 s  tail -60.2 dB  clear
  H3  0.795 s  tail -95.4 dB  clear
  H4  1.003 s  tail -120.4 dB  clear
  H5  1.165 s  tail -139.8 dB  clear
Microphone: 83.0 dB SPL, peak 86.0 dB, headroom 34.0 dB
SNR: 47.0 dB over ambient +7.0 dB for the duration = 54.0 dB for one sweep
  1 average +0.0 dB = 54.0 dB (target 35 dB, recommended averages 1)
  ideal impulse response peak to noise 97.0 dB (time-bandwidth gain 50.0 dB)
Capture: 0.5 + 5 + 1 = 6.5 s, 1 time = 6.5 s
Note: The linear response is clear of all harmonics, but the tail of the third harmonic runs into the second: do not read exact distortion figures from it.
Note: The ambient level is A-weighted and hides low-frequency noise: the SNR in the bass is lower than planned.
Note: If this speaker is ported, state its tuning (sub_fb_hz) so that the subsonic floor is enforced.
```

### Harmonic separation

Each harmonic has a room tail of its own. If the tail of the second harmonic (H2) is still ringing when the linear
response begins, distortion leaks into your measurement. `clear` means that the lead is at least the RT60, so the tail
has fallen by 60 dB. `tail` is what is left, relative to the peak of that harmonic. This is a cautious limit, as the
harmonic itself is far below the linear response.

If H2 overlaps, sweep longer. This is the shortest sweep that is clear: `T = RT60 * ln(f2 / f1) / ln(2)`.

```console
$ python3 -m garage_audio.sweep_calibration_safety_engine plan --preset full_range_quiet_garage_5s --rt60-s 1.2
Verdict: WARN
  [warn] harmonic_overlap: The second harmonic arrives 0.502 s before the linear response, less than the RT60 of 1.2 s, so its tail runs into it. Sweep for at least 12.0 s.
Signal: measurement, full_range, 20 to 20000 Hz, 5 s at -18 dBFS peak (6 dB below the hard ceiling)
Farina: L = 0.7238 s; harmonics before the linear response:
  H2  0.502 s  tail -25.1 dB  overlaps
  H3  0.795 s  tail -39.8 dB  overlaps
  H4  1.003 s  tail -50.2 dB  overlaps
  H5  1.165 s  tail -58.2 dB  overlaps
Microphone: 83.0 dB SPL, peak 86.0 dB, headroom 34.0 dB
SNR: 47.0 dB over ambient +7.0 dB for the duration = 54.0 dB for one sweep
  1 average +0.0 dB = 54.0 dB (target 35 dB, recommended averages 1)
  ideal impulse response peak to noise 97.0 dB (time-bandwidth gain 50.0 dB)
Capture: 0.5 + 5 + 1.8 = 7.3 s, 1 time = 7.3 s
Note: The ambient level is A-weighted and hides low-frequency noise: the SNR in the bass is lower than planned.
Note: If this speaker is ported, state its tuning (sub_fb_hz) so that the subsonic floor is enforced.
```

To read distortion figures you also need H2 and H3 apart from each other, which takes `ln(2) / ln(1.5)`, or 1.7 times,
as long. The tool notes when they are not.

## Noisy garages

Typical noise: 36 dBA in a quiet garage at night, 48 dBA with a fridge or HVAC, 58 dBA with street traffic. Measure
yours with a sound level meter at the microphone and give it as `--ambient-dba`.

The level at the microphone is estimated from the speaker sensitivity (dB at 1 W and 1 m), the amplifier power at
digital full scale and the distance. The room adds to that, so the real level is usually higher.

Two gains are shown. Do not mix them up:

| Name in the JSON | Formula | Use |
| --- | --- | --- |
| `duration_gain_db` | `10 log10(T / 1 s)` | the planning SNR, judged against 35 dB; the same as in the [sweep advisor](sweep-advisor.md) |
| `time_bandwidth_gain_db` | `10 log10(T * (f2 - f1))` | the ideal peak of the impulse response over white noise; for information only |

The second is much larger, but garage noise is not white: it is strongest in the bass, where you need the data most.

If one sweep is below 35 dB, repeat it and average the recordings, aligned to the sample. Each doubling gives
3.01 dB, as long as the noise is steady and nothing moves:

| Averages | 1 | 2 | 4 | 8 | 16 | 32 | 64 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Gain, dB | 0 | 3.0 | 6.0 | 9.0 | 12.0 | 15.1 | 18.1 |

Without `--averages` the plan uses the recommended number, at most 64. With fewer it warns.

```console
$ python3 -m garage_audio.sweep_calibration_safety_engine plan --preset noisy_shop_hvac_multi_avg
Verdict: PASS
Signal: measurement, full_range, 20 to 20000 Hz, 10 s at -22 dBFS peak (10 dB below the hard ceiling)
Farina: L = 1.4476 s; harmonics before the linear response:
  H2  1.003 s  tail -66.9 dB  clear
  H3  1.590 s  tail -106.0 dB  clear
  H4  2.007 s  tail -133.8 dB  clear
  H5  2.330 s  tail -155.3 dB  clear
Microphone: 69.5 dB SPL, peak 72.5 dB, headroom 47.5 dB
SNR: 21.5 dB over ambient +10.0 dB for the duration = 31.5 dB for one sweep
  4 averages +6.0 dB = 37.5 dB (target 35 dB, recommended averages 4)
  ideal impulse response peak to noise 80.5 dB (time-bandwidth gain 53.0 dB)
Capture: 0.5 + 10 + 1.35 = 11.85 s, 4 times = 47.4 s
Note: A single sweep has a planning SNR of 31.5 dB, so 4 synchronous averages are recommended.
Note: The linear response is clear of all harmonics, but the tail of the third harmonic runs into the second: do not read exact distortion figures from it.
Note: The ambient level is A-weighted and hides low-frequency noise: the SNR in the bass is lower than planned.
Note: If this speaker is ported, state its tuning (sub_fb_hz) so that the subsonic floor is enforced.
```

Averaging does not remove a slammed door or a passing truck. Drop that recording and repeat it. Switching off the
fridge for ten minutes is better than 16 averages; remember to switch it on again.

## Microphone and recording length

* **Headroom** is `--mic-max-spl-db` (see the data sheet) minus the predicted peak. Below 10 dB is a warning, below
  0 dB is refused. The preamplifier can clip earlier than the microphone, so watch its meter too.
* **Length** is silence before + sweep + tail. The tail is 1.5 x RT60, and at least 1 s, unless you set
  `--post-tail-s`. A tail that you set shorter than 1.5 x RT60 is refused, as it would cut off the room decay.

## Channel identify

```console
$ python3 -m garage_audio.sweep_calibration_safety_engine plan --preset channel_identify_pink_tone
Verdict: PASS
Signal: identify, full_range, 1000 to 4000 Hz, 2 s at -30 dBFS peak (10 dB below the hard ceiling)
Microphone: 56.0 dB SPL, peak 68.0 dB, headroom 52.0 dB
Level over ambient: 20.0 dB
Capture: 0.5 + 2 + 1 = 3.5 s, 1 time = 3.5 s
```

The level is the peak level here too. Pink noise is taken to have a crest factor of 12 dB, so it sounds 9 dB quieter
than a sine with the same peak. Limit the peaks of your own noise file to the level in the plan.

## CamillaDSP measurement mode

`dsp-config` makes the same checks and prints a configuration for the measurement. Only the speaker under test gets a
signal:

| Speaker type | Outputs | Under test |
| --- | --- | --- |
| `full_range` | left, right | both; with `--sub-fb-hz` they get a subsonic high-pass |
| `ported_sub` | left, right, sub | the sub, with a subsonic high-pass at max(18, 0.7 x Fb) Hz |
| `biamp_tweeter` | tweeter left, tweeter right, woofer left, woofer right | the tweeters, with a high-pass at max(800, protection) Hz |

```console
$ python3 -m garage_audio.sweep_calibration_safety_engine dsp-config --preset ported_sub_sweep_22hz_to_200hz
# python3 -m garage_audio.sweep_calibration_safety_engine: measurement mode for ported_sub, cut-only. Placeholder device names: replace them.
# Outputs: 0 left, 1 right, 2 sub. Silent: 0 left, 1 right.
# Signal: measurement, 22 to 200 Hz, 5 s, peak -20 dBFS (hard ceiling -12 dBFS), 1 time.
# This does not limit the player to that level: set it there. Load your normal configuration afterwards.
# Play the same signal in both input channels: one alone is 6 dB quieter at the sub.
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
    channels: 3
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  subsonic_highpass:
    type: "BiquadCombo"
    parameters:
      type: "ButterworthHighpass"
      freq: 21.0
      order: 4
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -9.0
      soft_clip: false
mixers:
  measurement:
    channels:
      in: 2
      out: 3
    labels:
      - "left"
      - "right"
      - "sub"
    mapping:
      - dest: 2
        sources:
          - channel: 0
            gain: -6.03
          - channel: 1
            gain: -6.03
pipeline:
  - type: "Mixer"
    name: "measurement"
  - type: "Filter"
    channels:
      - 0
    names:
      - "output_limiter"
  - type: "Filter"
    channels:
      - 1
    names:
      - "output_limiter"
  - type: "Filter"
    channels:
      - 2
    names:
      - "subsonic_highpass"
      - "output_limiter"
```

* Replace the two placeholder device names and check that the output order matches your wiring.
* Sweep one side at a time by playing into one input channel. For the sub play the same signal into both.
* The limiter is at -9 dBFS by default, above the highest allowed sweep. It is a safety net for a wrong file or a wrong
  volume. It clips hard on purpose: a soft one would add distortion to the sweep itself.
* The protective high-pass is part of what you measure: the response falls near its corner.
* `--eq FREQ:GAIN[:Q]`, `--shelf FREQ:GAIN[:Q]` and `--trim-db` add cuts. A boost is refused. The levels in the plan do
  not include them.
* The configuration is checked by the tool itself and by the [DSP linter](dsp-linter.md) before it is printed. It is not
  applied: load it yourself, and load your normal configuration afterwards.

```console
$ python3 -m garage_audio.sweep_calibration_safety_engine dsp-config --preset full_range_quiet_garage_5s --eq 50:3
error: Refused: positive gain (+3 dB at 50 Hz). Only cuts are allowed.
```

## Limits of the model

* Sensitivity, power and distance give an estimate. It leaves out room gain, the directivity of the speaker and its
  impedance.
* The ambient level is A-weighted. That hides bass noise, so expect a lower SNR below 100 Hz than planned.
* One RT60 stands for all frequencies. Use the longest one you have, usually in the bass, see
  [room decay](room-decay.md).
* Heating is not calculated. Let the drivers cool down between many averages.
* At 85 dB SPL or more at the microphone the tool reminds you of your ears. Leave the garage during the sweep.

## Related tools

* [Sweep advisor](sweep-advisor.md): the same ceilings, for a sweep given in samples, and the reflection gate.
* [Microphone calibration](mic-calibration-engine.md): correct the microphone before you trust the result.
* [Measurement workflow](measurement-workflow.md): the whole procedure, from the first tone to the correction.

`thresholds` prints all limits:

```console
$ python3 -m garage_audio.sweep_calibration_safety_engine thresholds
max_sweep_dbfs                 -12
max_identify_dbfs              -20
min_tweeter_start_hz           800
min_subsonic_start_hz          18
subsonic_share_of_fb           0.7
limiter_min_dbfs               -12
limiter_max_dbfs               -0.1
max_gain_db                    0
max_shelf_q                    0.7071
min_post_tail_share_of_rt60    1.5
target_snr_db                  35
max_recommended_averages       64
min_mic_headroom_db            10
min_identify_over_ambient_db   10
```
