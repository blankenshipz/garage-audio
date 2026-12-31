# Curfew dynamics engine

This engine answers one late-night question: how loud may the garage be before the neighbors hear more than the curfew allows? It gives a
**cut-only** ceiling, a high-pass for the sub-bass, and settings for a downward compressor without makeup gain. It also writes a CamillaDSP
configuration that the [DSP linter](dsp-linter.md) has checked. The code is `garage_audio/curfew_dynamics_engine.py`, standard library and this
repository only.

It is read-only: it plays nothing, opens no device and applies nothing. The result is an **estimate** from typical wall values. It does not prove
that you comply with a local ordinance; measure at the property line for that.

## Why bass is what the neighbors hear

A stud wall stops sound mostly by its mass, and mass works worse the lower the frequency. Between about 30 and 60 Hz the wavelength is 6 to 11 m, the
light wall moves along with the pressure, and insulation in the cavity is far too thin to absorb much. Voices and cymbals stay inside while the
kick drum goes through. At night the street noise that used to mask it is gone.

| Wall | Broadband TL | Sub-bass TL | Deficit |
|---|---|---|---|
| `cmu_concrete_block` | 38 dB | 22 dB | 16 dB |
| `insulated_stud_drywall` | 28 dB | 12 dB | 16 dB |
| `uninsulated_stud` | 20 dB | 8 dB | 12 dB |
| `metal_pole_barn` | 14 dB | 5 dB | 9 dB |

A dBA limit hides this problem, as A-weighting counts 50 Hz about 30 dB lower. The budget below compares the peak with the limit as it is. The report therefore
also gives an unweighted worst case for the sub-bass, as if the whole indoor peak were bass. Do not compare that figure with a dBA limit.

## What an open door does

Sound takes the easiest way out, so one opening decides the isolation of the whole envelope, whatever the walls are made of:

| Door | Isolation of the envelope | Insulated stud wall |
|---|---|---|
| `closed` | that of the wall | 28 dB |
| `cracked` | at most 12 dB | 12 dB |
| `open` | at most 3 dB | 3 dB |

The same caps hold for the sub-bass. Opening the door of an insulated garage costs 25 dB. No reasonable setting gives that back, so an open door
always gets `GARAGE_DOOR_OPEN_CURFEW_RISK_WARN`. See also [neighbor noise and the open door](guides/neighbor-noise-and-open-door.md).

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.curfew_dynamics_engine --preset late_night_closed_insulated_garage
```

```text
late_night_closed_insulated_garage: pass
  Envelope               insulated_stud_drywall, door closed: 28 dB, sub-bass 12 dB
  Distance loss          21.6 dB at 12 m
  Property line          42.4 dBA, limit 40 dBA
  Indoor peak            92.0 dB, highest safe 89.6 dB
  Ceiling cut            -2.42 dB
  Sub-bass worst case    56.0 dB unweighted at the property line, after the cut, before the high-pass
  Night sub high-pass    50 Hz, Butterworth order 2
  Compressor             threshold -17 dBFS, ratio 2.57, attack 20 ms, release 250 ms, makeup 0.0 dB (not in the YAML)
  Limiter                -3 dBFS
  Playback               120 of at most 240 min
  FLAG: CURFEW_CEILING_CUT_APPLIED
  FLAG: NIGHT_SUB_BASS_HPF_APPLIED
  FLAG: DOWNWARD_COMPRESSOR_ZERO_MAKEUP_APPLIED
  FLAG: FOUR_HOUR_PLAY_CAP_VERIFIED
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The same garage with the door open needs 25 dB more cut:

<!-- exit 0 -->
```sh
python3 -m garage_audio.curfew_dynamics_engine --preset open_door_night_strict_curfew_warn
```

