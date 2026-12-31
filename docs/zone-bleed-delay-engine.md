# Zone bleed and Haas delay engine

This engine lines up a second pair of speakers, in the next bay, on the driveway or on the patio, with the main speakers of the garage. From the
distance, the temperature and the two levels at the door it calculates the delay and the cut of the second zone, and it writes a 4-channel
CamillaDSP configuration that the [DSP linter](dsp-linter.md) has checked. The code is
[garage_audio/zone_bleed_delay_engine.py](../garage_audio/zone_bleed_delay_engine.py), standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.zone_bleed_delay_engine --preset two_bay_workshop_fill_4m_aligned
```

```text
two_bay_workshop_fill_4m_aligned: pass, 4 m, door open
  Flight     11.65 ms (c 343.2 m/s), first comb notch without a delay 42.9 Hz
  Delay      primary 0.00 ms, secondary 13.65 ms (ideal 13.65 ms, missing 0.00 ms)
  Precedence fill heard 2.00 ms after the mains
  Level      secondary trim 0.0 dB, mains above the fill by 4.0 dB before and 4.0 dB after
  Protection subsonic high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  DSP linter pass
  Flags      ZONE_HAAS_ALIGNED_OPTIMAL, NON_NEGATIVE_DELAY_BOUND_VERIFIED, CUT_ONLY_NO_BOOST_VERIFIED
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

All presets, including three that are always refused:

<!-- exit 0 -->
```sh
python3 -m garage_audio.zone_bleed_delay_engine --list-presets
```

```text
two_bay_workshop_fill_4m_aligned    Second bay 4 m from the mains, fill already 4 dB lower
open_driveway_fill_5_5m_trimmed     Driveway fill at 5.5 m, too loud at the open door
far_patio_10m_20ms_cap_warn         Patio at 10 m, further than 20 ms can align
closed_door_ported_shop_isolated    Ported boxes with the door between the zones closed
unsafe_negative_zone_delay          Refused: fill ahead of the mains
unsafe_exceed_20ms_delay_cap        Refused: patio at 10 m with the full delay
unsafe_positive_zone_boost          Refused: fill boosted over the mains
```

A driveway fill that is too loud at the open door gets a cut:

<!-- exit 0 -->
```sh
python3 -m garage_audio.zone_bleed_delay_engine --preset open_driveway_fill_5_5m_trimmed
```

```text
open_driveway_fill_5_5m_trimmed: pass, 5.5 m, door open
  Flight     16.02 ms (c 343.2 m/s), first comb notch without a delay 31.2 Hz
  Delay      primary 0.00 ms, secondary 18.02 ms (ideal 18.02 ms, missing 0.00 ms)
  Precedence fill heard 2.00 ms after the mains
  Level      secondary trim -5.0 dB, mains above the fill by -2.0 dB before and 3.0 dB after
  Protection subsonic high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  DSP linter pass
  Flags      ZONE_HAAS_ALIGNED_OPTIMAL, SECONDARY_FILL_CUT_TRIM_APPLIED, NON_NEGATIVE_DELAY_BOUND_VERIFIED, CUT_ONLY_NO_BOOST_VERIFIED
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

The configuration alone:

<!-- exit 0 -->
```sh
python3 -m garage_audio.zone_bleed_delay_engine --preset open_driveway_fill_5_5m_trimmed --emit-yaml
```

```yaml
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Stdin
    channels: 2
    format: F32_LE
  playback:
    type: Stdout
    channels: 4
    format: F32_LE
mixers:
  zones:
    channels:
      in: 2
      out: 4
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: 0.0
      - dest: 3
        sources:
          - channel: 1
            gain: 0.0
filters:
  subsonic_highpass:
    type: Biquad
    parameters:
      type: Highpass
      freq: 18.0
      q: 0.7071
  secondary_delay:
    type: Delay
    parameters:
      delay: 18.024958
      unit: ms
      subsample: true
  secondary_trim:
    type: Gain
    parameters:
      gain: -5.0
      inverted: false
      mute: false
  limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
pipeline:
  - type: Mixer
    name: zones
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, limiter]
  - type: Filter
    channels: [2, 3]
    names: [subsonic_highpass, secondary_delay, secondary_trim, limiter]
