# Speaker impedance and wiring guide

Find out what load your speakers put on **one amplifier channel** before you connect them, whether the amplifier can take
it, and which wiring is safer. The code is `garage_audio/speaker_impedance_wiring_engine.py`. It needs Python 3 and nothing
else. It is read-only: it opens no audio device, plays nothing and applies nothing.

**Switch the amplifier off and unplug it before you change any wiring.**

## Quick start

Run these from the top folder of the repository:

```console
$ python3 -m garage_audio.speaker_impedance_wiring_engine --list-presets
two_8ohm_parallel_on_4ohm_amp_safe
    Two 8 ohm speakers in parallel on a 4 ohm stable amplifier
four_8ohm_2s2p_garage_ceiling_safe
    Four 8 ohm ceiling speakers, two branches of two in series
three_8ohm_parallel_overload_warning
    Three 8 ohm speakers in parallel overload a 4 ohm amplifier
mixed_4ohm_8ohm_parallel_imbalance
    A 4 ohm and an 8 ohm speaker in parallel on a 2 ohm stable amplifier
patio_70v_6_speakers_headroom_safe
    Six patio speakers on a 70 V line, 80 W of taps on 120 W
unsafe_allow_below_min_impedance
    REFUSED: asks to accept a load below the minimum of the amplifier
unsafe_70v_tap_exceeds_amp
    REFUSED: 180 W of taps on a 120 W amplifier
```

Two 8 ohm speakers in parallel are fine on an amplifier that is stable at 4 ohm:

```console
$ python3 -m garage_audio.speaker_impedance_wiring_engine --preset two_8ohm_parallel_on_4ohm_amp_safe
PASS  Two 8 ohm speakers in parallel on a 4 ohm stable amplifier
Wiring:    2 in parallel
Load:      4.000 ohm nominal, 3.000 ohm minimum
Amplifier: 4.000 ohm stable (dips to 3.000 ohm), 100 W
Speakers:
  Speaker 1: 50.00 W (50.0 %), 106.0 dB SPL, +0.0 dB
  Speaker 2: 50.00 W (50.0 %), 106.0 dB SPL, +0.0 dB
Trim 0.00 dB, limiter -1 dBFS, dsp_linter pass
Read-only: calculated from data sheet values, nothing was measured or applied. Switch the amplifier off and unplug it before you change any wiring.
```

A third one is too much:

```console
$ python3 -m garage_audio.speaker_impedance_wiring_engine --preset three_8ohm_parallel_overload_warning
FAIL  Three 8 ohm speakers in parallel overload a 4 ohm amplifier
Wiring:    3 in parallel
Load:      2.667 ohm nominal, 2.000 ohm minimum
Amplifier: 4.000 ohm stable (dips to 3.000 ohm), 100 W
Speakers:
  Speaker 1: 33.33 W (33.3 %), 104.2 dB SPL, +0.0 dB
  Speaker 2: 33.33 W (33.3 %), 104.2 dB SPL, +0.0 dB
  Speaker 3: 33.33 W (33.3 %), 104.2 dB SPL, +0.0 dB
IMPEDANCE_BELOW_AMP_MIN: The load is too low for the amplifier: nominal 2.667 ohm is below 4.000 ohm and minimum 2.000 ohm is below 3.000 ohm.
  -> Rewire from 2.67 ohm to 3 in series = 24 ohm.
  -> Use a dedicated 3-channel amplifier with one speaker per channel, and set each level on its own.
  -> Or keep the wiring with an amplifier that is stable at 2.66 ohm or less.
Trim -3.53 dB, limiter -1 dBFS, dsp_linter pass
Read-only: calculated from data sheet values, nothing was measured or applied. Switch the amplifier off and unplug it before you change any wiring.
```