```text
open_door_night_strict_curfew_warn: warn
  Envelope               insulated_stud_drywall, door open: 3 dB, sub-bass 3 dB
  Distance loss          21.6 dB at 12 m
  Property line          67.4 dBA, limit 40 dBA
  Indoor peak            92.0 dB, highest safe 64.6 dB
  Ceiling cut            -27.42 dB
  Sub-bass worst case    40.0 dB unweighted at the property line, after the cut, before the high-pass
  Night sub high-pass    65 Hz, Butterworth order 2
  Compressor             threshold -19 dBFS, ratio 2.86, attack 20 ms, release 250 ms, makeup 0.0 dB (not in the YAML)
  Limiter                -3 dBFS
  Playback               60 of at most 240 min
  FLAG: CURFEW_CEILING_CUT_APPLIED
  FLAG: NIGHT_SUB_BASS_HPF_APPLIED
  FLAG: DOWNWARD_COMPRESSOR_ZERO_MAKEUP_APPLIED
  FLAG: GARAGE_DOOR_OPEN_CURFEW_RISK_WARN
  FLAG: FOUR_HOUR_PLAY_CAP_VERIFIED
  WARN: The open door leaves 3 dB of isolation instead of 28 dB. Close it before you rely on the cut.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Any value of a preset can be replaced. With 45 dBA allowed, nothing has to be cut:

<!-- exit 0 -->
```sh
python3 -m garage_audio.curfew_dynamics_engine --preset late_night_closed_insulated_garage --curfew-outdoor-limit-dba 45
```

```text
late_night_closed_insulated_garage: pass
  Envelope               insulated_stud_drywall, door closed: 28 dB, sub-bass 12 dB
  Distance loss          21.6 dB at 12 m
  Property line          42.4 dBA, limit 45 dBA
  Indoor peak            92.0 dB, highest safe 94.6 dB
  Ceiling cut            0.00 dB
  Sub-bass worst case    58.4 dB unweighted at the property line, after the cut, before the high-pass
  Night sub high-pass    50 Hz, Butterworth order 2
  Compressor             not engaged
  Limiter                -3 dBFS
  Playback               120 of at most 240 min
  FLAG: CURFEW_COMPLIANT_WITHOUT_CUT
  FLAG: NIGHT_SUB_BASS_HPF_APPLIED
  FLAG: FOUR_HOUR_PLAY_CAP_VERIFIED
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Unsafe requests are refused:

<!-- exit 2 -->
```sh
python3 -m garage_audio.curfew_dynamics_engine --preset unsafe_positive_makeup_gain
```

```text
error: allow_positive_makeup_gain: makeup gain is always 0 dB. Raising the quiet parts would put more sound over the property line.
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.curfew_dynamics_engine --preset unsafe_exceed_4hr_play_cap --json
```

```text
{
  "schema_version": 1,
  "kind": "curfew_dynamics",
  "preset": "unsafe_exceed_4hr_play_cap",
  "ok": false,
  "refused": true,
  "verdict": "fail",
  "error": {
    "code": "unsafe_request",
    "message": "allow_exceed_play_cap: playback is limited to 240 minutes (4 hours)."
  },
  "safety_note": "Read-only: no sound was played and no setting was applied."
}
```

<!-- exit 0 -->
```sh
python3 -m garage_audio.curfew_dynamics_engine --list-presets
```

```text
late_night_closed_insulated_garage  Closed door and insulated walls, 40 dBA at the property line
evening_cracked_door_suburban_lot   Door cracked for fresh air, 50 dBA at the property line
open_door_night_strict_curfew_warn  WARN: open door at night, which leaves almost no isolation
ported_sub_cmu_block_curfew_safe    Ported sub tuned to 30 Hz behind concrete block, door closed
unsafe_positive_makeup_gain         REFUSED: asks for makeup gain
unsafe_exceed_4hr_play_cap          REFUSED: asks for more than 4 hours
unsafe_curfew_override              REFUSED: asks to ignore the curfew
```

| Option | What it does |
|---|---|
| `--preset NAME` | Start from a built-in garage |
| `--list-presets` | List the presets |
| `--json` | Print the whole report, with the lint result and the YAML |
| `--emit-yaml` | Print only the CamillaDSP configuration; not together with `--json` |

Without a preset, state at least `--garage-door-state`, `--wall-construction` and `--uncontrolled-indoor-peak-spl-db`. Exit status: **0** for a finished
analysis, also one with a warning; **2** for a refusal or a wrong option. A refusal never prints a configuration.

## The formulas

| Figure | Formula |
|---|---|
| Distance loss | `20 log10(d)`, d in meters, from a reference 1 m outside the facade |
| Property line level | indoor peak - envelope TL - distance loss |
| Highest safe indoor level | curfew limit + envelope TL + distance loss |
| Ceiling cut | `min(0, highest safe level - indoor peak)`, never above 0 dB |
| High-pass corner | `35 + (deficit - 9) * 30 / 14` Hz, 5 Hz more with the door cracked, 15 Hz more open, kept within 35 to 65 Hz |
| Port floor | `max(18, 0.75 * fb)` Hz |

