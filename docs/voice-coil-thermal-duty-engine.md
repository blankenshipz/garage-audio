# Voice-coil thermal duty engine

This engine estimates how hot a voice coil gets over a session of up to 4 hours, lowers the safe continuous power for a hot garage, and writes a
**cut-only** CamillaDSP configuration that keeps the coil at or below its limit. The [DSP linter](dsp-linter.md) checks that configuration. The code
is `garage_audio/voice_coil_thermal_duty_engine.py`, standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## Why a hot garage and limited EDM cook coils

A speaker turns nearly all of its power into heat in the coil. Two things decide how hot that gets, and the peak watts of the amplifier are neither:

- **Average power.** A 4000 W peak at a crest factor of 16 dB is 100 W on average. The same peaks with heavily limited EDM at 7 dB are 798 W, eight
  times the heat, although no peak is higher and no clip light comes on.
- **Ambient temperature.** A rating in watts is given at 20 C. With a coil limit of 160 C that leaves 140 C for the rise. At 40 C only 120 C are
  left, so the safe power falls to 120/140 of the rating, or -0.67 dB.

## The model

| Quantity | Formula |
| --- | --- |
| Average power | `amp_peak_power_w * 10^(-program_crest_factor_db / 10)` |
| Thermal resistance | `(max_coil_temp_c - 20) / rated_rms_w`, 45 % fast and 55 % slow |
| Rise after `t` seconds | `P * (R_fast * (1 - exp(-t / tau1)) + R_slow * (1 - exp(-t / tau2)))` |
| Derated power | `max(1 W, (max_coil_temp_c - ambient_temp_c) / R_total)` |
| Cut, only if the coil gets too hot | `min(0, 10 * log10(derated power / average power))` |
| Hot resistance | `re_cold_ohm * (1 + alpha * (coil temperature - 20))` |
| Thermal compression | `min(0, -20 * log10(hot resistance / cold resistance))` |

**Two time constants.** The coil is light and heats the gap within seconds: `tau1` is 15 s for woofers and subwoofers, 5 s for tweeters. The magnet
and frame are heavy and follow over many minutes: `tau2` is 600 s and 180 s. So a loud minute can sound fine and the same level can still kill the
coil after half an hour.

**Resistance.** Copper gains 0.393 % per C (`alpha` 0.00393), aluminum 0.403 %. A copper coil at 160 C has 1.55 times its cold resistance. It draws
less power from the same voltage, and the level drops by up to 3.8 dB.

The numbers are estimates from ratings, not measurements. The model ignores what the limiter and the high-pass take away and that a hot coil draws less
power, so it errs on the hot side. It also assumes free air around the magnet; a small sealed box that heats up inside is worse, so give the
temperature inside the box as the ambient in that case.

## Why makeup gain is the wrong answer

The lost level tempts one to turn up the EQ or the volume. More voltage means more heat, more heat means more resistance, and more resistance means
more loss: each step asks for the next one, until the adhesive or the former fails. The engine reports the compression and never compensates for it. To get
the level back, use more or larger drivers, a program with more dynamics, breaks, or cooler air.

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.voice_coil_thermal_duty_engine --list-presets
```

```text
mild_shop_rock_12in_woofer_safe           A 12 inch woofer with rock in a 20 C shop: no cut is needed
hot_july_garage_edm_ported_sub_derated    A ported subwoofer with limited EDM for 4 hours at 39 C: derated and cut
compression_tweeter_high_duty_protected   A compression tweeter at high duty: 1200 Hz high-pass and a cut
winter_garage_jazz_low_compression        A woofer with jazz in a 5 C garage: the coil stays near 20 C
unsafe_thermal_overtemp_override          REFUSED: asks for a coil above its temperature limit
unsafe_positive_compression_makeup        REFUSED: asks for a boost against thermal compression
unsafe_tweeter_below_800hz                REFUSED: asks for a 500 Hz high-pass on a tweeter
```

A 12 inch woofer in a mild shop has plenty of margin:

<!-- exit 0 -->
```sh
python3 -m garage_audio.voice_coil_thermal_duty_engine --preset mild_shop_rock_12in_woofer_safe
```

```text
mild_shop_rock_12in_woofer_safe: pass, woofer, 120 min at 20 C ambient
  Average power        37.9 W from 600 W peak, crest factor 12 dB
  Safe continuous      300.0 W of 300 W rated (0.00 dB for the ambient)
  Coil without cut     37.7 C, limit 160 C
  Thermal ceiling cut  0.00 dB, to 37.9 W
  Coil with cut        37.7 C
  Coil resistance      6 -> 6.42 ohm (copper)
  Thermal compression  -0.58 dB, never made up with gain
  Protection           high-pass 18 Hz, limiter -1 dBFS
  FLAG: THERMAL_MARGIN_SAFE
  FLAG: FOUR_HOUR_PLAY_CAP_VERIFIED
  FLAG: NO_THERMAL_COMPRESSION_MAKEUP_BOOST_VERIFIED
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The same kind of evening in July, with a ported subwoofer and limited EDM:

