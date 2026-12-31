# Late-night dynamic range engine

Watch the movie after midnight: the whispers stay above the noise of the garage, and the explosions stay below the level that wakes the neighbors.
This engine calculates a compressor setting for your program and your room. It **only turns things down**.

The code is `garage_audio/dynamic_range_night_mode_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens no audio device, plays nothing and
changes no setting. It calculates from the values you type in and measures nothing.

> **Read this first.** The CamillaDSP configuration that it emits [does not compress](#the-emitted-configuration). It has the trim and the limiter, and the
> compressor settings as comments. Without the compressor, peaks can be far above your ceiling; every report says how far.

## Quick start

Run this from the top folder of the repository:

<!-- exit 0 -->
```sh
python3 -m garage_audio.dynamic_range_night_mode_engine --preset late_night_cinema_20lu_tamed
```

```text
Night mode: late_night_cinema (late_night_cinema_20lu_tamed)
  Usable window   20.0 dB, from 10 dB over the floor of 42 dBA to the ceiling of 72 dBA
  Compressor      threshold -28 dBFS, ratio 4.5, attack 10 ms, release 600 ms, makeup 0 dB
  Loudness range  20.0 -> 9.1 LU, fits the window
  Peak            85.0 -> 64.0 dBA, gain reduction -21.0 dB
  Ceiling trim    0.00 dB, final peak 64.0 dBA, ceiling met
  Quiet passages  52.0 dBA, 10.0 dB over the floor
  Flags           NIGHT_MODE_COMPRESSION_ACTIVE, WIDE_CINEMA_LRA_TAMED, ZERO_MAKEUP_CUT_ONLY_VERIFIED
  WARN: Without the compressor, as in the emitted YAML, and for transients shorter than the attack, peaks reach 85.0 dBA, above the ceiling of 72 dBA.
  dsp_linter      pass, 0 violations, 0 warnings
