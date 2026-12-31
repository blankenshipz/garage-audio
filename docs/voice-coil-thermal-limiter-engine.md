# Voice-coil thermal limiter engine

A peak limiter does not stop a voice coil from burning out. This engine calculates how hot the coil gets over a session, and which cut keeps
it below its limit. The code is in `garage_audio/voice_coil_thermal_limiter_engine.py` (standard library only).

It is read-only: it plays nothing, opens no device and applies nothing. **It is a calculation from the values you type in, not a
measurement.** Read the [limits of the model](#limits-of-the-model) before you rely on it.

Related pages: the [thermal compression advisor](thermal-compression-advisor.md) feeds the hot resistance back into the heating, the
[driver excursion advisor](driver-excursion-advisor.md) covers what the cone can take, the [limiter advisor](limiter-advisor.md) sets peak
limits, and [gain staging](gain-staging.md) sets the levels before them.

## Why a peak limiter is not enough

A limiter looks at peaks, over milliseconds. A coil heats up with the average power, over seconds and minutes. The **crest factor** is the
distance between the two:

| Program | Crest factor | Average power at 1000 W peaks |
|---|---|---|
| Compressed EDM | 6 dB | 251 W |
| Rock | 10 dB | 100 W |
| Acoustic music | 14 dB | 40 W |

All three show the same peaks to the limiter, but the EDM heats the coil six times as much as the acoustic music. In a garage at 40 °C the coil
also starts 20 K closer to its limit than at 20 °C.

Lowering only the limiter does not solve this. If the program stays as loud, the limiter shaves off its peaks, the crest factor falls, and
the average falls by less than the limiter was lowered. See [using the protection](#using-the-protection).

**Power compression** is the early sign. Copper gains 0.393 % of resistance per kelvin, so a coil at 180 °C has 1.63 times its resistance at
20 °C and draws less power from the same voltage: 2.1 dB less. The music gets quieter, somebody turns it up, and the coil gets hotter still.

## The model

```text
delivered_peak_w = min(amp_max_watts, peak_power_rating_w) * 10^(trim_db / 10)
delivered_rms_w  = delivered_peak_w / 10^(program_crest_factor_db / 10)
P_th             = delivered_rms_w

R_th      = given, or (max_coil_temp_c - 25) / rms_power_rating_w
S(t)      = 0.7 * R_th * (1 - exp(-t / tau_coil)) + 0.3 * R_th * (1 - exp(-t / tau_magnet))
T_coil(t) = T_amb + P_th * S(t)
T_ss      = T_amb + P_th * R_th

R(T)           = R_0 * (1 + 0.00393 * (T_coil - 20))
compression_db = 10 * log10(R(T) / R_0)
```

The first stage is the coil, which heats up in seconds (`tau_coil_sec`, 20 s by default). The second is the magnet and the frame, which take
many minutes (`tau_magnet_sec`, 600 s by default). That is why a speaker can survive the first song and fail later in the session.

## Examples

Run every command from the root of the checkout. Without `--preset`, the acoustic rock preset is used.

### Compressed EDM in a hot garage

```sh
python3 -m garage_audio.voice_coil_thermal_limiter_engine --preset compressed_edm_hot_summer_overload; echo "exit $?"
```

```text
Voice-coil thermal limiter: compressed_edm_hot_summer_overload
  Flags              VOICE_COIL_THERMAL_OVERLOAD, HIGH_THERMAL_COMPRESSION_WARN, HOT_GARAGE_AMBIENT_DERATE, LOW_CREST_SUSTAINED_DUTY_WARN
  Session            180 min at 40 C, crest factor 5 dB
  Power              2000.0 W peak, 632.5 W average, rated 500 W
  Heating            176.0 C at 1 min, 214.4 C at 10 min, 235.9 C at 60 min
  Coil               236.1 C at the end, 236.1 C steady, limit 180 C
  Limit reached      after 1.2 min
  Resistance         4 ohm at 20 C, 7.40 ohm hot
  Compression        2.67 dB
  Recommended trim   -1.4627 dB (applied -1.4627 dB)
  Protection         limiter -2.4627 dBFS, gain -1.4627 dB
  With protection    180.0 C, 451.6 W average, 2.12 dB compression
exit 0
```

The amplifier is no larger than the peak rating of the driver, and still the coil passes its limit after a little more than a minute.

### Acoustic rock for two hours

```sh
python3 -m garage_audio.voice_coil_thermal_limiter_engine --preset acoustic_rock_2hr_safe_headroom; echo "exit $?"
```

```text
Voice-coil thermal limiter: acoustic_rock_2hr_safe_headroom
  Flags              THERMAL_MARGIN_SAFE
  Session            120 min at 24 C, crest factor 12 dB
  Power              250.0 W peak, 15.8 W average, rated 100 W
  Heating            41.0 C at 1 min, 45.8 C at 10 min, 48.4 C at 60 min
  Coil               48.4 C at the end, 48.4 C steady, limit 180 C
  Limit reached      never
  Resistance         8 ohm at 20 C, 8.89 ohm hot
  Compression        0.46 dB
  Recommended trim   0.0000 dB (applied 0.0000 dB)
  Protection         limiter -1.0000 dBFS, gain 0.0000 dB
  With protection    48.4 C, 15.8 W average, 0.46 dB compression
exit 0
```

### A large amplifier on a small speaker

```sh
python3 -m garage_audio.voice_coil_thermal_limiter_engine --preset oversized_amp_bookshelf_thermal_guard; echo "exit $?"
```

```text
Voice-coil thermal limiter: oversized_amp_bookshelf_thermal_guard
  Flags              VOICE_COIL_THERMAL_OVERLOAD
  Session            90 min at 26 C, crest factor 8 dB
  Power              300.0 W peak, 47.5 W average, rated 40 W
  Heating            164.9 C at 1 min, 202.8 C at 10 min, 210.2 C at 60 min
  Coil               210.2 C at the end, 210.2 C steady, limit 180 C
  Limit reached      after 3.0 min
  Resistance         6 ohm at 20 C, 10.49 ohm hot
  Compression        2.42 dB
  Recommended trim   -0.7788 dB (applied -0.7788 dB)
  Protection         limiter -1.7788 dBFS, gain -0.7788 dB
  With protection    180.0 C, 39.7 W average, 2.12 dB compression
exit 0
```

### The configuration

```sh
python3 -m garage_audio.voice_coil_thermal_limiter_engine --preset compressed_edm_hot_summer_overload --emit-yaml; echo "exit $?"
```

```text
# Voice-coil thermal protection. Not applied: review it and replace the device placeholders.
# Trim -1.4627 dB: limiter -1 -> -2.4627 dBFS, gain -1.4627 dB.
# The gain filter carries the whole trim, so the average power falls by the trim.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "channels": 2, "format": "S32_LE", "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "channels": 2, "format": "S32_LE", "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  thermal_trim: {"type": "Gain", "parameters": {"gain": -1.4627, "scale": "dB"}}
  thermal_limiter: {"type": "Limiter", "parameters": {"clip_limit": -2.4627, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["thermal_trim", "thermal_limiter"]}
exit 0
```

The text is printed only if `garage_audio.dsp_linter` finds no violation and no warning in it. The device names are placeholders. Your own
configuration needs its crossovers and high-passes too, so take over the filters rather than the whole file.

### A refused request

```sh
python3 -m garage_audio.voice_coil_thermal_limiter_engine --preset unsafe_session_300min_exceeds_4hr_cap; echo "exit $?"
```

```text
error: session_duration_min: must be at most 240 (the 4-hour play cap)
exit 2
```

With `--json`, a refusal is also a JSON object on the standard output, with `"ok": false`.

### Your own values

Every input has an option that replaces the value of the preset, such as `--ambient-temp-c`, `--program-crest-factor-db` or
`--session-duration-min`. `--help` lists them all.

```sh
python3 -m garage_audio.voice_coil_thermal_limiter_engine --preset pa_woofer_4hr_cap_moderate_compression --ambient-temp-c 38 --program-crest-factor-db 6; echo "exit $?"
```

```text
Voice-coil thermal limiter: pa_woofer_4hr_cap_moderate_compression (changed)
  Flags              VOICE_COIL_THERMAL_OVERLOAD, HOT_GARAGE_AMBIENT_DERATE, LOW_CREST_SUSTAINED_DUTY_WARN
  Session            240 min at 38 C, crest factor 6 dB
  Power              2400.0 W peak, 602.9 W average, rated 600 W
  Heating            134.1 C at 1 min, 162.4 C at 10 min, 189.5 C at 60 min
  Coil               193.7 C at the end, 193.7 C steady, limit 180 C
  Limit reached      after 30.6 min
  Resistance         8 ohm at 20 C, 13.46 ohm hot
  Compression        2.26 dB
  Recommended trim   -0.4010 dB (applied -0.4010 dB)
  Protection         limiter -1.4010 dBFS, gain -0.4010 dB
  With protection    180.0 C, 549.7 W average, 2.12 dB compression
exit 0
```

## Using the protection

The recommended trim is the smallest cut that keeps the coil at or below its limit until the end of the session. It is never above 0 dB. A
lower `requested_trim_db` replaces it, a higher one does not. The whole trim goes into a cut-only gain filter (`gain_db`) before the
limiter, so the average power, and with it the heat, falls by the trim whatever the program does. The limiter is also lowered by the same
trim, down to -12 dBFS at most, so that nobody gets the old peaks back. `source_reduction_db` is always 0: no separate source change is needed.

The trim has no reserve: it ends at `max_coil_temp_c`. Set that below the real limit of the coil if you want a margin.

## Flags

The flags describe the session without any trim. The exit status is 0 for every calculated session, so check the flags too.

| Flag | Condition |
|---|---|
| `VOICE_COIL_THERMAL_OVERLOAD` | The coil is above `max_coil_temp_c` at the end of the session |
| `HIGH_THERMAL_COMPRESSION_WARN` | The compression is 2.5 dB or more |
| `HOT_GARAGE_AMBIENT_DERATE` | The garage is at 35 °C or more |
| `LOW_CREST_SUSTAINED_DUTY_WARN` | The crest factor is 7 dB or less |
| `THERMAL_MARGIN_SAFE` | None of the others |

`time_to_limit_min` can be later than the end of the session. That is no overload, but the session must not get longer.

## Safety bounds

Anything outside is refused: exit status 2 on the command line, `VoiceCoilThermalLimiterError` (a `ValueError`) in Python.

| Input | Allowed |
|---|---|
| `session_duration_min` | above 0, at most 240 (**the 4-hour play cap**) |
| `rms_power_rating_w`, `amp_max_watts`, `nominal_impedance_ohm` | above 0 |
| `peak_power_rating_w` | at least `rms_power_rating_w` |
| `program_crest_factor_db` | 3 to 30 dB |
| `ambient_temp_c` | -40 to 70 °C |
| `max_coil_temp_c` | above `ambient_temp_c`, at most 260 °C |
| `coil_thermal_resistance_k_per_w`, `tau_coil_sec`, `tau_magnet_sec` | above 0 |
| `requested_trim_db` | -150 to 0 dB, never a boost |
| `limiter_dbfs` | -12 to -0.1 dBFS |
| `allow_thermal_overload` | never true |
| Every number | finite, and not a boolean |

## From Python

```python
from garage_audio import voice_coil_thermal_limiter_engine as engine

report = engine.analyze({
    'rms_power_rating_w': 200, 'peak_power_rating_w': 800, 'nominal_impedance_ohm': 8, 'amp_max_watts': 600,
    'program_crest_factor_db': 8, 'session_duration_min': 120, 'ambient_temp_c': 38,
})
print(report['flags'], report['coil_temp_c'], report['recommended_trim_db'])
```

## Limits of the model

- All of the power counts as heat, and the falling power of a hot coil is not fed back. Both err on the hot side.
- The input limiter is not credited, which errs on the hot side too.
- The session starts with everything at ambient temperature. After an earlier session the magnet is still warm, and the coil gets hotter.
- The crest factor is constant. A long passage that is denser than the stated value heats the coil more.
- The 70/30 split and the default time constants are typical assumptions, not data of your driver. The nominal impedance stands in for
  the resistance at 20 °C.
- An amplifier that clips has a lower crest factor than the music. Do not let it clip.
