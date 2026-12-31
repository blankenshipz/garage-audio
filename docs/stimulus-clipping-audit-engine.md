# Stimulus clipping audit engine

A sweep or an identify burst is the most dangerous thing an automated system plays: it is a steady signal, it goes straight to the
amplifiers, and nobody has a hand on the volume. This engine measures such a waveform **before** it is played and says whether it
may be. The code is in `garage_audio/stimulus_clipping_audit_engine.py` (standard library only).

It is read-only: it plays nothing, opens no device, uses no network, writes no file and applies nothing.

## Why audit every stimulus

- **Ceiling.** A level mistake of 20 dB is 100 times the power. Measurement signals stay at or below -12 dBFS. Identify bursts stay
  at or below -20 dBFS, because they go to one driver, perhaps a bare tweeter, and somebody may stand next to it.
- **Clipping.** A clipped sweep has harmonics that were not asked for. They reach the tweeter and spoil the measurement. Turning a
  clipped file down does not repair it.
- **DC offset.** DC makes no sound. It pushes the cone off center and heats the voice coil, and in a DC-coupled chain an amplifier
  passes it on.
- **Crest factor.** At the same peak, a square wave has twice the power of a sine. Dense, loud and long signals overheat a voice
  coil, even if the peak looks harmless.
- **Edges.** A signal that starts or stops with a jump makes a click with energy at all frequencies.

## Examples

List the presets:

```console
$ python3 -m garage_audio.stimulus_clipping_audit_engine --list-presets
safe_measurement_sine_sweep_minus15dbfs
safe_identify_burst_minus22dbfs
hot_clipped_sweep_blocked
dc_offset_fault_hazard
low_crest_square_thermal_hazard
unsafe_allow_above_ceiling
unsafe_identify_minus10dbfs
```

A sweep that may be played:

```console
$ python3 -m garage_audio.stimulus_clipping_audit_engine --preset safe_measurement_sine_sweep_minus15dbfs --json
{
  "schema_version": 1,
  "kind": "stimulus_clipping_audit",
  "preset": "safe_measurement_sine_sweep_minus15dbfs",
  "mode": "measurement",
  "sample_rate_hz": 48000,
  "sample_count": 48000,
  "duration_sec": 1.0,
  "peak_dbfs": -15.0,
  "rms_dbfs": -18.176771,
  "crest_factor_db": 3.176771,
  "dc_offset": -0.000228,
  "dc_offset_dbfs": -72.837207,
  "clipped_samples": 0,
  "max_consecutive_clipped": 0,
  "est_true_peak_dbfs": -14.898816,
  "first_sample": 0.0,
  "last_sample": 0.0,
  "ceiling_dbfs": -12.0,
  "required_trim_db": 0.0,
  "gain_db": 0.0,
  "limiter_dbfs": -12.0,
  "flags": [],
  "findings": [],
  "status": "pass",
  "playback_allowed": true,
  "applied": false,
  "live_sound_changed": false,
  "safety_note": "Read-only: nothing was played or changed. This judges the digital waveform only, not the gain of the amplifier or the limits of the speaker."
}
```

A sweep that may not. The command still ends with 0, because the audit itself worked:

```console
$ python3 -m garage_audio.stimulus_clipping_audit_engine --preset hot_clipped_sweep_blocked
hot_clipped_sweep_blocked: BLOCKED, playback NOT allowed
  measurement, 48000 Hz, 1 s
  peak 0.00 dBFS, true peak about 3.10 dBFS, ceiling -12 dBFS, trim -15.10 dB
  RMS -1.68 dBFS, crest factor 1.68 dB, DC offset -0.003176
  clipped samples 24699, longest run 447
  [block] CEILING_EXCEEDED_BLOCK_PLAYBACK: The peak is above the ceiling of this mode. Render it lower by required_trim_db.
  [block] CLIPPING_DETECTED: Samples are at full scale. Turning it down keeps the distortion: render it again.
Read-only: nothing was played or changed. This judges the digital waveform only, not the gain of the amplifier or the limits of the speaker.
```

The CamillaDSP configuration for an identify burst:

```console
$ python3 -m garage_audio.stimulus_clipping_audit_engine --preset safe_identify_burst_minus22dbfs --emit-yaml
# CamillaDSP stimulus safety path, identify, ceiling -20 dBFS. Not applied.
# The gain of -20 dB holds even a full-scale signal at or below the ceiling.
# The audited stimulus peaks at -22.00 dBFS and leaves at -42.00 dBFS.
# Replace both device placeholders before use.
title: "Stimulus safety path (identify)"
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
  stimulus_ceiling:
    type: Gain
    parameters:
      gain: -20.0
      scale: dB
      inverted: false
      mute: false
  safety_limiter:
    type: Limiter
    parameters:
      clip_limit: -12.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [stimulus_ceiling, safety_limiter]
```

A request for a higher ceiling ends with 2:

```console
$ python3 -m garage_audio.stimulus_clipping_audit_engine --preset unsafe_identify_minus10dbfs
error: ceiling_too_high: target_ceiling_dbfs: -10 dBFS is above the hard ceiling of -20 dBFS for identify
```

