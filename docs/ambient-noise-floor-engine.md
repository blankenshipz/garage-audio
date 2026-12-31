# Ambient noise floor engine

A garage is rarely quiet. A mini-split hums, rain drums on a metal roof, a compressor starts. This engine rates that background noise, says which
parts of the music it masks, and writes a cut-only CamillaDSP configuration that trims the muddy low bands. The code is in
`garage_audio/ambient_noise_floor_engine.py` (standard library only).

It opens no device, does not use the network, plays nothing and applies nothing. **It is a calculation from the levels you type in, not a
measurement**, and it is no medical advice.

## Commands

Run them from the root of the checkout as `python3 -m garage_audio.ambient_noise_floor_engine COMMAND`. Every command takes `--json`.

| Command | What it does |
|---|---|
| `analyze` | dBA, dBC, dBZ, the C - A rumble excess, NC, RC, tonal spikes and the exposure to the noise alone. `--tone-hz` states a tone you know of. |
| `masking` | Signal to noise ratio per band, masked bands, detail margin and the minimum listening level. |
| `compare` | Two spectra, `--before-preset` or `--before-bands` and `--after-preset` or `--after-bands`. Both are judged over one session: `--session-minutes`, else the longest of 60 min and the two presets. |
| `dsp-config` | A cut-only configuration with `--layout stereo`, `2.1` or `biamp`. |
| `presets` | The presets. |
| `thresholds` | Every threshold and hard bound. |

A spectrum is `--preset NAME` or `--bands` with eight unweighted octave-band levels in dB SPL, from 63 Hz to 8 kHz.

Exit status: **0** pass, **1** warn, **2** fail or refused. A refusal prints one line, `error: CODE: message`, on standard error.

## Model

- **Levels:** energy sums of the eight bands, weighted at the band centres. Nothing below 63 Hz is counted.
- **NC:** the tangency method on the NC-15 to NC-65 octave table. Outside the table the report says "above NC-65" or "below NC-15" and gives no number.
- **RC:** the mean of 500, 1000 and 2000 Hz with a reference line of -5 dB per octave. **R** (rumbly): a band up to 500 Hz is more than 5 dB over the
  line. **H** (hissy): a band above 500 Hz is more than 3 dB over it. **RV**: both. **N**: neither. This RV is not the vibration tag of RC Mark II.
- **Tones:** a band at least 5 dB above the higher of its two neighbours. The 63 Hz band is compared with the 125 Hz band plus the rise from 250 to
  125 Hz (nothing is added where the spectrum does not rise there), and the 8 kHz band with the 4 kHz band. An octave band cannot tell 60 from 63 Hz,
  so a hum finding says "consistent with" unless you state the tone.
- **Masking:** each band is masked by its own noise and by lower bands up to 1 kHz, which spread upward at 10 dB per Bark after an offset of 5 dB.
  This is a planning model.

| Profile | Target SNR | Bands that have to reach it |
|---|---|---|
| `rock-electronic` | 10 dB | all |
| `acoustic-jazz` | 15 dB | 125 Hz to 8 kHz |
| `spoken-word` | 15 dB | 250 Hz to 4 kHz |

## Hearing safety

The exposure is the energy sum of the ambient noise and the music over the session, judged by the NIOSH recommended limit: 85 dBA for 8 hours with a
3 dB exchange rate. The result is **warn** above 85 dBA or from half of the daily dose, and **fail** above 94 dBA or from the whole dose. When
clearing the noise would take an unsafe level, the advice is to pause the music, lower the noise or wear hearing protection, never to turn up.

## Hard bounds

Values outside these are refused, and every emitted configuration is checked against those that apply to it.

| What | Bound |
|---|---|
| Limiter | -12 to -0.1 dBFS |
| EQ, shelves and headroom | cuts only, 0 dB or less |
| Shelf Q | at most 0.7071 |
| Planned sweep level | at most -12 dBFS |
| Planned identify level | at most -20 dBFS |
| Bi-amp tweeter high-pass | 800 Hz or higher |
| Sub alignment delay | 0 to 20 ms |
| Ported subsonic high-pass | at least max(18 Hz, 0.7 x port tuning) |
| Session | at most 240 minutes |

## DSP configuration

The configuration cuts 63, 125 and 250 Hz bands that are muddy or masked, by at most 6 dB, keeps headroom and ends every output in a limiter. It has no
processors and no gain above 0 dB. In the 2.1 layout the two channels are summed into the sub at -6.02 dB each, so the sum stays at 0 dB or below.

`dsp-config` judges detail after its own band cuts: the automatic ones, the rumble shelf, your `--eq` and `--shelf` filters and the subsonic
high-pass, each averaged over the octave. `--listening-dba` is then the level the music would have before those cuts at the same volume setting, and
so is the minimum level. The headroom is not counted (make it up at the volume control), and the crossovers are taken to add up flat. `masking`
says what the noise masks without any configuration.

