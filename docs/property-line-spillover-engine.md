# Property-line spillover engine

You open the garage door and play music for the driveway. How loud is it for you, how loud is it at the neighbor's property line, and what is
the smallest cut that keeps it legal? This engine predicts both levels, with a fence and the direction of the speakers, and writes a cut-only
CamillaDSP configuration. The code is in `garage_audio/property_line_spillover_engine.py` (standard library only).

It is read-only: it plays nothing, opens no audio device, uses no network and applies nothing.

**It is a prediction, not a measurement and not legal advice.** Enter the limits of your own ordinance, and measure at the property line.

## Quick start

Run every command from the root of the checkout. `tests/property_line_spillover_engine.py` compares the outputs on this page with what the
engine prints.

```console
$ python3 -m garage_audio.property_line_spillover_engine --list-presets
saturday_bbq_daytime_65dba_compliant        Daytime barbecue, speakers turned 60 degrees away, no fence: compliant as it is
evening_patio_55dba_fence_bass_penetration  Evening patio behind a fence that stops the treble but not the bass
open_driveway_on_axis_broadband_trim        Speakers aimed over an open driveway at the neighbor: everything is trimmed
rear_aimed_speakers_quiet_night_compliant   Quiet night, speakers facing away from the neighbor: compliant as it is
unsafe_allow_ordinance_violation            REFUSED: asks to ignore the ordinance
unsafe_shelf_q_1_2                          REFUSED: a shelf with Q 1.2 overshoots into a boost
```

Add `--json` for all numbers or `--emit-yaml` for only the CamillaDSP configuration. The exit status is 0 for a finished analysis, also when
the level had to be cut, and 2 for a refused or invalid input.

## Playing with the door open

Outdoors no room holds the sound together. Each doubling of the distance costs 6.02 dB, for you and for the neighbor. Without a fence, and with
the speakers aimed down the driveway at the property line, distance is all that helps:

```console
$ python3 -m garage_audio.property_line_spillover_engine --preset open_driveway_on_axis_broadband_trim
open_driveway_on_axis_broadband_trim: ORDINANCE_DBA_EXCEEDED, BROADBAND_TRIM_APPLIED, PROPERTY_LINE_COMPLIANT
  Loss to the property line at 15 m    1000 Hz    63 Hz
    distance                         23.52    23.52 dB
    aiming                            0.00     0.00 dB
    barrier                           0.00     0.00 dB
                          limit   before    after   margin
  Property line dBA      65.00    68.48    65.00    +0.00
  Property line dBC      75.00    72.48    69.00    +6.00
  Listener at 5 m: 78.02 -> 74.54 dBA, subwoofer 82.02 -> 78.54 dBC
  Broadband trim -3.48 dB, sub shelf cut 0.00 dB
  dsp_linter: pass, 0 violations, 0 warnings
Read-only prediction: no sound was played and no setting was applied. Measure at the property line.
```

The dBA level is too high, so everything is trimmed by the same amount. That lowers the bass as well.

## Why a fence stops treble but not bass

Sound bends around the top edge of a fence. How much gets over depends on the detour, compared with the wavelength: 0.34 m at 1000 Hz, but
5.4 m at 63 Hz. To a bass wave, a fence that ends one meter above the line of sight is hardly there. Maekawa's formula, as used here:

```text
delta = sqrt(d1^2 + h^2) + sqrt(d2^2 + h^2) - (d1 + d2)     detour in m
N     = 2 delta f / c                                       Fresnel number
IL    = min(20, 10 log10(3 + 20 N))                         loss in dB, 0 without a barrier
```

`h` is the height of the edge **above the line from the speaker to the neighbor's ear**, not the height of the fence. `d1` and `d2` are the
distances from the edge to the speaker and to the property line. The effect is best with the barrier close to the speaker.

```console
$ python3 -m garage_audio.property_line_spillover_engine --preset evening_patio_55dba_fence_bass_penetration
evening_patio_55dba_fence_bass_penetration: ORDINANCE_DBC_BASS_EXCEEDED, BASS_PENETRATES_BARRIER_WARN, SUB_SHELF_CUT_APPLIED, PROPERTY_LINE_COMPLIANT
  Loss to the property line at 16 m    1000 Hz    63 Hz
    distance                         24.08    24.08 dB
    aiming                            1.76     0.00 dB
    barrier                          12.44     5.93 dB
                          limit   before    after   margin
  Property line dBA      55.00    43.72    43.72   +11.28
  Property line dBC      70.00    74.99    70.00    +0.00
  Listener at 4 m: 69.96 -> 69.96 dBA, subwoofer 92.96 -> 87.97 dBC
  Broadband trim 0.00 dB, sub shelf cut -4.99 dB
  Emitted shelf: Lowshelf 1058 Hz, Q 0.55, -5.01 dB, subwoofer only
  dsp_linter: pass, 0 violations, 0 warnings
Read-only prediction: no sound was played and no setting was applied. Measure at the property line.
```