| Option | What it does |
|---|---|
| `--preset NAME` | Judges a built-in setup |
| `--input PATH` | Judges a [JSON file](#your-own-speakers) |
| `--list-presets` | Lists the built-in setups |
| `--json` | Prints the whole report, with the CamillaDSP configuration and its lint result |
| `--emit-yaml` | Prints the CamillaDSP configuration |

The exit status is `0` for every report, **also one with the verdict FAIL**, and `2` if the request is refused. Scripts must
read `verdict` or `flags`.

## Which wiring

| Wiring | Load | Four 8 ohm speakers | Good for |
|---|---|---|---|
| `parallel` | 1/Z = sum of 1/Zi | 2 ohm | Two 8 ohm speakers on a 4 ohm amplifier |
| `series` | Z = sum of Zi | 32 ohm | Equal speakers, if little power is enough |
| `series_parallel` (2S2P) | Series branches in parallel | 8 ohm | Four equal ceiling speakers on one channel |
| `70v_constant_voltage` | 70.7² / total tap watts | Depends on the taps | Many speakers and long runs, such as a patio |

`single` is one speaker alone.

- **Parallel:** plus to plus and minus to minus. Every speaker gets the same voltage, so one of 4 ohm takes twice the power
  of one of 8 ohm. Each speaker you add lowers the load.
- **Series:** one after the other. All get the same current, so the higher impedance takes more power. Impedance changes with
  frequency, so different models in series bend each other's response. Use equal speakers only. If one fails open, all stop.
- **2S2P:** connect 1 and 2 in series, 3 and 4 in series, then both pairs in parallel. Four equal speakers have the impedance
  of one. The engine takes the speakers in the order you list them. It needs an even number of at least 4. `series_count`
  and `parallel_count` choose other shapes, such as 3S2P.
- **70 V line:** each speaker has a transformer, and its tap sets the power. Add up the taps and keep 20 % of the amplifier
  free. It needs a 70 V amplifier: never connect an 8 ohm speaker without a transformer to the line. The transformers also
  need a high-pass against deep bass, which this engine does not add.

A higher load is safe, but the amplifier gives less power into it: about half for twice the impedance. The watts and SPL in
the report assume that the channel delivers its rated power, so give `drive_watts` if you know the power at your load.

## Why the minimum matters more than nominal ohms

"8 ohm" is a label. The impedance of a real speaker moves with frequency, and at its lowest point it draws the most
current. A speaker sold as 8 ohm can dip to 3 ohm, and two of those in parallel are 1.5 ohm at that frequency.

Look for "minimum impedance" in the data sheet and enter it as `z_min_ohm`. Without it, the engine takes 0.75 times the
nominal value, which is a usual dip and not the worst there is. Different speakers are taken to dip at the same frequency,
which is the worst case.

The load is too low if one of these is true:

- The nominal load is below the minimum of the amplifier.
- The minimum load is below 0.75 times the minimum of the amplifier.

## How not to blow a channel

A load that is too low draws more current than the amplifier can deliver. It overheats, shuts down or fails, often only
after an hour at a party in a hot garage.

1. Read the minimum load **per channel** at the amplifier. In bridged mode it is usually twice as high.
2. Run the engine with all speakers of that channel.
3. If it says FAIL, do not connect the load. Rewire it or use one channel per speaker.

The trim in the report is a second line of defense and not a fix. It limits the current to that of the lowest permitted
load at the same volume setting. Another source or the volume knob can undo it.

## Flags

| Flag | Verdict | Meaning |
|---|---|---|
| `IMPEDANCE_BELOW_AMP_MIN` | FAIL | The nominal or the minimum load is too low |
| `MIXED_SERIES_SPEAKERS_FR_DISTORTION` | WARN | Different speakers are in series, also inside a branch. A different model, impedance or sensitivity counts |
| `POWER_IMBALANCE_PARALLEL` | WARN | The power of parallel speakers or branches differs by 2 dB or more. Not used for 70 V, where taps differ on purpose |
| `TAP_OVERLOAD_70V` | WARN | The taps need more than 80 % of the amplifier |

## A 4 ohm and an 8 ohm speaker together

```console
$ python3 -m garage_audio.speaker_impedance_wiring_engine --preset mixed_4ohm_8ohm_parallel_imbalance
WARN  A 4 ohm and an 8 ohm speaker in parallel on a 2 ohm stable amplifier
Wiring:    2 in parallel
Load:      2.667 ohm nominal, 2.000 ohm minimum
Amplifier: 2.000 ohm stable (dips to 1.500 ohm), 150 W
Speakers:
  Workbench: 100.00 W (66.7 %), 108.0 dB SPL, +0.0 dB
  Door: 50.00 W (33.3 %), 106.0 dB SPL, -2.0 dB
POWER_IMBALANCE_PARALLEL: The power of the parallel branches differs by 3.01 dB.
  -> Use a dedicated 2-channel amplifier with one speaker per channel, and set each level on its own.
  -> Or use speakers of equal impedance on this channel.
Trim 0.00 dB, limiter -1 dBFS, dsp_linter pass
Read-only: calculated from data sheet values, nothing was measured or applied. Switch the amplifier off and unplug it before you change any wiring.
```

## A patio on a 70 V line

```console
$ python3 -m garage_audio.speaker_impedance_wiring_engine --preset patio_70v_6_speakers_headroom_safe
PASS  Six patio speakers on a 70 V line, 80 W of taps on 120 W
Wiring:    70 V line with 6 taps
Load:      62.481 ohm nominal, 46.861 ohm minimum
Amplifier: 41.654 ohm stable (dips to 31.241 ohm), 120 W
70 V line: 80 W of taps, 33.3 % headroom
Speakers:
  Patio 1: 15.00 W (18.8 %), 99.8 dB SPL, +0.0 dB
  Patio 2: 15.00 W (18.8 %), 99.8 dB SPL, +0.0 dB
  Patio 3: 15.00 W (18.8 %), 99.8 dB SPL, +0.0 dB
  Patio 4: 15.00 W (18.8 %), 99.8 dB SPL, +0.0 dB
  Patio 5: 10.00 W (12.5 %), 98.0 dB SPL, -1.8 dB
  Patio 6: 10.00 W (12.5 %), 98.0 dB SPL, -1.8 dB
Trim 0.00 dB, limiter -1 dBFS, dsp_linter pass
Read-only: calculated from data sheet values, nothing was measured or applied. Switch the amplifier off and unplug it before you change any wiring.
```

## Your own speakers

Save this as `speakers.json` and run `python3 -m garage_audio.speaker_impedance_wiring_engine --input speakers.json`:

```json
{
  "label": "Workshop ceiling",
  "topology": "series_parallel",
  "series_count": 2,
  "amp_min_stable_ohm": 4,
  "amp_rated_watts": 60,
  "speakers": [
    {"name": "Front left", "model": "ceiling-8", "z_nominal_ohm": 8, "z_min_ohm": 4.6, "sensitivity_db": 88},
    {"name": "Rear left", "model": "ceiling-8", "z_nominal_ohm": 8, "z_min_ohm": 4.6, "sensitivity_db": 88},
    {"name": "Front right", "model": "ceiling-8", "z_nominal_ohm": 8, "z_min_ohm": 4.6, "sensitivity_db": 88},
    {"name": "Rear right", "model": "ceiling-8", "z_nominal_ohm": 8, "z_min_ohm": 4.6, "sensitivity_db": 88}
  ]
}
```

For a 70 V line, give every speaker `tap_watts`; `amp_min_stable_ohm` and `z_nominal_ohm` are then optional. Other optional
fields are `drive_watts`, `trim_db`, `limiter_dbfs`, `eq` (a list of `type`, `freq_hz`, `gain_db` and `q`) and
`output_channels` (1 to 8, by default 2). Unknown fields are refused, so a typing error cannot pass unnoticed.

## CamillaDSP configuration

```console
$ python3 -m garage_audio.speaker_impedance_wiring_engine --preset four_8ohm_2s2p_garage_ceiling_safe --emit-yaml
# Four 8 ohm ceiling speakers, two branches of two in series
# 2S2P: 8.000 ohm nominal, 6.000 ohm minimum, verdict PASS
# Replace both device names, and set the format and channel counts of your interface.
# Every output carries this same load. Never boost, and never remove the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  protection_trim:
    type: Gain
    parameters:
      gain: 0.0
      inverted: false
      mute: false
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
mixers:
  to_amplifier:
    channels:
      in: 2
      out: 2
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
            inverted: false
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
            inverted: false
pipeline:
  - type: Mixer
    name: to_amplifier
  - type: Filter
    channels: [0]
    names: [protection_trim, output_limiter]
  - type: Filter
    channels: [1]
    names: [protection_trim, output_limiter]
```

Every output has the trim, then your cuts, then the limiter. An even number of outputs alternates left and right; with an
odd number, all are mono. `dsp_linter` must find no violation and no warning, or nothing is printed. Replace the device names
and check the file again with the [DSP linter](dsp-linter.md) before you use it.

## Safety bounds

These are refused with the exit status `2`, and with `SpeakerImpedanceWiringError` in Python. No option turns them off.

- `allow_below_min_impedance`, unless it is `false`
- An impedance, minimum or rated power of 0 or less, and `z_min_ohm` above `z_nominal_ohm`
- `series_parallel` with fewer than 4 speakers, an odd number, or branches that do not come out even
- A tap of 0 W or less, and taps that need more than the rated power of the amplifier
- Any boost: trim, peaking filter and shelves are 0 dB or less
- A shelf with Q above 0.7071
- A limiter outside -12.0 to -0.1 dBFS
- An unknown topology, an empty speaker list, and anything that is not a finite number

The two presets that show it:

```console
$ python3 -m garage_audio.speaker_impedance_wiring_engine --preset unsafe_allow_below_min_impedance
error: allow_below_min_impedance: is always refused, a load below the minimum of the amplifier can destroy it
```

```console
$ python3 -m garage_audio.speaker_impedance_wiring_engine --preset unsafe_70v_tap_exceeds_amp
error: speakers: 180 W of taps exceed the 120 W of the amplifier
```

## Related pages

- [Amplifier matching](amp-matching.md): power, level and cable of one channel
- [Speaker wire and damping factor](speaker-wire-damping-engine.md): is the wire thick enough
- [Cabling advisor](cabling-advisor.md): cable types, and where they may run
- [Passive crossover network engine](passive-crossover-network-engine.md): the load of a crossover
- [Multi-zone garage and patio guide](MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md)