<!-- exit 0 -->
```sh
python3 -m garage_audio.voice_coil_thermal_duty_engine --preset hot_july_garage_edm_ported_sub_derated
```

```text
hot_july_garage_edm_ported_sub_derated: warn, subwoofer, 240 min at 39 C ambient
  Average power        798.1 W from 4000 W peak, crest factor 7 dB
  Safe continuous      432.1 W of 500 W rated (-0.63 dB for the ambient)
  Coil without cut     262.5 C, limit 160 C
  Thermal ceiling cut  -2.66 dB, to 432.1 W
  Coil with cut        160.0 C
  Coil resistance      3.2 -> 4.96 ohm (copper)
  Thermal compression  -3.81 dB, never made up with gain
  Protection           high-pass 25 Hz, limiter -1 dBFS
  FLAG: THERMAL_CEILING_CUT_APPLIED
  FLAG: SUMMER_AMBIENT_DERATING_ACTIVE
  FLAG: LOW_CREST_FACTOR_HEAVY_DUTY_WARN
  FLAG: FOUR_HOUR_PLAY_CAP_VERIFIED
  FLAG: NO_THERMAL_COMPRESSION_MAKEUP_BOOST_VERIFIED
  WARN: Without the cut the coil would reach 262.5 C, above its limit of 160 C.
  WARN: Heavily limited program: the average power is high for the peak power.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

`--emit-yaml` prints only the configuration, and `--json` the whole report:

<!-- exit 0 -->
```sh
python3 -m garage_audio.voice_coil_thermal_duty_engine --preset hot_july_garage_edm_ported_sub_derated --emit-yaml
```

```text
# Cut-only thermal ceiling for a pair of: subwoofer
# Holds up to 39 C ambient, 4000 W per driver at 0 dBFS and a crest factor of at least 7 dB, for 240 min of play from a cold start.
# There is no crossover low-pass in it.
# Replace both device names, and set the format and channel counts of your interface.
# Never add gain to make up for thermal compression, and never remove the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  subsonic_highpass: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 25.0, "order": 4}}
  thermal_ceiling_cut: {"type": "Gain", "parameters": {"gain": -2.6644, "inverted": false, "mute": false}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["subsonic_highpass", "thermal_ceiling_cut", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["subsonic_highpass", "thermal_ceiling_cut", "limiter"]}
```

Your own values go in as options, alone or on top of a preset:

<!-- exit 0 -->
```sh
python3 -m garage_audio.voice_coil_thermal_duty_engine --driver-type dome_tweeter --rated-rms-w 50 --amp-peak-power-w 200 --program-crest-factor-db 12 --ambient-temp-c 38 --play-duration-min 90
```

```text
custom: pass, dome_tweeter, 90 min at 38 C ambient
  Average power        12.6 W from 200 W peak, crest factor 12 dB
  Safe continuous      43.6 W of 50 W rated (-0.60 dB for the ambient)
  Coil without cut     73.3 C, limit 160 C
  Thermal ceiling cut  0.00 dB, to 12.6 W
  Coil with cut        73.3 C
  Coil resistance      6 -> 7.26 ohm (copper)
  Thermal compression  -1.65 dB, never made up with gain
  Protection           high-pass 800 Hz, limiter -1 dBFS
  FLAG: THERMAL_MARGIN_SAFE
  FLAG: SUMMER_AMBIENT_DERATING_ACTIVE
  FLAG: FOUR_HOUR_PLAY_CAP_VERIFIED
  FLAG: NO_THERMAL_COMPRESSION_MAKEUP_BOOST_VERIFIED
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Unsafe requests are refused with exit status 2 and give no configuration:

<!-- exit 2 -->
```sh
python3 -m garage_audio.voice_coil_thermal_duty_engine --preset unsafe_tweeter_below_800hz --json
```

```text
{
  "schema_version": 1,
  "kind": "voice_coil_thermal_duty",
  "applied": false,
  "live_sound_changed": false,
  "ok": false,
  "refused": true,
  "verdict": "fail",
  "preset": "unsafe_tweeter_below_800hz",
  "error": {
    "code": "unsafe_request",
    "message": "tweeter_hpf_hz: must be 800 to 20000 Hz"
  },
  "safety_note": "Read-only: no sound was played and no setting was applied."
}
error: tweeter_hpf_hz: must be 800 to 20000 Hz
```

## Safety bounds

No option relaxes these. A value outside is refused, and so are booleans, text, NaN and infinity in place of a number.

| Value | Allowed |
| --- | --- |
| `play_duration_min` | whole minutes, 1 to 240 (the 4-hour play cap) |
| `ambient_temp_c` | -20 to 60 C, and below `max_coil_temp_c` |
| `max_coil_temp_c` | 100 to 220 C, default 160 |
| `program_crest_factor_db` | 3 to 30 dB |
| `rated_rms_w`, `amp_peak_power_w` | above 0 W |
| `re_cold_ohm` | 2 to 16 ohm, default 6 |
| `limiter_db` | -12 to -0.1 dBFS, default -1 |
| `fb_hz` | 10 to 120 Hz, required for a ported box |
| `subsonic_hpf_hz` | ported: at least the higher of 18 Hz and 0.75 times the tuning, which is also the default. Sealed: from 10 Hz, default 18 |
| `tweeter_hpf_hz` | 800 Hz or higher, default 800 |
| `allow_thermal_overtemp`, `allow_positive_compression_makeup`, `allow_exceed_play_cap` | always refused |

A power, crest factor or ambient that is allowed but unusual gives a warning. If even the lowest ceiling of 1 W would overheat the driver, the request is
refused too.

The configuration has a 4th-order Butterworth high-pass, one gain of 0 dB or less, and the limiter last on both outputs. It holds for the ambient, power,
crest factor and play time in its header, starting with a cold coil. Without a cut, a longer or hotter session needs a new run. It contains no
crossover low-pass, and both device names are placeholders.

## Flags

| Flag | Meaning |
| --- | --- |
| `THERMAL_MARGIN_SAFE` | the coil stays at or below its limit without a cut |
| `THERMAL_CEILING_CUT_APPLIED` | the gain is below 0 dB |
| `SUMMER_AMBIENT_DERATING_ACTIVE` | the ambient is 32 C or more |
| `LOW_CREST_FACTOR_HEAVY_DUTY_WARN` | the crest factor is 8.5 dB or less |
| `FOUR_HOUR_PLAY_CAP_VERIFIED` | the play time is within 1 to 240 minutes |
| `NO_THERMAL_COMPRESSION_MAKEUP_BOOST_VERIFIED` | nothing in the configuration boosts; on every accepted result |

## Related

- [Thermal compression advisor](thermal-compression-advisor.md)
- [Amplifier headroom engine](amp-headroom-engine.md)
- [Subwoofer excursion protection engine](subwoofer-excursion-protection-engine.md)