The text output can be saved as the configuration: the verdict is in comment lines. Replace the `CHANGE_ME` devices and run `camilladsp --check` on
the file before you load it.

## Presets

`quiet-night-garage`, `mini-split-hvac-idle`, `open-door-suburban-street`, `rain-on-metal-roof`, `shop-vac-cleanup`, `air-compressor-cycling`,
`table-saw-unsafe-masking` and `unsafe-positive-boost-fail`. The last one asks for a boost and is refused.

## Examples

Each block is followed by its real output and exit status. The test of this module runs every one of them.

A quiet garage at night:

```sh
python3 -m garage_audio.ambient_noise_floor_engine analyze --preset quiet-night-garage; echo "exit $?"
```

```text
Ambient noise floor: PASS
  Level    33.56 dBA, 46.8 dBC, 47.41 dBZ; C - A 13.24 dB
  Rating   NC-25, RC-27(N)
  Band Hz      63   125   250   500  1000  2000  4000  8000
  dB           46    40    35    31    27    23    19    15
Findings:
  [PASS] EXPOSURE_OK: The noise alone: 33.56 dBA for 120 min is 0 % of the NIOSH daily dose (6.9647e+07 min allowed).
  [PASS] NC_OK: The noise is NC-25.
Read-only: nothing was changed and no sound was played. Never turn up the volume to cover noise: lower the noise, pause the music or wear hearing protection.
exit 0
```

A mini-split that hums:

```sh
python3 -m garage_audio.ambient_noise_floor_engine analyze --preset mini-split-hvac-idle; echo "exit $?"
```

```text
Ambient noise floor: WARN
  Level    48.56 dBA, 62.88 dBC, 63.18 dBZ; C - A 14.32 dB
  Rating   NC-48, RC-39(R)
  Band Hz      63   125   250   500  1000  2000  4000  8000
  dB           56    62    48    43    39    35    30    25
Findings:
  [PASS] EXPOSURE_OK: The noise alone: 48.56 dBA for 60 min is 0 % of the NIOSH daily dose (2.17647e+06 min allowed).
  [WARN] NOISY_ROOM: The noise is NC-48, set by the 125 Hz band; above NC-40 it masks detail.
  [WARN] SPECTRUM_R: The spectrum is rumbly: RC-39(R).
  [WARN] TONAL: The 125 Hz band stands 6 dB above its neighbours. It is consistent with 120 Hz transformer or compressor hum.
Recommendations:
  - Lower the noise before judging the sound of the system.
  - Look for rumble: fans, ducts, compressors and traffic; decouple and close openings.
  - Find the tonal source and check it for hum: transformer, compressor, motor or ground loop.
Read-only: nothing was changed and no sound was played. Never turn up the volume to cover noise: lower the noise, pause the music or wear hearing protection.
exit 1
```

Speech while rain drums on the roof:

```sh
python3 -m garage_audio.ambient_noise_floor_engine masking --preset rain-on-metal-roof; echo "exit $?"
```

```text
Masking: WARN (spoken-word at 75 dBA)
  Masked bands           2
  Detail margin          -13.7 dB against 15 dB
  Minimum listening SPL  88.7 dBA (unsafe: do not play at this level)
  Band Hz  noise dB  masking dB  music dB  SNR dB
  63             50          50      48.3    -1.7 masked
  125            48        48.5      62.3    13.8
  250            47       47.14      72.3   25.16
  500            48       48.01      74.3   26.29
  1000           52          52      70.3    18.3
  2000           56          56      65.3     9.3
  4000           58          58      59.3     1.3
  8000           56          56      50.3    -5.7 masked
Findings:
  [PASS] EXPOSURE_OK: Ambient and music together: 75.24 dBA for 60 min is 1.3 % of the NIOSH daily dose (4577.1 min allowed).
  [WARN] CLEARING_FLOOR_UNSAFE: Clearing this noise would need 88.7 dBA of music, 88.71 dBA with the noise. Do not play at that level.
  [WARN] DETAIL_MASKED: At 75 dBA the worst core band is 13.7 dB short of the 15 dB target; 2 bands are masked.
Recommendations:
  - Pause the music and wear hearing protection while the noise lasts.
  - Lower the noise at its source: close doors, finish or move the machine, add distance.
Read-only: nothing was changed and no sound was played. Never turn up the volume to cover noise: lower the noise, pause the music or wear hearing protection.
exit 1
```

Music turned up against a table saw:

```sh
python3 -m garage_audio.ambient_noise_floor_engine masking --preset table-saw-unsafe-masking; echo "exit $?"
```