The fence takes 12 dB from the voices and only 6 dB from the bass. The dBA value passes easily while the dBC value fails, which is the
typical evening complaint about a thumping bass.

`BASS_PENETRATES_BARRIER_WARN` appears when the barrier takes at least 8 dB at 1000 Hz but less than 6 dB at 63 Hz. A limit of 5 dB would never
trigger, because with this formula 8 dB at 1000 Hz always comes with at least 5.06 dB at 63 Hz.

## Aim the speakers away

`speaker_off_axis_to_neighbor_deg` is the angle between the axis of the speakers and the neighbor. The mid/highs lose
`12 (1 - cos(angle)) / 2` dB: 3 dB at 60 degrees, 6 dB at 90 and 12 dB at 180. Bass radiates in all directions and loses nothing, so turning the
speakers does not help against a dBC limit. The same driveway as above, turned by 90 degrees, needs no cut:

```console
$ python3 -m garage_audio.property_line_spillover_engine --preset open_driveway_on_axis_broadband_trim --speaker-off-axis-to-neighbor-deg 90
custom: PROPERTY_LINE_COMPLIANT
  Loss to the property line at 15 m    1000 Hz    63 Hz
    distance                         23.52    23.52 dB
    aiming                            6.00     0.00 dB
    barrier                           0.00     0.00 dB
                          limit   before    after   margin
  Property line dBA      65.00    62.48    62.48    +2.52
  Property line dBC      75.00    72.48    72.48    +2.52
  Listener at 5 m: 78.02 -> 78.02 dBA, subwoofer 82.02 -> 82.02 dBC
  Broadband trim 0.00 dB, sub shelf cut 0.00 dB
  dsp_linter: pass, 0 violations, 0 warnings
Read-only prediction: no sound was played and no setting was applied. Measure at the property line.
```

An input option replaces the value of the preset. The listener is always taken to be on axis, with nothing in between.

## Evening: cut the bass, keep the voices

The engine applies two steps, and neither can boost:

1. **Broadband trim**, only if the dBA value is above its limit: exactly the excess. It lowers the dBC value too.
2. **Sub shelf cut**, only if the dBC value is still above its limit: exactly the rest, on the subwoofer output only.

In the fence example only the second step is needed, so the voices on the patio stay at 69.96 dBA. The emitted gains can be a few hundredths of
a dB lower than the recommended ones. They are rounded down, and the slope of the shelf is made up for at 63 Hz.

```console
$ python3 -m garage_audio.property_line_spillover_engine --preset evening_patio_55dba_fence_bass_penetration --emit-yaml
# Cut-only property-line configuration: evening_patio_55dba_fence_bass_penetration
# Outputs: 0 main left, 1 main right, 2 subwoofer
# Replace both device names, and set the crossover and the subsonic filter of your speakers.
# The limiter protects against clipping. It does not enforce the ordinance: keep the volume of the
# measurement at 1 m, and measure at the property line.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 3, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  broadband_trim: {"type": "Gain", "parameters": {"gain": 0.0, "scale": "dB"}}
  main_highpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 80.0, "order": 4}}
  sub_subsonic: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 20.0, "order": 4}}
  sub_lowpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 80.0, "order": 4}}
  sub_shelf_cut: {"type": "Biquad", "parameters": {"type": "Lowshelf", "freq": 1058.0, "q": 0.55, "gain": -5.01}}
  output_limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
mixers:
  outputs: {"channels": {"in": 2, "out": 3}, "labels": ["main_left", "main_right", "sub"], "mapping": [{"dest": 0, "sources": [{"channel": 0, "gain": 0.0}]}, {"dest": 1, "sources": [{"channel": 1, "gain": 0.0}]}, {"dest": 2, "sources": [{"channel": 0, "gain": -6.03}, {"channel": 1, "gain": -6.03}]}]}
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["broadband_trim"]}
  - {"type": "Mixer", "name": "outputs"}
  - {"type": "Filter", "channels": [0, 1], "names": ["main_highpass", "output_limiter"]}
  - {"type": "Filter", "channels": [2], "names": ["sub_subsonic", "sub_lowpass", "sub_shelf_cut", "output_limiter"]}
```