The high-pass is a second-order Butterworth. Below its tuning a port no longer loads the cone, so for a **ported** box the corner is raised to the port
floor if needed. This is the only case above 65 Hz, and at most 90 Hz. Give `--enclosure-type ported --fb-hz N`; without an enclosure type
the engine cannot check this, and says so.

## Quiet but clear: compression without makeup gain

When the volume goes down, the quiet parts sink into the background noise. People turn it up again, and the next loud passage wakes the neighbors. A downward
compressor makes only the loud passages quieter, so the distance between loud and quiet shrinks and one volume setting works for both.

Most compressors then add makeup gain, which raises everything, including what leaks through the wall. Here **makeup gain is always 0 dB**.

The compressor is used if the crest factor is above 10 dB and a cut is required. The threshold is the limiter level minus the crest factor, kept within
-28 to -10 dBFS. The ratio goes from 2 to 4 as the crest factor goes from 10 to 24 dB. The attack is 20 ms and the release 250 ms.

**The compressor is not in the emitted pipeline.** The linter cannot evaluate CamillaDSP processors and fails any configuration with one, so the settings are
reported separately, in `compressor` of the JSON and in the comments of the YAML. The ceiling cut alone meets the budget. If you add
the compressor by hand, put it before `curfew_ceiling_cut` and keep its makeup gain at 0. The
[dynamic range compressor engine](dynamic-range-compressor-engine.md) covers its transfer curve and the hard knee of CamillaDSP.

## The configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.curfew_dynamics_engine --preset ported_sub_cmu_block_curfew_safe --emit-yaml
```

```text
# Curfew dynamics: ported_sub_cmu_block_curfew_safe
# Set the device names, formats and channel counts of your interface. Never remove the limiter.
# Downward compressor, NOT in this pipeline because the DSP linter cannot evaluate processors:
#   threshold -17 dBFS, factor 2.57, attack 20 ms, release 250 ms, makeup_gain 0.0 dB
#   Its place is before curfew_ceiling_cut.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "channels": 2, "device": "hw:Loopback,1", "format": "S32_LE"}
  playback: {"type": "Alsa", "channels": 2, "device": "hw:0", "format": "S32_LE"}
filters:
  night_sub_hpf: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 50.0, "order": 2}}
  curfew_ceiling_cut: {"type": "Gain", "parameters": {"gain": -2.0, "inverted": false, "mute": false}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -3.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["night_sub_hpf", "curfew_ceiling_cut", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["night_sub_hpf", "curfew_ceiling_cut", "limiter"]}
```

The gain is rounded down to 0.01 dB, so rounding never makes the cut smaller. The limiter is last on both outputs.

## Use it in your garage

1. Close the door. Measure the loudest peak you normally play at with an SPL meter, and give it as `--uncontrolled-indoor-peak-spl-db`.
2. Keep that volume setting. The cut is relative to it, so turning the amplifier up afterwards uses up the margin.
3. Set the limit of your local rule and the distance to the property line.
4. Set your device names in the YAML, start quietly, and measure at the property line.

For flanking paths and measured leakage use the [acoustic leakage engine](acoustic-leakage-neighbor-engine.md).

## Safety bounds

| Value | Usual | Refused outside |
|---|---|---|
| `distance_to_property_line_m` | 2 to 100, default 12 | 1 to 500 m |
| `curfew_outdoor_limit_dba` | 30 to 70, default 45 | 20 to 85 dBA |
| `uncontrolled_indoor_peak_spl_db` | 65 to 115 | 40 to 130 dB |
| `program_crest_factor_db` | default 14 | 6 to 24 dB |
| `play_duration_min` | default 120 | 1 to 240 min |
| `limiter_db` | default -1 | -12 to -0.1 dBFS |
| `fb_hz` | ported only | 10 to 120 Hz |
| `night_sub_hpf_hz` | chosen by the engine | 35 to 65 Hz, or below the port floor |

A value outside the usual range but inside the bounds gets a note. These are always refused as well:

- `allow_positive_makeup_gain`, `allow_curfew_override` and `allow_exceed_play_cap`
- an unknown wall, door or enclosure, a ported box without a tuning, or a tuning without a ported box
- a number that is not finite, or a bool or text in its place