```

Every input can replace that of the preset, and `--json` gives the whole report. `--help` lists the inputs with their ranges:

<!-- exit 0 -->
```sh
python3 -m garage_audio.zone_bleed_delay_engine --distance-between-zones-m 3.5 --temperature-c 5 --doorway-state partially_open --secondary-zone-spl-at-boundary-db 87 --json
```

An unsafe request gives no configuration:

<!-- exit 2 -->
```sh
python3 -m garage_audio.zone_bleed_delay_engine --preset unsafe_exceed_20ms_delay_cap --emit-yaml
```

```text
refused: allow_delay_above_20ms: the delay cap of 20 ms cannot be raised: separate the zones or lower the fill
```

The exit status is 0 for a safe result, also with a warning (verdict `warn`), and 2 for a refused or invalid one.

## Why two zones smear without a delay

Both zones play the same signal at the same moment, but sound needs about 2.9 ms per metre. On the driveway you hear the fill at once and the garage
mains later:

```text
c   = 331.3 * sqrt(1 + T / 273.15)                   343.2 m/s at 20 C
tof = distance / c                                   4 m -> 11.65 ms
```

Two copies of a sound that are milliseconds apart add at some frequencies and cancel at others. This comb filter has its first notch at
`1000 / (2 * tof)` Hz, here at 43 Hz, and further notches every 86 Hz above it. Drums lose their attack, voices turn hollow, and the image jumps to
the nearer speaker.

The temperature matters less than the distance: from 20 C to -10 C the delay for 4 m grows by 0.65 ms.

## Why the fill gets 2 ms more

With a delay of exactly `tof` both zones arrive together, and a small step to one side puts the fill ahead again. So the fill gets a little more:

```text
ideal delay = tof + haas_precedence_offset_ms        11.65 + 2 = 13.65 ms
```

The ear takes the direction of a sound from the first arrival and merges what follows within a few milliseconds. This is the precedence or
[Haas effect](guides/audio-dsp-glossary.md#haas-effect). With 2 ms the music still seems to come from the garage stage, and the fill only makes it
louder and clearer. The offset can be 0 to 15 ms, and is usually 0 to 8 ms.

The garage mains are the reference. Their delay is always 0, and no delay is ever negative.

## Why the delay stops at 20 ms

A delay that is right on the patio is wrong in the garage. There the fill is late by its own delay **and** by the way back: at 4 m by
13.65 + 11.65 = 25.3 ms. The longer the delay, the closer this comes to a separate echo, which starts at roughly 30 ms. The cap of 20 ms also keeps a
typing error in the distance from turning into a loud slap echo, and it is the same bound that the other engines of this repository use.

At 20 C and with 2 ms of offset, the cap is reached at 6.2 m. Beyond that the engine keeps 20 ms and warns:

<!-- exit 0 -->
```sh
python3 -m garage_audio.zone_bleed_delay_engine --preset far_patio_10m_20ms_cap_warn
```

```text
far_patio_10m_20ms_cap_warn: warn, 10 m, door open
  Flight     29.14 ms (c 343.2 m/s), first comb notch without a delay 17.2 Hz
  Delay      primary 0.00 ms, secondary 20.00 ms (ideal 31.14 ms, missing 11.14 ms)
  Precedence fill heard 9.14 ms before the mains
  Level      secondary trim 0.0 dB, mains above the fill by 4.0 dB before and 4.0 dB after
  Protection subsonic high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  DSP linter pass
  Flags      DISTANCE_EXCEEDS_20MS_DELAY_CAP_WARN, NON_NEGATIVE_DELAY_BOUND_VERIFIED, CUT_ONLY_NO_BOOST_VERIFIED
  Advice     The alignment needs 31.14 ms, above the cap of 20 ms: separate the zones acoustically or lower the fill, but do not raise the delay.
  Advice     The fill is still heard 9.14 ms before the mains, so it draws the image to itself.
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

`residual_delay_gap_ms` is what is missing. Do not look for a way around the cap. Instead:

- **Separate the zones acoustically:** close the door, turn the patio speakers away from the garage, or put something solid in between.
- **Lower the fill,** so that it covers only its own listeners.
- **Move the fill closer** to the mains, or let the patio be a zone of its own.

## The 3 dB bleed margin and the cut-only trim

The precedence effect weakens when the later sound is the louder one. While the door is `open` or `partially_open`, the fill therefore has to be at
least 3 dB below the mains at the boundary, which is the door line. If it is louder, it is cut:

```text
trim = (primary - 3) - secondary                     (84 - 3) - 86 = -5 dB
trim is limited to -18 ... 0 dB
```

