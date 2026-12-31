# Target-curve Auto-EQ engine

This engine takes one measured room response and a target curve, and plans up to 12 peaking filters that lower the peaks. It **only cuts**, it leaves
phase nulls alone, and it writes a CamillaDSP configuration that the [DSP linter](dsp-linter.md) has checked. The code is
`garage_audio/target_curve_autoeq_engine.py`, standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## Why a garage Auto-EQ must only cut

A usual Auto-EQ puts the target through the middle of the response, then cuts what is above and boosts what is below. In a garage with concrete, block
and steel that goes wrong, because most of the deep dips are **cancellations**. The direct sound and a reflection arrive in opposite phase and subtract.

- **A boost does not fill a null.** It raises the direct sound and its reflection alike, so they still cancel.
- **It wastes headroom.** 10 dB of boost needs ten times the power at that frequency, and below the port tuning much more cone travel.
- **It makes other spots worse.** Half a metre away there is no null, and there the boost is a new peak.

A peak is different: the energy is there, and a cut lowers it. So this engine does two things:

1. **It anchors low.** The target is shifted to the 25th percentile of the measured level minus the target, from 200 to 4000 Hz. Most of the response
   is then at or above the target, where cuts can reach it. The price is some loudness, which the volume control gives back if there is headroom.
2. **It skips nulls.** Each point more than 4 dB below the anchored target is reported in `nulls_skipped_hz`, left out of the error, and never used as
   a filter centre. A cut for a nearby peak may lower a null a little; nothing raises it.

The natural roll-off of a small speaker is also more than 4 dB below the target, so it is listed as a null too. The answer is the same: do not boost it.

To change a null, move the speaker, the sub or the listening spot. See
[room modes and standing waves](guides/room-modes-and-standing-waves-guide.md). One microphone spot cannot tell a room mode from local interference;
the [multi-mic engine](multi-mic-spatial-averaging-engine.md) can.

## Choose a target curve

| Target | Shape | Use it for |
|---|---|---|
| `flat_reference` | 0 dB everywhere | Checking a sub or a crossover, and close listening. Often bright from across the room |
| `harman_garage_warm` | -0.8 dB per octave from 50 Hz to 16 kHz, -6.7 dB at the top | Music in a hard, reflective garage. Keeps the bass full and calms the treble |
| `bk_gentle_tilt` | -0.4 dB per octave from 200 Hz to 16 kHz, -2.5 dB at the top | A more neutral sound with a little less glare |
| `workshop_speech_clear` | -6 dB at 40 Hz and below, 0 dB from 150 Hz to 6 kHz, -3 dB at 16 kHz and above | Podcasts, calls and radio over tool noise |

Each curve is level outside its range. The names point at well-known house curves, but the shapes are defined here and are not copies of published data.
The module docstring has the exact formulas. For curves of your own, see [target curves](target-curves.md).

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.target_curve_autoeq_engine --list-presets
```

```text
boomy_concrete_garage_harman_warm     Concrete garage: a broad boom from 60 to 90 Hz and a peak near 150 Hz
bright_metal_shop_bk_tilt             Metal shop: hard peaks near 2.5, 5 and 9 kHz
workbench_podcast_speech_clear        Workbench: boxy and nasal peaks in the speech band
ported_sub_modal_peaks_and_null_flat  Ported sub: modal peaks near 42 and 112 Hz around a deep null near 69 Hz
unsafe_positive_boost_eq              REFUSED: asks for boosts
unsafe_fill_phase_nulls               REFUSED: asks to fill a null
unsafe_ported_subsonic_too_low        REFUSED: a 15 Hz high-pass for a port tuned to 32 Hz
```

A broad boom and a second peak, with the warm target:

<!-- exit 0 -->
```sh
python3 -m garage_audio.target_curve_autoeq_engine --preset boomy_concrete_garage_harman_warm
```

```text
boomy_concrete_garage_harman_warm: target harman_garage_warm, anchored at 79.80 dB
  Cuts:
      75.51 Hz  Q 1.59    -8.9 dB
     152.59 Hz  Q 7.02    -4.6 dB
     142.54 Hz  Q 8       -0.7 dB
  Peak-band RMSE  2.55 -> 0.30 dB (2.25 dB better)
  Highest peak    8.92 -> 0.81 dB
  Nulls           0 detected, 0 boosted
  High-pass 18 Hz, limiter -1 dBFS
  Flags: AUTOEQ_PEAKS_FLATTENED, CUT_ONLY_ZERO_BOOST_VERIFIED, SHELF_Q_BOUND_VERIFIED
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A ported sub with two modal peaks around a deep null. The peaks are cut and the null is only reported:

<!-- exit 0 -->
```sh
python3 -m garage_audio.target_curve_autoeq_engine --preset ported_sub_modal_peaks_and_null_flat
```