The configuration is for a 2.1 system: left, right and subwoofer. Before you use it:

- Replace both device names, and set the crossover (80 Hz here) and the subsonic filter (20 Hz here) of **your** speakers. A ported subwoofer needs
  the subsonic filter that fits its tuning. If you have a working configuration, copy only `broadband_trim` and `sub_shelf_cut` into it.
- The corner of the shelf lies far above the subwoofer band on purpose. The whole band is then lowered evenly. Do not use it on full-range speakers.
- The limiter only guards against clipping. It does **not** hold the ordinance level: turning up the volume breaks the prediction.

## Your own driveway

Measure the speakers at 1 m, at the volume you play at: dBA for the main speakers, dBC for the subwoofer.

```console
$ python3 -m garage_audio.property_line_spillover_engine --source-spl-1m-dba 85 --source-sub-spl-1m-dbc 98 --listener-distance-m 3 --property-line-distance-m 10 --barrier-height-diff-m 0.8 --barrier-distance-from-source-m 8
custom: ORDINANCE_DBC_BASS_EXCEEDED, SUB_SHELF_CUT_APPLIED, PROPERTY_LINE_COMPLIANT
  Loss to the property line at 10 m    1000 Hz    63 Hz
    distance                         20.00    20.00 dB
    aiming                            0.00     0.00 dB
    barrier                          14.09     6.46 dB
                          limit   before    after   margin
  Property line dBA      55.00    50.91    50.91    +4.09
  Property line dBC      70.00    71.54    70.00    +0.00
  Listener at 3 m: 75.46 -> 75.46 dBA, subwoofer 88.46 -> 86.92 dBC
  Broadband trim 0.00 dB, sub shelf cut -1.54 dB
  Emitted shelf: Lowshelf 958 Hz, Q 0.55, -1.55 dB, subwoofer only
  dsp_linter: pass, 0 violations, 0 warnings
Read-only prediction: no sound was played and no setting was applied. Measure at the property line.
```

From Python, `analyze` takes a preset name or a dict with the names of the table below, and raises `SpilloverError` for a refused input.

## Safety bounds

Anything outside is refused with exit status 2 and a message on stderr. No option relaxes a bound.

| Input | Allowed | Default |
|---|---|---|
| `source_spl_1m_dba` | 40 to 130 | required |
| `source_sub_spl_1m_dbc` | 40 to 135 | required |
| `listener_distance_m` | 0.5 to 200 | required |
| `property_line_distance_m` | 0.5 to 500 | required |
| `speaker_off_axis_to_neighbor_deg` | 0 to 180 | 0 |
| `barrier_height_diff_m` | 0 to 20 | 0, no barrier |
| `barrier_distance_from_source_m` | above 0, below the property line distance | half way |
| `ordinance_limit_dba` | 30 to 100 | 55 |
| `ordinance_limit_dbc` | 35 to 110 | 70 |
| `shelf_q` | above 0, up to 0.7071 | 0.55 |
| `speed_of_sound_m_s` | 300 to 400 | 343 |
| `limiter_db` | -12 to -0.1 dBFS | -1 |
| `allow_ordinance_violation` | only false | false |

```console
$ python3 -m garage_audio.property_line_spillover_engine --preset unsafe_shelf_q_1_2
error: shelf_q: must be above 0 and at most 0.7071
```

Every emitted configuration is read back and checked with `garage_audio.dsp_linter`. A violation or a warning means that nothing is emitted. A
very low `shelf_q` together with a deep cut is refused too, if no shelf can reach the cut.

## What the model leaves out

Reflections from the ground and the facade (up to 6 dB more), wind and temperature layers, sound around the ends of a fence or through its gaps,
air absorption, the bass of the main speakers, and other noise. Two single frequencies stand for the whole spectrum. A barrier with an edge
only just above the line of sight already counts 4.8 dB. Keep a few dB of margin: enter a lower limit than the ordinance states.

## Related pages

- [Acoustic leakage and neighbor engine](acoustic-leakage-neighbor-engine.md): the closed garage, its door and walls
- [Open door advisor](open-door-advisor.md): the level on the driveway with the door open
- [Outdoor zone advisor](outdoor-zone-advisor.md): speakers outside
