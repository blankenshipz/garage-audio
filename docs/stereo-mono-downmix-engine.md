# Stereo-to-mono downmix and summing headroom engine

This engine tells you what a mono sum costs for the kind of music you play, which downmix fits, and whether the sum can clip. It then writes a
CamillaDSP configuration that only cuts and that the [DSP linter](dsp-linter.md) has checked. The code is
`garage_audio/stereo_mono_downmix_engine.py`, standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing. You give it the correlations; it does not measure them.

## Why a wide garage often wants mono

Stereo works for a listener who is about as far from the left speaker as from the right one. In a garage you walk around:

- At the workbench you may stand 1 m from one speaker and 5 m from the other. You mostly hear the near channel. On many records from the 1960s and
  1970s the guitar is on one side and the keys on the other, so half of the band is missing. **Full mono** gives every spot the whole song.
- Below about 100 Hz nobody hears where the sound comes from. If both speakers or subs get the same bass, they work together on it.
  **Mono bass with stereo tops** does that and keeps the width of modern mixes.

Mono is not free. What differs between the channels gets quieter, and what is out of phase disappears.

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.stereo_mono_downmix_engine --preset classic_rock_hard_panned_full_mono
```

```text
classic_rock_hard_panned_full_mono: pass, full_mono
  Band  correlation  amplitude  mono loss
  bass        +0.80      0.949   -0.46 dB
  mid         +0.10      0.742   -2.60 dB
  high        +0.05      0.725   -2.80 dB
  Requested law   -6.02 dB each, coherent peak +0.00 dBFS
  Safe L+R sum    -6.02 dB each, coherent peak +0.00 dBFS
  First comb null none
  Recommended     full_mono: Instruments are on one side only: mono lets the whole garage hear all of them.
  Flags           HARD_PAN_MONO_BENEFIT, NO_CLIP_MINUS6DB_VERIFIED, DOWNMIX_CLEAN_SAFE
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A modern mix with wide highs and solid bass:

<!-- exit 0 -->
```sh
python3 -m garage_audio.stereo_mono_downmix_engine --preset modern_widened_highs_mono_bass_tops
```

```text
modern_widened_highs_mono_bass_tops: pass, mono_bass_stereo_tops
  Band  correlation  amplitude  mono loss
  bass        +0.95      0.987   -0.11 dB
  mid         +0.50      0.866   -1.25 dB
  high        +0.10      0.742   -2.60 dB
  Requested law   -6.02 dB each, coherent peak +0.00 dBFS
  Safe L+R sum    -6.02 dB each, coherent peak +0.00 dBFS
  First comb null none
  Recommended     mono_bass_stereo_tops: The highs are wide, and the correlated bass adds up well.
  Flags           NO_CLIP_MINUS6DB_VERIFIED, DOWNMIX_CLEAN_SAFE
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Give your own values with options. With `--preset`, they replace the values of the preset:

<!-- exit 0 -->
```sh
python3 -m garage_audio.stereo_mono_downmix_engine --bass-corr 0.9 --mid-corr 0.6 --high-corr 0.4 --summing-law equal_power_minus3db
```

```text
custom: warn, full_mono
  Band  correlation  amplitude  mono loss
  bass        +0.90      0.975   -0.22 dB
  mid         +0.60      0.894   -0.97 dB
  high        +0.40      0.837   -1.55 dB
  Requested law   -3.01 dB each, coherent peak +3.01 dBFS
  Safe L+R sum    -6.02 dB each, coherent peak +0.00 dBFS
  First comb null none
  Recommended     full_mono: The channels are correlated: mono sounds the same all over the garage.
  Flags           EQUAL_POWER_SUM_CLIP_RISK, NO_CLIP_MINUS6DB_VERIFIED
  WARN: EQUAL_POWER_SUM_CLIP_RISK: -3.01 dB each reaches +3.01 dBFS on correlated peaks. The configuration uses -6.02 dB instead.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