```text
Masking: FAIL (rock-electronic at 95 dBA)
  Masked bands           4
  Detail margin          -19.5 dB against 10 dB
  Minimum listening SPL  114.5 dBA (unsafe: do not play at this level)
  Band Hz  noise dB  masking dB  music dB  SNR dB
  63             76          76      95.5    19.5
  125            78       78.21      96.5   18.29
  250            82       82.04      93.5   11.46
  500            86          86      91.5     5.5
  1000           90          90      89.5    -0.5 masked
  2000           93          93      87.5    -5.5 masked
  4000           93          93      84.5    -8.5 masked
  8000           89          89      79.5    -9.5 masked
Findings:
  [FAIL] LISTENING_UNSAFE: Ambient and music together: 100.06 dBA for 60 min is 405.6 % of the NIOSH daily dose (14.8 min allowed).
  [FAIL] CLEARING_FLOOR_UNSAFE: Clearing this noise would need 114.5 dBA of music, 114.61 dBA with the noise. Do not play at that level.
  [WARN] DETAIL_MASKED: At 95 dBA the worst core band is 19.5 dB short of the 10 dB target; 4 bands are masked.
Recommendations:
  - Turn the music down: at this level it is a main part of the exposure.
  - Pause the music and wear hearing protection while the noise lasts.
  - Lower the noise at its source: close doors, finish or move the machine, add distance.
Read-only: nothing was changed and no sound was played. Never turn up the volume to cover noise: lower the noise, pause the music or wear hearing protection.
exit 2
```

Before and after switching the shop vacuum off:

```sh
python3 -m garage_audio.ambient_noise_floor_engine compare --before-preset shop-vac-cleanup --after-preset quiet-night-garage; echo "exit $?"
```

```text
Comparison: WARN
  Session  120 min, for the exposure of both
  Change   -48.11 dBA, -36.05 dBC, -35.57 dBZ
  Band Hz      63   125   250   500  1000  2000  4000  8000
  dB          -22   -30   -39   -46   -51   -52   -51   -49
Findings:
  [WARN] BEFORE: Before: 81.67 dBA, above NC-65, RC-77(N): warn.
  [PASS] AFTER: After: 33.56 dBA, NC-25, RC-27(N): pass.
Recommendations:
  - Lower the noise before judging the sound of the system.
Read-only: nothing was changed and no sound was played. Never turn up the volume to cover noise: lower the noise, pause the music or wear hearing protection.
exit 1
```

A 2.1 configuration for the humming room:

```sh
python3 -m garage_audio.ambient_noise_floor_engine dsp-config --preset mini-split-hvac-idle --layout 2.1; echo "exit $?"
```

```text
# Cut-only CamillaDSP, 2.1: PASS
# Findings:
#   [PASS] EXPOSURE_OK: Ambient and music together: 75.01 dBA for 60 min is 1.2 % of the NIOSH daily dose (4826.9 min allowed).
#   [PASS] DETAIL_OK: Every core band reaches the 10 dB target after the cuts of this configuration.
#   [PASS] CUTS_COUNTED: Detail is judged at the volume setting that gives 75 dBA before the cuts; reaching the target in every core band would take the setting of 74.5 dBA.
#   [PASS] DSP_LINT: The DSP linter says pass: 0 violations, 0 warnings.
# Recommendations:
#   - Replace the CHANGE_ME devices and check the file with camilladsp --check before you load it.
# Read-only: nothing was changed and no sound was played. Never turn up the volume to cover noise: lower the noise, pause the music or wear hearing protection.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: "Alsa"
    format: "S32_LE"
    channels: 2
    device: "hw:CHANGE_ME_CAPTURE"
  playback:
    type: "Alsa"
    format: "S32_LE"
    channels: 3
    device: "hw:CHANGE_ME_PLAYBACK"
filters:
  headroom:
    type: "Gain"
    parameters:
      gain: -3.0
  limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: false
  noise_cut_125:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 125.0
      q: 1.4
      gain: -5.0
  mains_highpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyHighpass"
      freq: 80.0
      order: 4
  sub_lowpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyLowpass"
      freq: 80.0
      order: 4
mixers:
  route:
    channels:
      in: 2
      out: 3
    mapping:
      - {"dest": 0, "sources": [{"channel": 0, "gain": 0.0}]}
      - {"dest": 1, "sources": [{"channel": 1, "gain": 0.0}]}
      - {"dest": 2, "sources": [{"channel": 0, "gain": -6.0206}, {"channel": 1, "gain": -6.0206}]}
pipeline:
  - {"type": "Mixer", "name": "route"}
  - {"type": "Filter", "channels": [0, 1], "names": ["headroom", "noise_cut_125", "mains_highpass", "limiter"]}
  - {"type": "Filter", "channels": [2], "names": ["headroom", "noise_cut_125", "sub_lowpass", "limiter"]}
exit 0
```

A request for a boost is refused:

```sh
python3 -m garage_audio.ambient_noise_floor_engine dsp-config --preset unsafe-positive-boost-fail; echo "exit $?"
```

```text
error: positive_gain: eq gain: only cuts are allowed, 0 dB or less
exit 2
```