- A fill that is already quiet enough stays at 0 dB. **It is never boosted,** because a boost takes headroom and drives the speaker harder.
- If even -18 dB is not enough, the verdict is `warn`: turn the fill down at its amplifier.
- With the door `closed` the zones count as isolated and there is no trim. The delay stays, so that nothing jumps when the door opens. Calculate again
  with the door open before you play that way, because the trim is then missing.

Measure both levels at the door line, one zone at a time, with the same pink noise and the same meter setting.

## The flags

| Flag | Meaning |
| --- | --- |
| `ZONE_HAAS_ALIGNED_OPTIMAL` | The whole ideal delay fits below the cap |
| `DISTANCE_EXCEEDS_20MS_DELAY_CAP_WARN` | The ideal delay is above 20 ms and was capped |
| `SECONDARY_FILL_CUT_TRIM_APPLIED` | The fill is cut for the bleed margin |
| `CLOSED_DOOR_ISOLATED_ZONES` | The door is closed, so there is no trim |
| `NON_NEGATIVE_DELAY_BOUND_VERIFIED` | The delay is within 0 to 20 ms |
| `CUT_ONLY_NO_BOOST_VERIFIED` | The trim is 0 dB or less |

## The configuration

| Outputs | Zone | Filters in order |
| --- | --- | --- |
| 0, 1 | Primary garage left, right | subsonic high-pass, limiter |
| 2, 3 | Secondary fill left, right | subsonic high-pass, delay, trim, limiter |

The capture and playback devices are `Stdin` and `Stdout` placeholders at 48 kHz: put in your own.

The box type applies to both zones. If only one is ported, enter that one, and if both are, enter the higher tuning Fb. Without
`subsonic_hpf_hz` the high-pass is on its lowest safe frequency:

<!-- exit 0 -->
```sh
python3 -m garage_audio.zone_bleed_delay_engine --preset closed_door_ported_shop_isolated
```

```text
closed_door_ported_shop_isolated: pass, 5 m, door closed
  Flight     14.57 ms (c 343.2 m/s), first comb notch without a delay 34.3 Hz
  Delay      primary 0.00 ms, secondary 16.57 ms (ideal 16.57 ms, missing 0.00 ms)
  Precedence fill heard 2.00 ms after the mains
  Level      secondary trim 0.0 dB, mains above the fill by -8.0 dB before and -8.0 dB after
  Protection subsonic high-pass 35 Hz (floor 33.75 Hz), limiter -1 dBFS
  DSP linter pass
  Flags      ZONE_HAAS_ALIGNED_OPTIMAL, CLOSED_DOOR_ISOLATED_ZONES, NON_NEGATIVE_DELAY_BOUND_VERIFIED, CUT_ONLY_NO_BOOST_VERIFIED
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

## Safety bounds

| What | Bound |
| --- | --- |
| Delay of the mains | always 0 ms |
| Delay of the fill | 0 to 20 ms |
| Trim of the fill | -18 to 0 dB |
| Distance | above 0, at most 100 m; outside 0.5 to 25 m with a note |
| Haas offset | 0 to 15 ms; above 8 ms with a note |
| Limiter | -12 to -0.1 dBFS, last in every chain |
| Subsonic high-pass | at least 18 Hz, for a ported box at least max(18 Hz, 0.75 x Fb) |
| DSP linter | no violation and no warning |

A value outside is refused. `--allow-negative-delay`, `--allow-delay-above-20ms` and `--allow-positive-zone-boost` exist only to be refused.

## What it does not know

- **Latency.** Both zones have to come from the same clock, best from one 4-channel interface. For network, Bluetooth or separate players, line up
  their latency first with the [zone sync planner](zone-sync.md).
- **Other places.** The delay is right for listeners at the fill, on the line from the mains. Every metre changes it by up to 2.9 ms, and in
  the garage the fill is always late. Aim the fill away from the garage.
- **The comb filter that is left.** Even 2 ms apart, two copies interfere. The 3 dB margin makes the notches shallower but does not remove them.
- **Hearing safety and neighbors.** A trim for the bleed margin says nothing about either.

Check it with a click track at a low level: from the driveway it should be one click that comes from the garage.

## See also

- [Multi-zone garage and patio guide](MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md)
- [Zone sync, open garage door and garage climate guide](guides/zone-sync-and-garage-climate-guide.md)
- [Open door advisor](open-door-advisor.md), for the level on the driveway
- [Acoustic leakage and neighbor engine](acoustic-leakage-neighbor-engine.md)