| Option | Range | Default |
|---|---|---|
| `--bass-corr`, `--mid-corr`, `--high-corr` | -1 to +1 | 0.9, 0.7, 0.5 |
| `--pan-imbalance-db` | 0 to 40; real mixes stay below about 24 | 0 |
| `--haas-skew-ms` | 0 to 50 | 0 |
| `--downmix-mode` | `full_mono`, `mono_bass_stereo_tops`, `narrow_width_50pct`, `preserve_stereo` | `full_mono` |
| `--mono-bass-crossover-hz` | 40 to 300 | 100 |
| `--summing-law` | `equal_voltage_minus6db`, `equal_power_minus3db` | `equal_voltage_minus6db` |
| `--limiter-db` | -12 to -0.1 dBFS | -1 |
| `--mixer-gain-db` | -60 to 0; lowers everything | 0 |
| `--allow-unscaled-0db-mono-sum` | always refused | off |

`--preset NAME` starts from a preset and `--list-presets` lists them. `--json` prints the whole report, and `--emit-yaml` prints only the
configuration; the two cannot be combined. Exit status: **0** for a finished analysis, also one with warnings; **2** for unsafe or unusable input. A
refusal never prints a configuration.

## Why adding left and right at 0 dB clips

A kick drum or a voice in the middle is the same in both channels. Add two equal signals and the voltage doubles: **+6.02 dB**. Music is mastered close to
0 dBFS, so a plain L+R asks for about +6 dBFS, and the converter or the limiter cuts off the peaks.

| Gain of each channel | Worst peak of the sum | |
|---|---|---|
| 0 dB | +6.02 dBFS | Refused |
| -3.01 dB, `equal_power_minus3db` | +3.01 dBFS | `EQUAL_POWER_SUM_CLIP_RISK` |
| -6.02 dB, `equal_voltage_minus6db` | 0.00 dBFS | Cannot clip |

-3 dB keeps the loudness of signals that have nothing in common, but clips on those that do. So the summing law only changes the assessment: **the
configuration always adds left and right with -6.0206 dB or less each**, and the report shows the difference as `safety_trim_db`. The gain is -6.0206 and
not -6.02, because two times -6.02 dB is a hair above 0 dB.

## What cancels: the correlation

The correlation r says how alike the channels are: +1 the same, 0 nothing in common, -1 the same with opposite polarity. For channels of equal level:

| r | Amplitude factor `sqrt((1 + r) / 2)` | Loss `10 log10((1 + r) / 2)` |
|---|---|---|
| +1 | 1.000 | 0 dB |
| 0 | 0.707 | -3.01 dB |
| -0.5 | 0.500 | -6.02 dB |
| -1 | 0 | complete; reported as the floor of -60 dB with `at_loss_floor: true` |

No loss is reported below the floor of -60 dB. With a strongly unequal level the true loss is nearer to -3 dB than the table says.

### Spot an out-of-phase widener

"3D", "wide" and "surround" buttons on phones, TVs and Bluetooth receivers often work by mixing an inverted copy into the other channel. Signs of it:

- The correlation meter of an audio editor stays below 0 in the mids or highs.
- The voice or a guitar gets thin or disappears when you switch to mono.
- The sound seems to come from beside your head, and changes as you move.

<!-- exit 0 -->
```sh
python3 -m garage_audio.stereo_mono_downmix_engine --preset out_of_phase_widener_preserve_stereo
```