Read-only: nothing was changed and no sound was played.
```

The movie has a range of 20 LU, and its peaks would reach 85 dBA. With the compressor they stay at 64 dBA, and the quiet passages are still 10 dB over the noise.

| Option | Result |
|---|---|
| `--preset NAME` | Start from a preset. Other options replace its values |
| `--list-presets` | The presets |
| `--json` | The whole report as JSON, also for a refusal |
| `--emit-yaml` | Only the CamillaDSP configuration |

Without a preset, the options replace the defaults: a movie at -24 LUFS with 18 LU. Exit status: 0 for a safe result, 2 for a refusal or wrong arguments.

<!-- exit 0 -->
```sh
python3 -m garage_audio.dynamic_range_night_mode_engine --list-presets
```

```text
late_night_cinema_20lu_tamed    Movie with a loudness range of 20 LU, after the neighbors went to bed.
gentle_workshop_live_rock_12lu  Live rock recording in the evening, gently leveled and trimmed.
dialog_focus_sports_commentary  Sports commentary over a loud crowd, with a fan running.
daytime_streaming_pop_bypass    Streaming pop by day: nothing is compressed.
unsafe_positive_makeup_gain     REFUSED: asks for +6 dB of makeup gain.
unsafe_ceiling_below_floor      REFUSED: the ceiling is below the noise of the garage.
```

## What the loudness range is

EBU R128 describes a program with three numbers. Most loudness meters show all of them, such as the `ebur128` filter of FFmpeg.

| Number | Option | Meaning | Typical |
|---|---|---|---|
| Integrated loudness | `--program-lufs` | Average loudness of the whole program | -24 cinema, -18 live concert, -14 streaming pop |
| Loudness range (LRA) | `--program-lra-lu` | Distance between the quiet and the loud parts, without the most extreme ones | 4 to 8 LU pop, 15 to 22 LU movies |
| True peak | `--program-true-peak-dbfs` | Highest peak | -1 |

The LRA is about loudness over seconds, not about peaks. A movie with 20 LU has loud scenes that are 20 LU above the quiet ones, and single peaks far above that.

The room adds three more numbers, all in dBA at one place, with a sound level meter or phone app:

| Option | Meaning |
|---|---|
| `--ambient-floor-dba` | Noise of the garage with everything off but the usual fans, often 42 to 58 |
| `--neighbor-ceiling-dba` | The highest peak you allow late at night, often 68 to 80 |
| `--nominal-listening-dba` | Level at your seat while the program plays at its average loudness |

## Why compress, and why without makeup gain

A quiet passage should be 10 dB above the noise to be easy to follow. What is left up to the ceiling is the **usable window**: with a floor of 42 dBA and a ceiling of
72 dBA it is 72 - (42 + 10) = 20 dB. By day this is enough for most programs. At night the ceiling comes down, but the noise of the fridge does not.

- Turning everything down protects the neighbors, but the dialogue drowns in the noise.
- **Downward compression** turns down only what is loud. The quiet parts stay where they are.
- **Positive makeup gain**, which many compressors add on their own, lifts everything again. It brings the noise in the recording up, takes the headroom away, and a
  transient that is over before the attack comes out *louder* than without a compressor. So the makeup gain here is 0 dB, always. No option changes that.

If the quiet parts are too quiet, lower the noise first. [The noise floor advisor](noise-floor-advisor.md) helps with that.

## The modes

| Mode | Base ratio | Threshold | Attack | Release | For |
|---|---|---|---|---|---|
| `bypass` | 1 | not used | not used | not used | Daytime |
| `gentle_workshop` | 2 | at the program loudness | 20 ms | 250 ms | Music while you work |
| `dialog_focus` | 3.5 | 2 dB above it | 30 ms | 300 ms | Sports and talk: the voice is left alone, the crowd is not |
| `late_night_cinema` | 4.5 | 4 dB below it | 10 ms | 600 ms | Movies |

The threshold is held within -30 to -6 dBFS. `--threshold-dbfs`, `--ratio`, `--attack-ms` and `--release-ms` replace these values.

### Tuning attack and release

These are starting points. Trust your ears, and change one value at a time.

- **Attack** is how fast the level is turned down. A slow one, 20 to 30 ms, keeps the consonants of speech and the hit of a snare, so it sounds natural. A fast one catches
  more of an explosion, but below about 5 ms the sound gets dull.
- **Release** is how fast it comes back. If you hear the background "breathe" or pump after loud moments, make it longer. If a line after a bang is too quiet, make it shorter.
- What is over before the attack is hardly compressed. The model does not count this, so the calculated peak is for sounds that last longer than the attack.

## The model

With threshold T, ratio R and true peak P:

| Result | Formula |
|---|---|
| `usable_window_db` | max(0, ceiling - (floor + 10)) |
| `uncompressed_peak_spl_dba` | nominal level + (P - program loudness) |
| Loud end of the LRA | program loudness + LRA / 2, but at most P |
| Quiet end of the LRA | loud end - LRA |
| `max_gr_db` | -(1 - 1/R) * max(0, P - T) |
| `compressed_lra_lu` | B + (LRA - B) / R, where B is the part of the LRA below T |
| `recommended_trim_db` | -(compressed peak - ceiling), rounded away from 0 to 0.01 dB; 0 if the peak is within the ceiling |

**The ratio.** If the compressed range is wider than the window, the base ratio is raised to (LRA - B) / (window - B), rounded up to 0.01 and at most 6. If that is not
enough, the report says `DOES NOT FIT`. A ratio you state is used as it is, and bypass stays at 1. With a noisier garage, a window of 9 dB:

<!-- exit 0 -->
```sh
python3 -m garage_audio.dynamic_range_night_mode_engine --preset late_night_cinema_20lu_tamed --ambient-floor-dba 53
```

```text
Night mode: late_night_cinema (late_night_cinema_20lu_tamed)
  Usable window   9.0 dB, from 10 dB over the floor of 53 dBA to the ceiling of 72 dBA
  Compressor      threshold -28 dBFS, ratio 4.67, attack 10 ms, release 600 ms, makeup 0 dB
  Loudness range  20.0 -> 9.0 LU, fits the window
  Peak            85.0 -> 63.8 dBA, gain reduction -21.2 dB
  Ceiling trim    0.00 dB, final peak 63.8 dBA, ceiling met
  Quiet passages  52.0 dBA, -1.0 dB over the floor
  Flags           NIGHT_MODE_COMPRESSION_ACTIVE, WIDE_CINEMA_LRA_TAMED, NARROW_DYNAMIC_WINDOW_WARN, ZERO_MAKEUP_CUT_ONLY_VERIFIED
  WARN: Quiet passages are -1.0 dB over the ambient floor, less than 10 dB. Lower the noise; do not add makeup gain.
  WARN: Without the compressor, as in the emitted YAML, and for transients shorter than the attack, peaks reach 85.0 dBA, above the ceiling of 72 dBA.
  dsp_linter      pass, 0 violations, 0 warnings