```text
ported_sub_modal_peaks_and_null_flat: target flat_reference, anchored at 79.80 dB
  Cuts:
      42.43 Hz  Q 3.03    -8.4 dB
     110.99 Hz  Q 4.83    -6.0 dB
  Peak-band RMSE  1.95 -> 0.29 dB (1.65 dB better)
  Highest peak    8.38 -> 0.85 dB
  Nulls           1 detected, 0 boosted
    67.27 Hz, -13.1 dB: skipped
  High-pass 25 Hz, limiter -1 dBFS
  Flags: AUTOEQ_PEAKS_FLATTENED, PHASE_NULLS_SAFELY_IGNORED, CUT_ONLY_ZERO_BOOST_VERIFIED, SHELF_Q_BOUND_VERIFIED, PORTED_SUBSONIC_HPF_VERIFIED
  WARN: Nulls are left alone: move the speaker, sub or microphone to change them.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The configuration alone:

<!-- exit 0 -->
```sh
python3 -m garage_audio.target_curve_autoeq_engine --preset ported_sub_modal_peaks_and_null_flat --emit-yaml
```

```yaml
# Cut-only target-curve Auto-EQ: ported_sub_modal_peaks_and_null_flat, target flat_reference
# Outputs: 0 left, 1 right
# Replace both device names, and set the format and channel counts of your interface.
# Never boost, and never remove the high-pass or the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  subsonic_hpf: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 25.0, "order": 4}}
  autoeq_cut_1: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 42.43, "q": 3.03, "gain": -8.4}}
  autoeq_cut_2: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 110.99, "q": 4.83, "gain": -6.0}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["subsonic_hpf", "autoeq_cut_1", "autoeq_cut_2", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["subsonic_hpf", "autoeq_cut_1", "autoeq_cut_2", "limiter"]}
```

A request to fill the null is refused with exit status 2:

<!-- exit 2 -->
```sh
python3 -m garage_audio.target_curve_autoeq_engine --preset unsafe_fill_phase_nulls
```

```text
error: allow_fill_nulls: a null is a cancellation. A boost raises the direct sound and its reflection alike, so it does not fill. Move the speaker or microphone.
```

So is a high-pass that is too low for the port. With `--json` the refusal is JSON on standard output, and the message is also on standard error:

<!-- stdout only -->
```sh
python3 -m garage_audio.target_curve_autoeq_engine --preset unsafe_ported_subsonic_too_low --json
```

```json
{
  "ok": false,
  "refused": true,
  "error": {
    "code": "unsafe_request",
    "message": "subsonic_hpf_hz: 15 Hz is too low for a port tuned to 32 Hz; at least 24 Hz is needed. Below its tuning a ported driver is not held back."
  }
}
```

## Use your own measurement

Write a JSON file and pass it with `--input PATH`:

<!-- input -->
```json
{
  "name": "my garage",
  "freqs_hz": [30, 40, 50, 63, 80, 100, 125, 160, 200, 315, 500, 800, 1250, 2000, 3150, 5000, 8000, 12500],
  "measured_spl_db": [78, 81, 84, 88, 86, 82, 80, 79, 79, 78, 78, 77.5, 77, 76.5, 76, 75.5, 75, 74],
  "target_curve": "harman_garage_warm",
  "max_bands": 6,
  "limiter_db": -1.0,
  "enclosure_type": "ported",
  "fb_hz": 38
}
```

Use log-spaced points, such as a 1/12-octave export. Every point counts the same in the error, so linear spacing would let the treble dominate. An
export that goes past half the sample rate must be trimmed.

| Field | Default | Refused outside | Recommended |
|---|---|---|---|
| `freqs_hz`, `measured_spl_db` | required | 16 to 500 points each, rising, covering 40 to 8000 Hz | 1/12 octave |
| `target_curve` | required | the four names above | |
| `max_bands` | 8 | 1 to 12 | 3 to 8 |
| `max_cut_db` | -12 | -24 to below 0 | -18 to -1 |
| `min_q` | 0.7 | 0.5 to 12, not above `max_q` | 0.7 to 2 |
| `max_q` | 8 | 0.5 to 12 | 2 to 10 |
| `sample_rate_hz` | 48000 | 44100, 48000 or 96000 | |
| `limiter_db` | -1 | -12 to -0.1 dBFS | |
| `enclosure_type` | not given | `sealed` or `ported` | always state it |
| `fb_hz` | none | required for `ported`, refused otherwise; 10 to 200 Hz | |
| `subsonic_hpf_hz` | the floor below | 10 to 200 Hz, and not below the floor if ported | |

A value that is accepted but outside the recommended range gives a warning. So does a missing `enclosure_type`.

## Safety bounds

- `allow_positive_boost` and `allow_fill_nulls` exist only to be refused. There is no option that permits a boost.
- Every filter is a peaking cut from `max_cut_db` to -0.5 dB. The limit is per filter: two that overlap can cut more together.
- A ported box gets a 24 dB per octave high-pass at `max(18, 0.75 x fb_hz)` Hz or higher. A sealed one gets an 18 Hz rumble guard.
- The limiter is always last on both outputs.
- The text of the configuration is read back and checked. One linter violation or warning, and nothing is emitted.

The predicted errors cover the cuts, not the high-pass. The prediction is for the measured spot only, so measure again after applying the plan.

| Flag | Meaning |
|---|---|
| `AUTOEQ_PEAKS_FLATTENED` | The RMS error of the peaks fell by at least 0.5 dB |
| `PHASE_NULLS_SAFELY_IGNORED` | There are nulls, and none was raised |
| `CUT_ONLY_ZERO_BOOST_VERIFIED` | No filter has a gain above 0 dB |
| `SHELF_Q_BOUND_VERIFIED` | No shelf has a Q above 0.7071. This engine emits none |
| `PORTED_SUBSONIC_HPF_VERIFIED` | The box is ported and its high-pass is at or above the floor |

Exit status 0 is a finished plan, 2 an unsafe or unusable input.
