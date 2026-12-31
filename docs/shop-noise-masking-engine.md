# Shop-noise masking engine

This engine answers one question: with this machine running, how loud may the speakers play, for how long, and what can be **cut** so that speech stays
clear? It computes the combined noise exposure by the NIOSH method and writes a cut-only CamillaDSP configuration that the
[DSP linter](dsp-linter.md) has checked. The code is `garage_audio/shop_noise_masking_engine.py`, standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing. The machine levels are typical planning values. Measure yours at the ear
with a sound level meter before you rely on a result; this is not medical or workplace-compliance advice.

## Never turn the speakers up over an air compressor

An air compressor makes about 88 dBA. To follow music over it, you would want the speakers some 10 dB louder, at 98 dBA. The ear gets both: the
combined level is 98.4 dBA, and at that level the NIOSH daily dose is used up in about 22 minutes.

The harm is to the hair cells of the inner ear. They do not grow back, so the loss is permanent, and it builds up without pain. A ringing or dull ear
after a session is a warning sign, not something to get used to.

So from 85 dBA of machine noise the engine never lets the speakers compete. It holds them at least 10 dB below the machine, where they add at most
0.41 dB, and flags `HEARING_PROTECTION_REQUIRED_WARN` and `DO_NOT_DROWN_OUT_MACHINERY`:

<!-- exit 0 -->
```sh
python3 -m garage_audio.shop_noise_masking_engine --preset air_compressor_ear_protection_warn
```

```text
air_compressor_ear_protection_warn: warn
  background_music with air_compressor_cycling, 240 min
  Ambient      88.0 dBA, speech band 87.6 dBA
  Playback     78.0 dBA, wanted 90.0, ceiling trim -12.0 dB
  Combined     88.4 dBA, NIOSH maximum 88.0 dBA, dose 110 %
  Speech SNR   -9.6 dB
  Filters:
    Highpass      20 Hz  Q 0.7071
    Limiter       -3 dBFS, last
  Flags:
    NIOSH_SPL_CEILING_TRIM_APPLIED
    HEARING_PROTECTION_REQUIRED_WARN
    DO_NOT_DROWN_OUT_MACHINERY
    FOUR_HOUR_PLAY_CAP_VERIFIED
    CUT_ONLY_NO_VOCAL_BOOST_VERIFIED
  WARN: The machinery makes 88 dBA. Wear hearing protection while it runs, and do not turn the speakers up to cover it.
  WARN: The machinery alone reaches the NIOSH maximum of 88.0 dBA for this session. Turning the speakers down cannot fix that: shorten the run or wear hearing protection.
  Note: This session uses 110 % of the NIOSH daily dose. Other noise of the day adds to it.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Here the compressor alone reaches the limit, so no speaker setting makes the session safe. Wear hearing protection, move the compressor outside or
shorten its run, and play the music when it is off. The model takes the compressor as running the whole time.

## The NIOSH 3 dB exchange rate over a 4-hour session

NIOSH allows 85 dBA for 8 hours. Each 3 dB more is twice the sound energy, so it halves the time:

| Session | Highest combined level |
|---|---|
| 480 min | 85 dBA (reference; the engine refuses more than 240 min) |
| 240 min | 88 dBA |
| 120 min | 91 dBA |
| 60 min | 94 dBA |
| under 60 min | 94 dBA, the fixed ceiling of this engine |

```text
niosh_max_combined_dba = min(94, 85 + 3 * log2(480 / minutes))
combined_spl_dba       = 10 * log10(10^(ambient / 10) + 10^(playback / 10))
```

Machine and speakers share this one budget. If both together exceed it, `safe_ceiling_cut_db` turns the speakers down until they meet it exactly:

<!-- exit 0 -->
```sh
python3 -m garage_audio.shop_noise_masking_engine --preset shop_vac_sports_commentary_trimmed
```

```text
shop_vac_sports_commentary_trimmed: pass
  sports_commentary with shop_vac_running, 240 min
  Ambient      79.0 dBA, speech band 78.6 dBA
  Playback     87.4 dBA, wanted 92.0, ceiling trim -4.6 dB
  Combined     88.0 dBA, NIOSH maximum 88.0 dBA, dose 100 %
  Speech SNR   +8.9 dB
  Filters:
    Highpass      80 Hz  Q 0.7071
    Lowshelf     160 Hz  Q 0.7071  -4.0 dB
    Highshelf   6000 Hz  Q 0.7071  -1.5 dB
    Limiter       -3 dBFS, last
  Flags:
    LOW_END_MUD_TRIM_APPLIED
    NIOSH_SPL_CEILING_TRIM_APPLIED
    FOUR_HOUR_PLAY_CAP_VERIFIED
    CUT_ONLY_NO_VOCAL_BOOST_VERIFIED
  Note: This session uses 100 % of the NIOSH daily dose. Other noise of the day adds to it.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A dose of 100 % is the whole day's allowance, not a comfortable target. Sawing, driving or a concert on the same day comes on top, so aim lower.