Read-only: nothing was changed and no sound was played.
```

The ratio went from 4.5 to 4.67. The quiet passages are now too close to the noise, and no compressor can solve that.

**The trim.** If the compressed peaks are still above the ceiling, a cut after the compressor brings them down to it:

<!-- exit 0 -->
```sh
python3 -m garage_audio.dynamic_range_night_mode_engine --preset gentle_workshop_live_rock_12lu
```

```text
Night mode: gentle_workshop (gentle_workshop_live_rock_12lu)
  Usable window   20.0 dB, from 10 dB over the floor of 48 dBA to the ceiling of 78 dBA
  Compressor      threshold -18 dBFS, ratio 2, attack 20 ms, release 250 ms, makeup 0 dB
  Loudness range  12.0 -> 9.0 LU, fits the window
  Peak            89.0 -> 80.5 dBA, gain reduction -8.5 dB
  Ceiling trim    -2.50 dB, final peak 78.0 dBA, ceiling met
  Quiet passages  63.5 dBA, 15.5 dB over the floor
  Flags           NIGHT_MODE_COMPRESSION_ACTIVE, WIDE_CINEMA_LRA_TAMED, NEIGHBOR_CEILING_TRIM_APPLIED, ZERO_MAKEUP_CUT_ONLY_VERIFIED
  WARN: Without the compressor, as in the emitted YAML, and for transients shorter than the attack, peaks reach 86.5 dBA, above the ceiling of 78 dBA.
  dsp_linter      pass, 0 violations, 0 warnings
Read-only: nothing was changed and no sound was played.
```

The trim is at most 40 dB. If that is not enough, the report has `ceiling_met: false` and says `NOT MET`, still with exit status 0. Turn down the amplifier then.

### Flags

| Flag | When |
|---|---|
| `NIGHT_MODE_COMPRESSION_ACTIVE` | The ratio is above 1 |
| `COMPRESSION_BYPASSED` | The ratio is 1 |
| `WIDE_CINEMA_LRA_TAMED` | An LRA of 12 LU or more, with compression |
| `NEIGHBOR_CEILING_TRIM_APPLIED` | The trim is below 0 dB |
| `NARROW_DYNAMIC_WINDOW_WARN` | The usable window is below 15 dB |
| `ZERO_MAKEUP_CUT_ONLY_VERIFIED` | On every safe result: the emitted text was read back, can only cut, and passed the linter |

## The emitted configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.dynamic_range_night_mode_engine --preset gentle_workshop_live_rock_12lu --emit-yaml
```

```yaml
# Night mode, static worst case. Set the device names before use.
# THIS CONFIGURATION DOES NOT COMPRESS: the compressor is represented by its highest possible gain, 0 dB.
# Peaks reach 86.5 dBA with it, and 78.0 dBA with the compressor.
# The compressor, for the place of compressor_worst_case (times in seconds). dsp_linter fails a
# configuration with an active processor, because it cannot verify the level:
# processors:
#   night_compressor:
#     type: Compressor
#     parameters:
#       channels: 2
#       attack: 0.02
#       release: 0.25
#       threshold: -18.0
#       factor: 2.0
#       makeup_gain: 0.0
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    format: S32_LE
    device: "hw:CAPTURE_PLACEHOLDER"
  playback:
    type: Alsa
    channels: 2
    format: S32_LE
    device: "hw:PLAYBACK_PLACEHOLDER"
filters:
  compressor_worst_case:
    type: Gain
    parameters:
      gain: 0.0
  neighbor_ceiling_trim:
    type: Gain
    parameters:
      gain: -2.5
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0]
    names: [compressor_worst_case, neighbor_ceiling_trim, output_limiter]
  - type: Filter
    channels: [1]
    names: [compressor_worst_case, neighbor_ceiling_trim, output_limiter]
```

