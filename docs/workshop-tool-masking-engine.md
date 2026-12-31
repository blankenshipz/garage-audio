# Workshop tool masking and auto-ducking guide

A shop vacuum starts, the podcast disappears, and the hand goes to the volume knob. This engine answers what to do
instead: when to pause, when to duck, when a small bass cut is enough, and how long the session is safe for your ears.
It never recommends a boost.

The code is `garage_audio/workshop_tool_masking_engine.py`. It needs Python 3 and nothing else. It is read-only: it plays
nothing, opens no device and changes no setting. It works out an estimate from the values you enter. It is not a dosimeter,
and it does not replace hearing protection.

## Why turning it up over a tool is a bad idea

**Your ears get the sum.** Levels add as energy. A shop vacuum at 86 dBA allows about 381 minutes a day under the NIOSH
limit. Music at 95 dBA on top gives 95.5 dBA and 42 minutes. The music has become the hazard:

```console
$ python3 -m garage_audio.workshop_tool_masking_engine --tool shop_vac --music-spl-dba 95 --content-mode music
Tool:            shop_vac at 86.0 dBA
Playback:        music at 95.0 dBA for 180 min
Combined:        95.5 dBA
At the ear:      95.5 dBA (NRR 0 counts as 0.0 dB)
NIOSH safe time: 42.3 min (dose 425.7 %)
SII:             0.72
Action:          duck (duck -12.6 dB)
After action:    87.6 dBA at the ear, SII 0.34
Flags:           AUTO_DUCK_OR_PAUSE_RECOMMENDED, HEARING_PROTECTION_REQUIRED, NIOSH_EXPOSURE_EXCEEDED
- Turn playback down by 12.6 dB while the tool runs, or pause it.
- Wear hearing protection: 85 dBA or more reaches the ear.
- Shorten the session to 42.3 min or lower the level at the ear.
- The playback is louder than the tool: turn it down first.
Estimate from entered values, not a dosimeter or a certified measurement. Nothing was played or changed.
```

**Your speakers pay as well.** Every 3 dB more takes twice the amplifier power, and 10 dB takes ten times. To get over a
99 dBA table saw, a small system runs into clipping, voice-coil heating and too much cone movement. Those can destroy
drivers, and the saw still covers the consonants.

**Warnings must stay audible.** Loud playback also hides a binding blade, a kickback or a person calling you.

## Quick start

Run these from the top folder of the repository:

```console
$ python3 -m garage_audio.workshop_tool_masking_engine --list-presets
safe     quiet_bench_podcast_72db                Podcast at 72 dBA at a quiet bench
safe     dust_collector_speech_clarity_cut_only  Podcast next to a dust collector, bass cut for clarity
safe     shop_vac_auto_duck_no_earplugs          Music while the shop vacuum runs, bare ears
safe     table_saw_pause_nrr28_muffs             Table saw with NRR 28 earmuffs, music paused
refused  unsafe_boost_over_table_saw             Refused: music turned up over a table saw
refused  unsafe_session_300min_exceeds_4hr_cap   Refused: 300 min is above the 4-hour play cap
```

| Option | Result |
|---|---|
| `--preset NAME` | Selects a preset; without it, `quiet_bench_podcast_72db` |
| `--json` | The full report with all bands |
| `--emit-yaml` | The CamillaDSP configuration |
| `--list-presets` | The presets, and which are refused |

`--tool`, `--content-mode`, `--tool-spl-dba`, `--music-spl-dba`, `--session-duration-min`, `--hearing-protection-nrr`,
`--shelf-q` and `--limiter-db` replace single values of the preset. The exit status is 0 for a report, also for one with
warning flags, and 2 for a refusal.

## The tools

| Tool | Overall dBA | 125 | 250 | 500 | 1k | 2k | 4k | 8k |
|---|---|---|---|---|---|---|---|---|
| `quiet_bench` | 48 | 6 | 3 | 0 | -4 | -8 | -12 | -16 |
| `box_fan_dust_collector` | 68 | 4 | 4 | 2 | 0 | -4 | -9 | -15 |
| `orbital_sander` | 82 | -8 | -5 | -2 | 0 | 1 | 0 | -4 |
| `shop_vac` | 86 | -6 | -3 | 0 | 0 | 0 | -3 | -8 |
| `air_compressor` | 90 | 5 | 4 | 2 | 0 | -3 | -7 | -12 |
| `impact_wrench` | 94 | -10 | -7 | -3 | 0 | 1 | 2 | -1 |
| `table_saw` | 99 | -9 | -6 | -2 | 0 | 1 | 1 | -3 |
| `angle_grinder` | 102 | -14 | -11 | -6 | -2 | 0 | 2 | 0 |