The cut assumes that your system really plays at `desired_playback_spl_dba` without it. Measure that level first. If you turn the amplifier up
afterwards, the calculation no longer holds.

## Clearer speech by cutting bass

A low rumble masks sounds above its own frequency, and boomy bass from the speakers does the same to the voice in a podcast. That bass also uses up
cone travel and amplifier power. The consonants that make words understandable are between 500 Hz and 4 kHz. Take the mud away and they come through,
without a boost that would raise the exposure and the risk of clipping.

For `podcast_speech` and `sports_commentary` with `box_fan_hvac`, `shop_vac_running` or `idling_vehicle_exhaust`, the engine uses:

| Filter | Setting |
|---|---|
| Highpass | 100 Hz for podcasts, 80 Hz for commentary; higher if a ported box needs it |
| Lowshelf, 160 Hz, Q 0.7071 | -3 dB (fan), -4 dB (shop vac), -6 dB (vehicle) |
| Highshelf, 6 kHz, Q 0.7071 | -1.5 dB, against listening fatigue |

<!-- exit 0 -->
```sh
python3 -m garage_audio.shop_noise_masking_engine --preset box_fan_podcast_speech_clarity
```

```text
box_fan_podcast_speech_clarity: pass
  podcast_speech with box_fan_hvac, 240 min
  Ambient      56.0 dBA, speech band 55.2 dBA
  Playback     72.0 dBA, wanted 72.0, ceiling trim 0.0 dB
  Combined     72.1 dBA, NIOSH maximum 88.0 dBA, dose 3 %
  Speech SNR  +16.8 dB
  Filters:
    Highpass     100 Hz  Q 0.7071
    Lowshelf     160 Hz  Q 0.7071  -3.0 dB
    Highshelf   6000 Hz  Q 0.7071  -1.5 dB
    Limiter       -3 dBFS, last
  Flags:
    SPEECH_CLARITY_OPTIMAL
    LOW_END_MUD_TRIM_APPLIED
    FOUR_HOUR_PLAY_CAP_VERIFIED
    CUT_ONLY_NO_VOCAL_BOOST_VERIFIED
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

No filter sits in the speech band. The skirts of the shelves lower its edges slightly, by about 0.2 dB at 4 kHz; `speech_band_response_db` in the JSON
report shows it. `speech_band_snr_db` compares the playback level with the A-weighted noise from 500 Hz to 4 kHz, and from 10 dB
`SPEECH_CLARITY_OPTIMAL` is set if the exposure is within the limit too. It is a simple level comparison, not a speech intelligibility index:
see the [STI engine](speech-intelligibility-sti-engine.md) for echo and reverberation.

Music, and speech with the other machines, gets only the protective high-pass.

> **Carbon monoxide:** `idling_vehicle_exhaust` exists to describe the noise. Never idle a vehicle in a garage, even with the door open. The report
> repeats this warning.

## The configuration

`--emit-yaml` prints only the CamillaDSP configuration:

<!-- exit 0 -->
```sh
python3 -m garage_audio.shop_noise_masking_engine --preset box_fan_podcast_speech_clarity --emit-yaml
```

```text
# Cut-only shop-noise configuration: box_fan_podcast_speech_clarity
# Outputs: 0 left, 1 right
# Replace both device names, and set the format and channel counts of your interface.
# Never boost, and never remove the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:Loopback,1"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  protection_highpass: {"type": "Biquad", "parameters": {"type": "Highpass", "freq": 100.0, "q": 0.7071}}
  mud_trim_lowshelf: {"type": "Biquad", "parameters": {"type": "Lowshelf", "freq": 160.0, "q": 0.7071, "gain": -3.0}}
  fatigue_trim_highshelf: {"type": "Biquad", "parameters": {"type": "Highshelf", "freq": 6000.0, "q": 0.7071, "gain": -1.5}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -3.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["protection_highpass", "mud_trim_lowshelf", "fatigue_trim_highshelf", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["protection_highpass", "mud_trim_lowshelf", "fatigue_trim_highshelf", "limiter"]}
```

Replace both device names. The limiter is always last on both outputs. It catches peaks, but it is no hearing protection: it knows nothing of the SPL at your
ear. The configuration is stereo without a crossover, so do not use it as it is for bi-amped speakers.

## Your own values

Give all four required values, or change some values of a preset. This is a ported box tuned to 40 Hz:

<!-- exit 0 -->
```sh
python3 -m garage_audio.shop_noise_masking_engine --machinery-profile dust_collector_woodshop --program-type rock_music --desired-playback-spl-dba 85 --play-duration-min 120 --enclosure-type ported --fb-hz 40
```

```text
custom: pass
  rock_music with dust_collector_woodshop, 120 min
  Ambient      82.0 dBA, speech band 81.5 dBA
  Playback     85.0 dBA, wanted 85.0, ceiling trim 0.0 dB
  Combined     86.8 dBA, NIOSH maximum 91.0 dBA, dose 38 %
  Speech SNR   +3.5 dB
  Filters:
    Highpass      30 Hz  Q 0.7071
    Limiter       -3 dBFS, last
  Flags:
    FOUR_HOUR_PLAY_CAP_VERIFIED
    CUT_ONLY_NO_VOCAL_BOOST_VERIFIED
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

`--json` prints the whole report. `--list-presets` lists the presets:

<!-- exit 0 -->
```sh
python3 -m garage_audio.shop_noise_masking_engine --list-presets
```

```text
quiet_garage_rock_music             Rock at 82 dBA in a quiet garage, ported speakers: only a subsonic high-pass
box_fan_podcast_speech_clarity      A podcast at 72 dBA over a box fan: bass trimmed, speech clear
shop_vac_sports_commentary_trimmed  Commentary at 92 dBA over a shop vac for 4 hours: bass and level trimmed
air_compressor_ear_protection_warn  Music at 90 dBA next to an 88 dBA compressor: held 10 dB below it, wear protection
unsafe_positive_vocal_boost         REFUSED: asks for a vocal boost
unsafe_drown_out_compressor         REFUSED: asks to drown out a compressor
unsafe_exceed_4hr_play_cap          REFUSED: asks for 6 hours
```

## Safety bounds

An unsafe request is refused with exit status 2 and no configuration. With `--json` the answer has `"refused": true`:

<!-- exit 2 -->
```sh
python3 -m garage_audio.shop_noise_masking_engine --preset unsafe_drown_out_compressor
```

```text
error: allow_drown_out_machinery: speakers are never turned up to cover machinery; that adds to the hearing damage. Stop the machine or wear hearing protection.
```

| Input | Refused |
|---|---|
| `allow_drown_out_machinery`, `allow_positive_vocal_boost`, `allow_exceed_niosh_limit` | when true |
| `play_duration_min` | 0 or less, or above 240 |
| `desired_playback_spl_dba` | below 40 or above 115; outside 50 to 105 there is a note |
| `limiter_db` | outside -12.0 to -0.1 dBFS; the default is -3 |
| `fb_hz` | missing for a ported box, or outside 10 to 120 Hz |
| `subsonic_hpf_hz` | outside 10 to 120 Hz, or for a ported box below max(18, 0.75 x `fb_hz`) |

Unknown names and fields, bools given as numbers, NaN and infinities are refused as well. Exit status 0 means that the analysis finished: read the
flags and the `WARN` lines too. The emitted text is read back and must pass the linter with 0 violations and 0 warnings, or nothing is returned.

## From Python

```python
from garage_audio.shop_noise_masking_engine import analyze

report = analyze({'machinery_profile': 'box_fan_hvac', 'program_type': 'podcast_speech',
                  'desired_playback_spl_dba': 72.0, 'play_duration_min': 240})
print(report['flags'], report['exposure'], report['lint'])
```

## Related pages

- [Hearing safety and noise dose guide](guides/hearing-safety-and-noise-dose-guide.md)
- [Listening fatigue and hearing engine](listening-fatigue-hearing-engine.md): the dose of a whole day in segments
- [Ambient noise floor engine](ambient-noise-floor-engine.md): from your own noise measurement
- [Speech clarity advisor](speech-clarity-advisor.md)
- [Safety invariants](guides/safety-invariants.md)
