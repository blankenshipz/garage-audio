# Measurement sweep validity engine

An EQ is only as good as the sweep behind it. In a concrete garage the fan rumbles, the door buzzes and the room rings, and all of that ends up in the
curve. This engine looks at one finished measurement, for example from a UMIK-1, and says **which octave bands an EQ may trust**, which it must leave
alone, and what to change before the next sweep. The code is in `garage_audio/measurement_sweep_validity_engine.py` (standard library only).

It is read-only: it plays and records nothing, opens no device and applies nothing. It calculates only from the values you give it.

## A clean sweep in a noisy garage

1. **Make it quiet.** Switch off the fan, compressor, fridge and HVAC, and close the door. This helps more than anything below.
2. **Record the noise floor** per octave band, with the microphone in its final place and nothing playing.
3. **Play one sweep**, at -12 dBFS at the very most. Start much lower, wear ear protection and stop at once if a driver scrapes or smells.
4. **Read the peak of the microphone input.** It must stay below -1 dBFS; about -14 dBFS is a good value.
5. **Run this engine.** Follow its advice, measure again, and EQ only the bands it trusts.

## Commands

| Option | Prints |
|---|---|
| `--preset NAME` | The report of a preset |
| `--json` | The same as JSON, with every input, band, mask reason and flag |
| `--emit-yaml` | Only the CamillaDSP configuration for the next sweep |
| `--list-presets` | All presets; with `--json` as JSON |

For your own measurement give the values as options. `--help` lists all of them. They also change single values of a preset. `--band` is
`HZ:SWEEP_SPL:NOISE_SPL:THD_PCT`, once per band, and replaces all bands of a preset.

**Exit status:** 0 if the analysis finished, 2 if the input is unsafe, unusable or an unknown preset. A sweep that has to be taken again is a finished
analysis with status 0, so a script must read `verdict` and `eq_trusted`, not only the status.

```console
$ python3 -m garage_audio.measurement_sweep_validity_engine --list-presets
quiet_garage_umik1_clean_valid             Quiet garage, fans off, 10 s sweep: every band can be used
hvac_rumble_low_snr_sub_masked_avg_needed  Rumble of the HVAC masks the two lowest bands: average more sweeps
garage_door_buzz_thd_masked_partial        The garage door buzzes at 63 and 125 Hz: those bands are masked
ported_sub_quiet_night_averaged_valid      Ported subwoofer tuned to 30 Hz, 4 averages at a low level
clipped_mic_and_short_sweep_invalid        The microphone clipped and the sweep is too short for the room: measure again
unsafe_sweep_minus6dbfs_ceiling_violation  REFUSED: a sweep at -6 dBFS
unsafe_identify_minus10dbfs_violation      REFUSED: speaker identification at -10 dBFS
```

## More averages, not more level