The band columns are the relative, unweighted spectrum shape S in dB. The engine shifts the shape so that the A-weighted
energy sum of the bands is exactly the overall level:

`N_k = L_tool + S_k - 10 log10(sum(10^((S_k + A_k) / 10)))`

A is the A-weighting: -16.1, -8.6, -3.2, 0, 1.2, 1.0 and -1.1 dB. `--tool-spl-dba` keeps the shape and changes the level.
The levels and shapes are typical, illustrative values, not measurements of one machine. If you have a sound level meter,
measure at your ear position and enter that level.

## Hearing: NIOSH and OSHA

1. Sum: `combined = 10 log10(10^(tool / 10) + 10^(music / 10))`
2. Protection: `effective_nrr = max(0, (NRR - 7) / 2)`, the OSHA derating. The NRR on the label comes from a laboratory. The
   7 dB corrects for A-weighted levels, and the half is for real-world fit. NRR 28 counts as 10.5 dB.
3. At the ear: `ear = combined - effective_nrr`
4. Safe time: `480 / 2^((ear - 85) / 3)` minutes. This is the 3 dB exchange rate: 3 dB more halves the time.

| At the ear | Safe time per day |
|---|---|
| 82 dBA | 960 min |
| 85 dBA | 480 min |
| 88 dBA | 240 min |
| 91 dBA | 120 min |
| 100 dBA | 15 min |

The engine takes the tool to run for the whole session and knows nothing about the rest of your day. Other noise uses up the
same daily allowance. The [hearing safety advisor](hearing-safety-advisor.md) adds up several segments.

The table saw shows why muffs are not a free pass:

```console
$ python3 -m garage_audio.workshop_tool_masking_engine --preset table_saw_pause_nrr28_muffs
Tool:            table_saw at 99.0 dBA
Playback:        music at 80.0 dBA for 60 min
Combined:        99.1 dBA
At the ear:      88.6 dBA (NRR 28 counts as 10.5 dB)
NIOSH safe time: 211.1 min (dose 28.4 %)
SII:             0.09
Action:          pause (duck -18.0 dB)
After action:    88.5 dBA at the ear, paused
Flags:           AUTO_DUCK_OR_PAUSE_RECOMMENDED, HEARING_PROTECTION_REQUIRED, SPEECH_MASKED_SEVERE
- Pause playback while the tool runs. The configuration only holds a -18.0 dB duck as a fallback.
- Wear earmuffs over earplugs: this protection leaves 85 dBA or more at the ear.
- Speech is masked. Pause it or listen when the tool is off; do not turn it up.
Estimate from entered values, not a dosimeter or a certified measurement. Nothing was played or changed.
```

After derating, more than 85 dBA is left at the ear even with the music paused, so the flag stays on. Wear earplugs under
the muffs.

## Speech: the intelligibility index

The Speech Intelligibility Index (SII) goes from 0, nothing audible, to 1, everything audible. Per octave band:

- Speech level: `--music-spl-dba` plus a normal male voice spectrum of 2.9, 2.9, -0.8, -6.8, -12.8, -18.8 and -24.8 dB. The
  level is that of the programme at your ears.
- `SNR = speech - noise`, and `audibility = (SNR + 15) / 30`, limited to 0 to 1.
- `SII = sum(weight * audibility)` with the weights 0.06, 0.10, 0.18, 0.22, 0.22, 0.15 and 0.07.

Below 0.35 the report has `SPEECH_MASKED_SEVERE`. With music, the SII is that of a voice as loud as the whole mix, so real
lyrics do worse. Hearing protection takes the same from speech and noise and leaves the SII as it is. This is a simplified
calculation in the style of ANSI S3.5, without reverberation, hearing loss or upward spread of masking. The
[speech intelligibility engine](speech-intelligibility-sti-engine.md) includes reverberation.

## What the engine recommends

| Tool level | Content | Flag | Action |
|---|---|---|---|
| Below 65 dBA | any | `WORKSHOP_QUIET_NORMAL` | Flat playback with the limiter |
| 65 to below 85 dBA | speech | `CUT_ONLY_SPEECH_CLARITY_ACTIVE` | Low shelf at 150 Hz, -4 to -9 dB |
| 65 to below 85 dBA | music | `MODERATE_NOISE_MUSIC_UNCHANGED` | Flat playback with the limiter, no EQ |
| 85 to below 95 dBA | any | `AUTO_DUCK_OR_PAUSE_RECOMMENDED` | Duck by 12 to 18 dB, or pause |
| From 95 dBA | any | `AUTO_DUCK_OR_PAUSE_RECOMMENDED` | Pause |

These flags can come on top at any tool level, so loud music at a quiet bench is caught too:

- `HEARING_PROTECTION_REQUIRED`: 85 dBA or more at the ear.
- `NIOSH_EXPOSURE_EXCEEDED`: the session is longer than the safe time.
- `SPEECH_MASKED_SEVERE`: the SII is below 0.35.

Flags describe the levels you entered. "After action" shows the result once you follow the advice.

```console
$ python3 -m garage_audio.workshop_tool_masking_engine --preset shop_vac_auto_duck_no_earplugs
Tool:            shop_vac at 86.0 dBA
Playback:        music at 78.0 dBA for 60 min
Combined:        86.6 dBA
At the ear:      86.6 dBA (NRR 0 counts as 0.0 dB)
NIOSH safe time: 328.7 min (dose 18.3 %)
SII:             0.22
Action:          duck (duck -12.6 dB)
After action:    86.0 dBA at the ear, SII 0.04
Flags:           AUTO_DUCK_OR_PAUSE_RECOMMENDED, HEARING_PROTECTION_REQUIRED, SPEECH_MASKED_SEVERE
- Turn playback down by 12.6 dB while the tool runs, or pause it.
- Wear hearing protection: 85 dBA or more reaches the ear.
- Speech is masked. Pause it or listen when the tool is off; do not turn it up.
Estimate from entered values, not a dosimeter or a certified measurement. Nothing was played or changed.
```

Ducking protects you from the music, not from the vacuum: 86 dBA are left, so protection is still needed.

## Speech over a fan or dust collector

```console
$ python3 -m garage_audio.workshop_tool_masking_engine --preset dust_collector_speech_clarity_cut_only
Tool:            box_fan_dust_collector at 68.0 dBA
Playback:        speech at 74.0 dBA for 120 min
Combined:        75.0 dBA
At the ear:      75.0 dBA (NRR 0 counts as 0.0 dB)
NIOSH safe time: 4868.1 min (dose 2.5 %)
SII:             0.64
Action:          speech_clarity (duck 0.0 dB)
After action:    74.7 dBA at the ear, SII 0.64
Flags:           CUT_ONLY_SPEECH_CLARITY_ACTIVE
- Cut bass by 4.8 dB below 150 Hz. Do not turn the volume up.
Estimate from entered values, not a dosimeter or a certified measurement. Nothing was played or changed.
```

The shelf removes boomy bass, which carries little speech, and slightly lowers the total level. It is no magic: bass is part of
the calculation, so the calculated SII does not rise. Here it goes from 0.644 to 0.635. A possible benefit, less bass
masking the consonants above it, is outside this simple model. If speech is still hard to follow, move the speaker closer
or the fan further away, or wear headphones at a modest level. Do not turn up the volume.

## The CamillaDSP configuration

```console
$ python3 -m garage_audio.workshop_tool_masking_engine --preset dust_collector_speech_clarity_cut_only --emit-yaml
...
filters:
  speech_clarity_lowshelf:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 150.0
      q: 0.7
      gain: -4.75
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
pipeline:
  - type: Mixer
    name: stereo
  - type: Filter
    channels: [0, 1]
    names: [speech_clarity_lowshelf, output_limiter]
```

The full output also has `devices` and `mixers`. The devices are placeholders: set yours before use. Every configuration
must pass `garage_audio.dsp_linter` without violations and warnings, or the engine does not print it.

A duck is a `Gain` filter of -12 to -18 dB. The configuration is static: nothing here listens for the tool. Load it while
the tool runs and your normal one afterwards. For a pause, stop the player. The -18 dB in that file are only a fallback, and
a comment at its top says so.

## Safety bounds

Values outside these bounds are refused with `WorkshopToolMaskingError` in Python and exit status 2 on the command line. So
are NaN, infinity, booleans, and unknown tools, content modes and presets.

| Value | Allowed |
|---|---|
| Boost over a tool | Never |
| Filter gain and duck | 0 dB or less |
| Session | Above 0 to 240 min, the 4-hour play cap |
| Playback level | Above 0 to 115 dBA |
| Tool level | 0 to 130 dBA |
| Hearing protection NRR | 0 to 40 dB |
| Shelf Q | 0.01 to 0.7071 |
| Limiter | -12.0 to -0.1 dBFS |

```console
$ python3 -m garage_audio.workshop_tool_masking_engine --preset unsafe_boost_over_table_saw
error: allow_boost_over_tool: refused, playback is never boosted over a power tool
```

```console
$ python3 -m garage_audio.workshop_tool_masking_engine --preset unsafe_session_300min_exceeds_4hr_cap
error: session_duration_min: 300 is refused, must be above 0 to 240 min (4-hour play cap)
```

## Tests

```sh
python3 -m unittest tests/workshop_tool_masking_engine.py
```

The tests also run the examples on this page and compare the output.