The [DSP linter](dsp-linter.md) cannot verify the level behind a processor, so it fails every configuration with an active compressor. The emitted one therefore
has the worst case of the compressor instead: a gain of 0 dB, which is the most that it can ever do. Then come the trim, if there is one, and the limiter as the last step.
It passes with 0 violations and 0 warnings.

This proves that nothing is boosted. It does **not** hold the ceiling: here the peaks reach 86.5 dBA without the compressor, and 78 dBA with it.

If you add the compressor from the comments:

- Put it where `compressor_worst_case` is, before the trim and the limiter. The linter will then fail the configuration, as explained above.
- The compressor of CamillaDSP follows the sum of both channels. The same signal on both reads 6 dB higher, so it starts up to 6 dB earlier than calculated here. Signals of
  opposite polarity cancel and are not compressed. The [compressor engine](dynamic-range-compressor-engine.md) explains this and has a complete configuration.
- Set your device names, check the file with `camilladsp --check`, and begin with the amplifier turned down.

To be sure of the ceiling even for short transients, turn down the amplifier until `static_peak_spl_dba` in the JSON report is within it.

## Safety bounds

Any of these is refused with exit status 2, and with a `NightModeError` in Python:

| Value | Accepted |
|---|---|
| `allow_positive_makeup_gain` | only `false` |
| `makeup_gain_db` | only 0. A negative one is refused too; the trim does that job |
| `ratio` | 1 to 20, and only 1 with `bypass` |
| `threshold_dbfs` | -30 to -6 dBFS |
| `attack_ms` | above 0, at most 1000 ms |
| `release_ms` | above 0, at most 5000 ms |
| `ambient_floor_dba` | 10 to 100 dBA |
| `neighbor_ceiling_dba` | above the ambient floor, at most 115 dBA |
| `nominal_listening_dba` | 30 to 115 dBA |
| `program_lufs` | -60 to 0 LUFS |
| `program_lra_lu` | 0 to 40 LU |
| `program_true_peak_dbfs` | not below `program_lufs`, at most 0 dBFS |
| `limiter_db` | -12 to -0.1 dBFS |
| `compression_mode` | one of the four modes |
| `sample_rate` | 44100, 48000, 88200, 96000, 176400 or 192000 |

Numbers that are not finite, and booleans in place of numbers, are refused as well.

<!-- exit 2 -->
```sh
python3 -m garage_audio.dynamic_range_night_mode_engine --preset unsafe_ceiling_below_floor
```

```text
REFUSED: neighbor_ceiling_dba: must be above ambient_floor_dba
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.dynamic_range_night_mode_engine --preset unsafe_positive_makeup_gain --json
```

```json
{
  "schema_version": 1,
  "kind": "dynamic_range_night_mode",
  "preset": "unsafe_positive_makeup_gain",
  "ok": false,
  "refused": true,
  "error": {
    "code": "unsafe_makeup_gain",
    "message": "allow_positive_makeup_gain: positive makeup gain is never allowed"
  },
  "safety_note": "Read-only: nothing was changed and no sound was played."
}
```

The ceiling of 115 dBA is a limit of this calculator and not a safe level for your ears. See the [hearing safety advisor](hearing-safety-advisor.md).

## From Python

```python
from garage_audio.dynamic_range_night_mode_engine import analyze

report = analyze('late_night_cinema_20lu_tamed', neighbor_ceiling_dba=70)
print(report['flags'], report['results']['final_peak_spl_dba'])
```

## Related pages

- [Dynamic range compressor engine](dynamic-range-compressor-engine.md): judges a compressor setting that you already have, with a soft knee
- [Acoustic leakage engine](acoustic-leakage-neighbor-engine.md): what arrives at the neighbors
- [Speech clarity advisor](speech-clarity-advisor.md): when the dialogue is hard to follow at any level
- [Safety invariants](guides/safety-invariants.md): read them before you load any configuration