```text
out_of_phase_widener_preserve_stereo: warn, preserve_stereo
  Band  correlation  amplitude  mono loss
  bass        +0.30      0.806   -1.87 dB
  mid         -0.40      0.548   -5.23 dB
  high        -0.70      0.387   -8.24 dB
  Requested law   -6.02 dB each, coherent peak +0.00 dBFS
  Safe L+R sum    -6.02 dB each, coherent peak +0.00 dBFS
  First comb null none
  Recommended     preserve_stereo: A band is out of phase, so a mono sum would cancel it.
  Flags           PHASE_CANCELLATION_SEVERE, NO_CLIP_MINUS6DB_VERIFIED
  WARN: PHASE_CANCELLATION_SEVERE: a band is out of phase. Check the speaker polarity and turn off any stereo widener before you sum to mono.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Turn the widener off first. If the **bass** is out of phase, look for a speaker wire with swapped polarity.

### Spot Haas comb filtering

A guitar that is doubled a few milliseconds late on the other side sounds wide in stereo. In mono the two copies meet, and cancel wherever the delay is half a
period: first at `500 / skew in ms` Hz, then at every odd multiple of it. The result is a hollow, "phasey" sound.

| Skew | First null |
|---|---|
| 0.2 ms | 2500 Hz |
| 1 ms | 500 Hz |
| 5 ms | 100 Hz |
| 12 ms | 41.7 Hz |

<!-- exit 0 -->
```sh
python3 -m garage_audio.stereo_mono_downmix_engine --preset haas_delayed_guitar_comb_warn
```

```text
haas_delayed_guitar_comb_warn: warn, full_mono
  Band  correlation  amplitude  mono loss
  bass        +0.90      0.975   -0.22 dB
  mid         +0.40      0.837   -1.55 dB
  high        +0.10      0.742   -2.60 dB
  Requested law   -6.02 dB each, coherent peak +0.00 dBFS
  Safe L+R sum    -6.02 dB each, coherent peak +0.00 dBFS
  First comb null 41.7 Hz
  Recommended     mono_bass_stereo_tops: One channel is late: summed highs would comb, while the correlated bass adds up well.
  Flags           HAAS_COMB_FILTER_RISK, NO_CLIP_MINUS6DB_VERIFIED
  WARN: HAAS_COMB_FILTER_RISK: one channel is 12 ms late, so what is summed gets comb nulls, first at 41.7 Hz.
  WARN: full_mono was requested, but mono_bass_stereo_tops is recommended.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Mono bass avoids the nulls in the stereo tops. If the bass itself is delayed too, nulls below the crossover remain.

## Which mode is recommended

The first rule that fits decides:

| # | Rule | Recommended |
|---|---|---|
| 1 | Any band below -0.25 | `preserve_stereo` |
| 2 | Skew of 0.2 ms or more, bass at +0.5 or more | `mono_bass_stereo_tops` |
| 3 | Skew of 0.2 ms or more, bass below +0.5 | `preserve_stereo` |
| 4 | Panned by 6 dB or more | `full_mono` |
| 5 | Highs below +0.3, bass at +0.5 or more | `mono_bass_stereo_tops` |
| 6 | Highs below +0.3, bass below +0.5 | `preserve_stereo` |
| 7 | Anything else | `full_mono` |

Panning comes before wide highs because hard-panned instruments also give a low correlation, but one that costs about 3 dB and cancels nothing.

The configuration is always that of the mode you **asked for**. If another one is recommended, the report warns. `narrow_width_50pct` is never recommended; it is
a compromise you can choose.

## The flags

| Flag | Rule |
|---|---|
| `PHASE_CANCELLATION_SEVERE` | Any band below -0.25 |
| `HAAS_COMB_FILTER_RISK` | Skew of 0.2 ms or more, in **every** mode and so also in `full_mono`, where it hurts most |
| `EQUAL_POWER_SUM_CLIP_RISK` | `equal_power_minus3db`, and any band above +0.5 |
| `HARD_PAN_MONO_BENEFIT` | Panned by 6 dB or more, and no band below -0.25 |
| `NO_CLIP_MINUS6DB_VERIFIED` | The emitted text was read back: left and right are added with -6.02 dB or less each, and no output is above 0 dB |
| `DOWNMIX_CLEAN_SAFE` | None of the first three |

`NO_CLIP_MINUS6DB_VERIFIED` is about the configuration, so every finished report has it, also with a clip risk in the law you asked for.

## The configuration

| Mode | What each output gets | Highest level |
|---|---|---|
| `full_mono` | 1/2 left + 1/2 right | 0 dB |
| `mono_bass_stereo_tops` | Its own channel above the crossover, 1/2 left + 1/2 right below | 0 dB |
| `narrow_width_50pct` | 1/2 its own channel + 1/6 of the other one: half of the stereo width | -3.52 dB |
| `preserve_stereo` | Its own channel | 0 dB |

<!-- exit 0 -->
```sh
python3 -m garage_audio.stereo_mono_downmix_engine --preset modern_widened_highs_mono_bass_tops --emit-yaml
```