The command only knows the presets. Audit your own waveform from Python:

```python
from garage_audio.stimulus_clipping_audit_engine import audit_stimulus

report = audit_stimulus(samples, 48000, 'measurement')
if not report['playback_allowed']:
    raise SystemExit(report['flags'])
```

`samples` is a list of floats from -1.0 to +1.0. For signed integers, add `pcm_bits=16`, `24` or `32`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | The stimulus was audited, **also if it is blocked**. A script must read `playback_allowed`, not only the exit code |
| 2 | Refused or invalid: an unsafe request, an unknown preset or option, or `--emit-yaml` for a blocked stimulus |

An error is one line on stderr with a stable code. With `--json`, a refused preset also gives a JSON object with `error.code` on
stdout. Wrong usage of the options gives only the line on stderr.

## Flags

| Flag | Condition | Effect |
|---|---|---|
| `CEILING_EXCEEDED_BLOCK_PLAYBACK` | Sample peak or estimated true peak above the ceiling | Blocks |
| `CLIPPING_DETECTED` | Any sample at 0.9999 or more | Blocks |
| `DC_OFFSET_SPEAKER_HAZARD` | Mean of 0.005 or more, either sign | Blocks |
| `LOW_CREST_THERMAL_HAZARD` | Crest factor below 4 dB, RMS above -18 dBFS and longer than 10 s, all three | Blocks |
| `EXCESSIVE_STIMULUS_DURATION` | Longer than 60 s | Warns |
| `HARD_START_STOP_CLICK_RISK` | First or last sample at 0.05 or more | Warns |

`status` is `pass`, `warning` or `blocked`. A sine sweep has a crest factor of about 3 dB, so one that is longer than 10 s has to stay
at or below -18 dBFS RMS, which is a peak of about -15 dBFS.

## Figures

- Levels are `20 * log10(value)`, with a floor of -200 dBFS for silence. RMS is that of the whole waveform, with its gaps. A sine
  has a crest factor of 3.01 dB, a square wave 0 dB.
- `est_true_peak_dbfs` estimates the peak between the samples: 4x oversampling with a windowed sinc over 12 samples. It is never below
  `peak_dbfs`. At 48 kHz it is within about 0.2 dB for steady tones up to 18 kHz, and can read up to about 0.5 dB low
  above that. Keep a margin of 0.5 dB to the ceiling.
- `required_trim_db` is `min(0, ceiling_dbfs - max(peak_dbfs, est_true_peak_dbfs))`. It is never positive. Render a clean but hot
  stimulus lower by this much and audit it again. It does not repair clipping or DC.
- `duration_sec` comes from the number of samples. State a longer one for a stimulus that is repeated; a shorter one is refused.

## Safety bounds

These requests are refused with exit code 2, or with `StimulusAuditError` in Python:

| Request | Code |
|---|---|
| `allow_clipping` or `allow_above_ceiling` | `allow_clipping_refused`, `allow_above_ceiling_refused` |
| A ceiling above -12 dBFS (`measurement`) or -20 dBFS (`identify`) | `ceiling_too_high` |
| A mode other than these two | `invalid_mode` |
| A gain above 0 dB | `positive_gain_refused` |
| A limiter outside of -12.0 to -0.1 dBFS | `limiter_out_of_range` |
| Fewer than 16 samples | `waveform_too_short` |
| NaN or infinity | `non_finite_samples` |
| A sample outside of full scale | `sample_out_of_range` |
| A sample rate other than 44100, 48000, 88200, 96000, 176400 or 192000 Hz | `invalid_sample_rate` |
| A duration of 0 or less, or above 120 s | `invalid_duration` |
| A stated duration shorter than the samples | `duration_mismatch` |
| An unknown field or preset | `unknown_field`, `unknown_preset` |
| A configuration for a blocked stimulus | `stimulus_blocked` |

## The CamillaDSP configuration

It has one gain and one limiter for both channels. The gain **equals the ceiling**: even a file with samples at full scale, played by
mistake, leaves at or below -12 or -20 dBFS. The audited stimulus is therefore lowered too; the comment at the top gives the level
that comes out. Allow for this when you calculate SPL. `gain_db` adds a further cut, but does not unblock a hot file.

A blocked stimulus gets no configuration, not even a trimmed one. The [DSP linter](dsp-linter.md) checks every configuration before
it is printed, and one with a violation or a warning is refused. Replace both device placeholders before use. For a bi-amped
speaker, this does not replace the high-pass of the tweeter: see the [crossover designer](crossover-designer-engine.md).

## Limits

`playback_allowed` judges the digital waveform only. It does not know the gain of the amplifier, the power rating of the speaker or
who is in the room. Silence inside a waveform lowers its RMS level, so audit a long dense part on its own as well. Start with the amplifier
turned down, and see the [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md), the
[thermal compression advisor](thermal-compression-advisor.md) and the [microphone calibration engine](mic-calibration-engine.md).