```console
$ python3 -m garage_audio.measurement_sweep_validity_engine --preset hvac_rumble_low_snr_sub_masked_avg_needed
hvac_rumble_low_snr_sub_masked_avg_needed: PARTIAL_MASKED_FOR_EQ
  Sweep -18 dBFS, 10 s (at least 2.5 s), 1 average(s), microphone peak -14 dBFS
  Band Hz  raw SNR  effective   THD %  EQ
     31.5     14.0       14.0     3.2  MASKED LOW_SNR
       63     18.0       18.0     2.1  MASKED LOW_SNR
      125     27.0       27.0     1.2  trusted
      250     34.0       34.0     0.8  trusted
      500     39.0       39.0     0.5  trusted
     1000     42.0       42.0     0.4  trusted
     2000     45.0       45.0     0.4  trusted
     4000     47.0       47.0     0.5  trusted
     8000     47.0       47.0     0.6  trusted
  Trusted: 7 of 9 bands
  Recommended averages: 13 (worst band 31.5 Hz)
  [WARN] LOW_SNR_BANDS_MASKED_WARN: Less than 20 dB of SNR at 31.5, 63 Hz: do not EQ there. Use 13 synchronous averages. Never raise the sweep above -12 dBFS.
  [PASS] MEASUREMENT_CEILINGS_VERIFIED: Sweep -18 dBFS (ceiling -12), identify -20 dBFS (ceiling -20).
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The rumble leaves only 14 dB at 31.5 Hz. The obvious fix is to turn the sweep up, and it is the wrong one: 11 dB more is over twelve times the power
into the voice coil, it makes the door rattle, and it can clip the microphone. The ceiling of -12 dBFS is never lifted.

Averaging gives the same 11 dB without any extra level. The sweeps add in step, and random noise does not, so N sweeps gain `10 * log10(N)` dB:

| Sweeps | 1 | 2 | 4 | 10 | 16 |
|---|---|---|---|---|---|
| Gain in SNR | 0 dB | 3.0 dB | 6.0 dB | 10.0 dB | 12.0 dB |

With the 13 averages it asks for, all bands are trusted:

```console
$ python3 -m garage_audio.measurement_sweep_validity_engine --preset hvac_rumble_low_snr_sub_masked_avg_needed --synchronous-averages 13
hvac_rumble_low_snr_sub_masked_avg_needed: VALID_FOR_EQ
  Sweep -18 dBFS, 10 s (at least 2.5 s), 13 average(s), microphone peak -14 dBFS
  Band Hz  raw SNR  effective   THD %  EQ
     31.5     14.0       25.1     3.2  trusted
       63     18.0       29.1     2.1  trusted
      125     27.0       38.1     1.2  trusted
      250     34.0       45.1     0.8  trusted
      500     39.0       50.1     0.5  trusted
     1000     42.0       53.1     0.4  trusted
     2000     45.0       56.1     0.4  trusted
     4000     47.0       58.1     0.5  trusted
     8000     47.0       58.1     0.6  trusted
  Trusted: 9 of 9 bands
  Recommended averages: 13 (worst band 31.5 Hz)
  [PASS] SWEEP_VALID_ALL_BANDS_TRUSTED: Every measured band can be used for EQ.
  [PASS] MEASUREMENT_CEILINGS_VERIFIED: Sweep -18 dBFS (ceiling -12), identify -20 dBFS (ceiling -20).
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The advice aims at 25 dB in the worst band, 5 dB more than needed. It is a total, not a number of extra sweeps, and it stops at 16: if that is not enough,
quieten the room.

This only works if the sweeps are averaged **synchronously**, as aligned impulse responses or recordings. A USB microphone has a clock of its own, so use a
timing reference or one long recording of repeated sweeps. Averaging finished magnitude curves does not lower the noise floor like this. A steady
hum that happens to be in step with the sweeps does not average out either.

## Rattle of the garage door

```console
$ python3 -m garage_audio.measurement_sweep_validity_engine --preset garage_door_buzz_thd_masked_partial
garage_door_buzz_thd_masked_partial: PARTIAL_MASKED_FOR_EQ
  Sweep -18 dBFS, 10 s (at least 2.5 s), 1 average(s), microphone peak -14 dBFS
  Band Hz  raw SNR  effective   THD %  EQ
     31.5     28.0       28.0     4.1  trusted
       63     38.0       38.0    14.5  MASKED HIGH_THD
      125     44.0       44.0     8.2  MASKED HIGH_THD
      250     46.0       46.0     1.9  trusted
      500     48.0       48.0     0.9  trusted
     1000     49.0       49.0     0.6  trusted
     2000     51.0       51.0     0.5  trusted
     4000     52.0       52.0     0.5  trusted
     8000     51.0       51.0     0.6  trusted
  Trusted: 7 of 9 bands
  Recommended averages: 1 (worst band 31.5 Hz)
  [WARN] RATTLE_OR_DISTORTION_THD_MASKED_WARN: More than 5 % THD at 63, 125 Hz: do not EQ there. Find what buzzes, such as the garage door, and fix it; averaging does not help.
  [PASS] MEASUREMENT_CEILINGS_VERIFIED: Sweep -18 dBFS (ceiling -12), identify -20 dBFS (ceiling -20).
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A door panel, a shelf or a loose tool buzzes at harmonics of the note that shakes it. The analyzer shows this as distortion: a high THD in one
or two bass bands, while the neighbours are clean. Above 5 % the band is masked, because an EQ would chase the buzz and not the loudspeaker.

- The SNR of those bands is excellent here. A good SNR does not clear a band.
- Averaging does not help: the buzz comes back the same way in every sweep.
- Play a quiet tone in the masked band and touch the door, shelves and lamps until it stops. Then fix that part and measure again.
- If nothing buzzes, the driver itself distorts: lower the level.
- In a band with a low SNR, the THD reading is mostly noise. Fix the SNR first.

## Clipping and sweeps that are too short

```console
$ python3 -m garage_audio.measurement_sweep_validity_engine --preset clipped_mic_and_short_sweep_invalid
clipped_mic_and_short_sweep_invalid: INVALID_RETAKE_SWEEP
  Sweep -18 dBFS, 1.5 s (at least 3.5 s), 1 average(s), microphone peak -0.2 dBFS
  Band Hz  raw SNR  effective   THD %  EQ
     31.5     28.0       28.0     3.2  MASKED MIC_CLIPPED, SWEEP_TOO_SHORT
       63     38.0       38.0     2.1  MASKED MIC_CLIPPED, SWEEP_TOO_SHORT
      125     44.0       44.0     1.2  MASKED MIC_CLIPPED, SWEEP_TOO_SHORT
      250     46.0       46.0     0.8  MASKED MIC_CLIPPED, SWEEP_TOO_SHORT
      500     48.0       48.0     0.5  MASKED MIC_CLIPPED, SWEEP_TOO_SHORT
     1000     49.0       49.0     0.4  MASKED MIC_CLIPPED, SWEEP_TOO_SHORT
     2000     51.0       51.0     0.4  MASKED MIC_CLIPPED, SWEEP_TOO_SHORT
     4000     52.0       52.0     0.5  MASKED MIC_CLIPPED, SWEEP_TOO_SHORT
     8000     51.0       51.0     0.6  MASKED MIC_CLIPPED, SWEEP_TOO_SHORT
  Trusted: 0 of 9 bands
  Recommended averages: 1 (worst band 31.5 Hz)
  [FAIL] MIC_ADC_CLIPPING_DETECTED: The microphone peaked at -0.2 dBFS; it must stay below -1 dBFS. Lower the microphone gain or the sweep level and measure again.
  [FAIL] SWEEP_WRAPAROUND_TOO_SHORT: The sweep of 1.5 s is too short for an RT60 of 1.4 s. Use at least 3.5 s.
  [PASS] MEASUREMENT_CEILINGS_VERIFIED: Sweep -18 dBFS (ceiling -12), identify -20 dBFS (ceiling -20).
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