```text
# Cut-only stereo downmix: modern_widened_highs_mono_bass_tops, mono_bass_stereo_tops
# Outputs: 0 left, 1 right
# Replace both device names, and set the format and channel counts of your interface.
# Never raise a mixer gain, and never remove the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CHANGE_ME_CAPTURE"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CHANGE_ME_PLAYBACK"}
filters:
  tops_highpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 100.0, "order": 4}}
  bass_lowpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 100.0, "order": 4}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
mixers:
  downmix: {"channels": {"in": 2, "out": 3}, "mapping": [{"dest": 0, "sources": [{"channel": 0, "gain": 0.0}]}, {"dest": 1, "sources": [{"channel": 1, "gain": 0.0}]}, {"dest": 2, "sources": [{"channel": 0, "gain": -6.0206}, {"channel": 1, "gain": -6.0206}]}]}
  recombine: {"channels": {"in": 3, "out": 2}, "mapping": [{"dest": 0, "sources": [{"channel": 0, "gain": 0.0}, {"channel": 2, "gain": 0.0}]}, {"dest": 1, "sources": [{"channel": 1, "gain": 0.0}, {"channel": 2, "gain": 0.0}]}]}
pipeline:
  - {"type": "Mixer", "name": "downmix"}
  - {"type": "Filter", "channels": [0, 1], "names": ["tops_highpass"]}
  - {"type": "Filter", "channels": [2], "names": ["bass_lowpass"]}
  - {"type": "Mixer", "name": "recombine"}
  - {"type": "Filter", "channels": [0, 1], "names": ["limiter"]}
```

- The first mixer makes the mono sum. The second one joins the two sides of the crossover at 0 dB. That is safe with 4th-order Linkwitz-Riley filters:
  they are in phase and add up to exactly 0 dB, whatever left and right contain.
- 0 dB is the highest level of a steady tone. A crossover shifts the phase, so a short peak can end up a little higher; the limiter catches it.
- `narrow_width_50pct` is about 3.5 dB quieter, because the gain of the own channel also stays at -6.02 dB. Use the volume control.

Replace both `CHANGE_ME` devices, and check the file with `camilladsp --check` before you load it.

## Hard safety bounds

Any of these is refused with exit status 2, and with a `DownmixError` in Python:

- an unscaled 0 dB sum
- a correlation outside -1 to +1
- a pan imbalance outside 0 to 40 dB
- a skew outside 0 to 50 ms
- a crossover outside 40 to 300 Hz
- a mixer gain above 0 dB, or below -60 dB
- a limiter outside -12.0 to -0.1 dBFS
- an unknown mode, summing law or field, and anything that is not a finite number

<!-- exit 2 -->
```sh
python3 -m garage_audio.stereo_mono_downmix_engine --preset unsafe_unscaled_0db_mono_sum
```

```text
error: allow_unscaled_0db_mono_sum: never allowed. Left plus right at 0 dB each reaches +6.02 dBFS and clips. The sum needs -6.02 dB on both.
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.stereo_mono_downmix_engine --preset unsafe_corr_out_of_range
```

```text
error: bass_corr: must be from -1 to 1
```

The limiter is the last filter of both outputs. The emitted text is read back and must pass the linter with 0 violations and 0 warnings, or nothing is returned. It has
two full-range outputs: do not use it as it is for bi-amped speakers or a ported sub. Read
[safety invariants](guides/safety-invariants.md) before you load any configuration.

## From Python

```python
from garage_audio.stereo_mono_downmix_engine import analyze

report = analyze({'bass_corr': 0.9, 'mid_corr': 0.5, 'high_corr': 0.1, 'downmix_mode': 'mono_bass_stereo_tops'})
print(report['recommended_mode'], report['flags'], report['headroom'])
```

## Related pages

- [Speaker placement and imaging](guides/speaker-placement-and-imaging-guide.md): when stereo is worth keeping
- [Gain staging and limiters](guides/gain-staging-and-limiter-guide.md): where the headroom goes
- [Phase and crossover alignment](guides/phase-and-crossover-alignment-guide.md): polarity and delay between drivers
- [Early reflection engine](early-reflection-comb-filter-engine.md): comb filtering from walls instead of from the mix
- [Multi-mic spatial averaging](multi-mic-spatial-averaging-engine.md): EQ for the whole garage after the downmix