**Clipping.** From a peak of -1 dBFS the engine takes the recording as clipped. That damages the whole curve, also the bands that look fine, so none is
trusted. Lower the microphone gain or the sweep level. Do not normalize the file: that hides the clipping and does not repair it.

**Length.** A log sweep passes the bass first, and the room keeps ringing after the sweep has moved on. If the sweep and its recording window are too short,
the tail wraps around into the start of the impulse response and shows up as ripples that are not there. The sweep needs at least
`max(2.0, 2.5 * RT60)` seconds. A bare concrete garage with an RT60 of 1.4 s needs 3.5 s. Longer is fine and also puts more energy into every band.

## How it decides

| Value | Formula |
|---|---|
| `raw_snr_db` | `sweep_spl_db - noise_floor_spl_db` |
| `effective_snr_db` | `raw_snr_db + 10 * log10(synchronous_averages)` |
| `min_sweep_duration_s` | `max(2.0, 2.5 * room_rt60_s)` |
| `recommended_averages` | `ceil(10 ** ((25.0 - raw_snr_db) / 10))` for the band with the lowest raw SNR, from 1 to 16 |

A band has `eq_trusted: true` only without any of these mask reasons:

| Mask reason | When |
|---|---|
| `LOW_SNR` | `effective_snr_db` below 20 dB |
| `HIGH_THD` | `thd_pct` above 5 % |
| `MIC_CLIPPED` | `mic_peak_input_dbfs` of -1.0 or higher |
| `SWEEP_TOO_SHORT` | `sweep_duration_s` below the minimum |

| Verdict | When | What to do |
|---|---|---|
| `VALID_FOR_EQ` | All bands are trusted | EQ, with cuts |
| `PARTIAL_MASKED_FOR_EQ` | At least 50 % of the bands are trusted | EQ the trusted bands only |
| `INVALID_RETAKE_SWEEP` | Clipped, too short, or less than 50 % trusted | Fix the cause and measure again |

| Flag | Meaning |
|---|---|
| `SWEEP_VALID_ALL_BANDS_TRUSTED` | Every measured band can be used |
| `LOW_SNR_BANDS_MASKED_WARN` | Bands with a low SNR; says how many averages to use |
| `RATTLE_OR_DISTORTION_THD_MASKED_WARN` | Bands with more than 5 % THD |
| `MIC_ADC_CLIPPING_DETECTED` | The microphone input clipped |
| `SWEEP_WRAPAROUND_TOO_SHORT` | The sweep is too short for the room |
| `MEASUREMENT_CEILINGS_VERIFIED` | Both levels are within their ceilings; on every result that is not refused |

The verdict counts only the bands you give. Those that are missing are in `bands_not_measured`: never EQ them.

## Configuration for the next sweep

```console
$ python3 -m garage_audio.measurement_sweep_validity_engine --preset ported_sub_quiet_night_averaged_valid --emit-yaml
# Cut-only measurement preparation: ported_sub_quiet_night_averaged_valid
# Verdict of the sweep that was analysed: VALID_FOR_EQ
# Bands trusted for EQ, Hz: 31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000
# For a full-scale sweep file: the gain brings it to -26 dBFS.
# Replace both device names, and set the format and channel counts of your interface.
# Never raise the gain above -12 dB, and never remove the high-pass or the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  subsonic_highpass: {"type": "Biquad", "parameters": {"type": "Highpass", "freq": 22.5, "q": 0.7071}}
  sweep_ceiling_guard: {"type": "Gain", "parameters": {"gain": -26.0, "inverted": false, "mute": false}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["subsonic_highpass", "sweep_ceiling_guard", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["subsonic_highpass", "sweep_ceiling_guard", "limiter"]}
```

Both outputs get a subsonic high-pass, a gain and the limiter as the last filter. **Use a full-scale sweep file:** the gain is the sweep level, so no file
can get louder than that. If your tool already lowers the sweep, both cuts add up and it plays quieter than planned.

The high-pass is at 18 Hz, or for a ported enclosure at `max(18, 0.75 * fb_hz)`, unless you give a higher corner. It is part of what you
measure. The text is read back and must pass the [DSP linter](guides/camilladsp-safety-linting-guide.md) with 0 violations and 0 warnings, or nothing is
printed. It is a stereo configuration without a crossover: do not use it for bi-amped speakers.

## Hard safety bounds

```console
$ python3 -m garage_audio.measurement_sweep_validity_engine --preset unsafe_sweep_minus6dbfs_ceiling_violation
error: sweep_level_dbfs: -6 dBFS is above the hard measurement ceiling of -12 dBFS. Use synchronous averages for more SNR, never more level
```

```console
$ python3 -m garage_audio.measurement_sweep_validity_engine --preset unsafe_identify_minus10dbfs_violation
error: identify_level_dbfs: -10 dBFS is above the hard direct-identify ceiling of -20 dBFS
```

Any of these is refused with exit status 2, and with a `SweepValidityError` in Python:

- `sweep_level_dbfs` above -12 or below -60
- `identify_level_dbfs` above -20
- `allow_unsafe_sweep_level` or `allow_clipped_measurement` set to true
- `synchronous_averages` that is not a whole number from 1 to 64
- `sweep_duration_s` of 0 or less, or above 60; `room_rt60_s` of 0 or less, or above 5
- `limiter_db` outside -12.0 to -0.1
- an unknown `enclosure_type`, a ported one without `fb_hz`, or a sealed one with it
- `sub_hpf_hz` below 18 Hz, below `0.75 * fb_hz` for a ported enclosure, or above 200 Hz
- no bands, a band that is not one of the nine, given twice or incomplete, or a negative `thd_pct`
- values that are not finite numbers, and unknown fields

## From Python

```python
from garage_audio.measurement_sweep_validity_engine import analyze

report = analyze({
    'sweep_level_dbfs': -18.0, 'mic_peak_input_dbfs': -14.0, 'sweep_duration_s': 10.0, 'room_rt60_s': 1.2,
    'synchronous_averages': 4,
    'octave_bands': {63: {'sweep_spl_db': 80, 'noise_floor_spl_db': 62, 'thd_pct': 2.1},
                     125: {'sweep_spl_db': 82, 'noise_floor_spl_db': 50, 'thd_pct': 1.2}}})
print(report['verdict'], [band['freq_hz'] for band in report['bands'] if band['eq_trusted']])
```

`octave_bands` can also be a list of objects with `freq_hz`. The bands are 31.5, 63, 125, 250, 500, 1000, 2000, 4000 and 8000 Hz. Give the sweep and the noise
in the same bandwidth, and for a single sweep: the engine adds the gain of the averages itself.

## Related pages

- [Sweep advisor](sweep-advisor.md): plan the level and length before you play anything
- [Noise floor advisor](noise-floor-advisor.md) and [ambient noise floor engine](ambient-noise-floor-engine.md): what the background noise hides
- [Microphone calibration engine](mic-calibration-engine.md): calibration files and the SPL reference
- [Multi-mic spatial averaging engine](multi-mic-spatial-averaging-engine.md): several positions, once every sweep is valid
- [Safety invariants](guides/safety-invariants.md): the limits that nothing lifts
