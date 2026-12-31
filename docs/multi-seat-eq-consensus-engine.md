# Multi-seat listening-zone and EQ consensus engine

An EQ that is perfect at the workbench can make the seat by the lift worse. This engine takes the measured levels of 2 to 8 seats, gives each seat
a weight, and finds one set of **cuts** that brings them all closer to a target. Then it writes the CamillaDSP configuration for stereo, 2.1 or
bi-amp, and has it checked by the [DSP linter](dsp-linter.md). The code is `garage_audio/multi_seat_eq_consensus_engine.py`, standard library
and this repository only.

**It only cuts, and it never boosts.** Settings that break a [safety rule](#hard-safety-bounds) give exit status 2 and no configuration.

It is read-only: it plays nothing, opens no device and applies nothing. Every report is marked `"applied": false` and
`"live_sound_changed": false`.

**One EQ for all seats cannot make the seats more alike.** It shifts every seat by the same dB, so the spatial deviation and the spread of every
band are the same before and after. The score rises only because the seats get closer to the target. To reduce the difference between seats, move
the speaker or the seat, treat the room, or [integrate a second sub](multisub-optimizer-engine.md).

## Run in 10 seconds

From the root of the checkout:

<!-- exit 0 -->
```sh
python3 -m garage_audio.multi_seat_eq_consensus_engine consensus --preset two-bay-workbench-and-hood
```

```text
two-bay-workbench-and-hood: pass
  Score (fit to target, 0 to 100)  76.18 -> 86.96
  Worst-seat RMS error, dB         2.33 -> 1.30
  Seat           RMS before  RMS after  delta
    workbench         2.33       0.83  -1.50
    hood              1.93       1.30  -0.63
  Cuts:
         80 Hz  Q 1.4    -6.5 dB
        125 Hz  Q 4.3    -2.5 dB
  A global EQ shifts every seat by the same dB: spatial deviation and spread are unchanged. The score measures fit to the target, not seat-to-seat variation.
Read-only: no sound was played and no setting was applied.
```

## Commands

`python3 -m garage_audio.multi_seat_eq_consensus_engine COMMAND (--preset NAME | --input FILE) [--json]`

| Command | What it shows |
|---|---|
| `analyze` | The statistics and the class of every band |
| `seats` | How far each seat is from the target |
| `consensus` | The cuts, with score, worst-seat error and every seat before and after |
| `compare` | No EQ, the filters stated in the file, and the consensus cuts |
| `dsp-config` | The CamillaDSP YAML; `--topology stereo`, `2.1` or `biamp` overrides the one of the setup |
| `presets` | The presets with their verdicts (no source needed) |
| `thresholds` | Every named limit (no source needed) |

Exit status: **0** pass, **1** warn, **2** fail, refused or unusable input. `presets` and `thresholds` are listings and give 0.
A pipe that is closed early (`| head`) changes nothing and prints no traceback.

## Your own garage

Measure each seat with the same level and the same microphone, and read the levels at these 29 nominal 1/3-octave bands (Hz): 25, 31.5, 40, 50,
63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000.
The file is JSON, at most 256 KB. Each list has 29 numbers; they are shortened here.

```json
{
  "name": "my garage",
  "seats": [
    {"name": "workbench", "weight": 3, "spl_db": [78.0, 79.5, "... 29 values"]},
    {"name": "lift", "weight": 1, "spl_db": [75.0, 77.0, "... 29 values"]}
  ],
  "target_db": [6.0, 6.0, "... 29 values"],
  "alignment": "global_offset",
  "system": {"topology": "2.1", "crossover_hz": 80, "sub_delay_ms": 3.5},
  "solver": {"max_filters": 6, "max_cut_db": 9, "max_q": 4.3, "guard_db": 0.5}
}
```

Only `seats` with `spl_db` is required. `target_db` is flat if left out. A weight is 0 or more, and not all weights may be 0. A seat with weight 0
is listed but counts nowhere: not in the statistics, the score or the guard. Seat names must differ, ignoring case. Values that are not finite,
a wrong number of bands, unknown fields, no seat and more than 8 seats are input errors. One seat (or one seat with weight) is accepted with the
verdict `warn`, as nothing can be said about the room.

`system` takes `topology`, `crossover_hz` (40 to 200, 2.1), `sub_delay_ms`, `tweeter_hpf_hz`, `enclosure` (`sealed` or `ported`),
`port_tuning_hz`, `subsonic_hpf_hz`, `limiter_dbfs`, `sweep_dbfs`, `identify_dbfs` and `play_minutes`. Bi-amp has no default tweeter high-pass:
state the one that your tweeter needs, at least 800 Hz, as `"tweeter_hpf_hz"` under `"system"`. `sweep_dbfs` (default −20) and `identify_dbfs`
(default −30) are the levels of this setup; the [hard ceilings](#hard-safety-bounds) are −12 and −20 dBFS. `eq` is a list of
`{"type", "freq_hz", "q", "gain_db"}` that you want to check and compare. These stated filters are never written to the configuration, which
holds the consensus cuts only; a comment in the output of `dsp-config` says so.

## Method

### Target alignment

`global_offset` (default) adds **one** offset to the whole target: the weighted mean of seat level minus target over all seats and the bands from
200 to 2000 Hz. `absolute` uses the target as given; use it if your target and your measurement share a reference. No seat is ever aligned on its
own, as that would hide the level differences between the seats. The offset is in every report.

### Figures per band

Over the seats with a weight above 0, with the weights w scaled to a sum of 1, levels L and target T:

| Field | Formula |
|---|---|
| `mean_db` | sum of w × L |
| `power_mean_db` | 10 × log10(sum of w × 10^(L / 10)) |
| `std_db` | square root of the sum of w × (L − `mean_db`)² |
| `spread_db` | highest L − lowest L |
| `worst_deviation_db` | highest \|L − T\| (the minimax figure) |

### Classes

The first rule that holds wins:

| Class | Rule | What happens |
|---|---|---|
| `consistent_peak` | A seat is 3 dB or more above target, the spread is at most 6 dB, and such seats have 66 % or more of the weight | The excess of `mean_db` is cut in full |
| `cancellation_null` | A seat is 8 dB or more below target | No cut wanted and never a boost; warn: move the seat or speaker, or add a second sub |
| `localized_peak` | A seat is 3 dB or more above target and the spread is above 6 dB | Half of the excess is cut; warn |
| `minor_peak` | Any other seat 3 dB or more above target | The excess is cut |
| `ok` | Everything else | The excess of `mean_db` over target, if 1 dB or more, can still be cut |

### Search

The search is greedy and deterministic. Filter centres are the bands where at least 1 dB of cut is wanted. Each step adds the one peaking filter
(Q from 0.7 to 4.3, gain in steps of 0.5 dB) that brings the response closest to the wanted cuts, using the true RBJ biquad magnitude at 48 kHz.
A filter is rejected if:

* it raises the RMS error of any seat with a weight by more than the guard (`guard_db`, default 0.5 dB, 0 to 3);
* all filters together would cut a null band by more than 1.5 dB, or any band by more than `max_cut_db`;
* it raises the score by less than 0.1.

The guard is checked again on the rounded filters that are written. If no cut is useful, the result is **zero filters**, and the report says so.
A greedy search is not proof of the best possible set.

### Score

With the RMS error e of a seat (over the 29 bands), 0 to 100:

100 × (0.75 × weighted mean of exp(−e / 8) + 0.25 × exp(−highest e / 8))

100 means that every seat is on the target at every band. **The score is the fit to the target.** It is not a measure of how alike the seats are.

`python3 -m garage_audio.multi_seat_eq_consensus_engine thresholds` shows every number above.

## Hard safety bounds

No option relaxes these. Both ends are allowed.

| Setting | Bound |
|---|---|
| Limiter | −12 to −0.1 dBFS, on every output, last in its chain |
| EQ and shelves | 0 dB or lower |
| Shelf Q | 0.7071 or lower |
| Sweep ceiling | −12 dBFS or lower |
| Identify ceiling | −20 dBFS or lower |
| Bi-amp tweeter high-pass | mandatory, 800 Hz or higher |
| Sub delay | 0 to 20 ms |
| Ported subsonic high-pass | at least the higher of 18 Hz and 0.7 × port tuning |
| Play time | above 0, at most 240 min |

The YAML is written first and then read back, and that text is what is audited and linted: the master volume limit is 0 dB, only the listed filter
types are present, no mixer source has a gain above 0 dB, no summed output can exceed 0 dB, and no processor, bypass or mixer after a limiter is allowed.
The configuration is printed only if dsp_linter gives `pass` with no warning. The sweep, identify and play limits are stated in the comments:
**CamillaDSP does not enforce them.**

## Use cases

### A dip that no EQ can fill

<!-- exit 1 -->
```sh
python3 -m garage_audio.multi_seat_eq_consensus_engine consensus --preset severe-seat-null-divergence-warn
```

```text
severe-seat-null-divergence-warn: warn
  Score (fit to target, 0 to 100)  75.67 -> 81.06
  Worst-seat RMS error, dB         3.20 -> 3.18
  Seat           RMS before  RMS after  delta
    bench             1.36       0.41  -0.95
    lift              1.36       0.41  -0.95
    stool             3.20       3.18  -0.02
  Cuts:
         63 Hz  Q 4.3    -4.0 dB
        125 Hz  Q 4.3    -4.5 dB
  A global EQ shifts every seat by the same dB: spatial deviation and spread are unchanged. The score measures fit to the target, not seat-to-seat variation.
  WARN: 80 Hz: cancellation null at stool. No boost: move the seat or the speaker, or integrate a second sub.
Read-only: no sound was played and no setting was applied.
```

The stool stays almost as far off as before. That is the honest result: move it.

### A peak at one seat only

<!-- exit 1 -->
```sh
python3 -m garage_audio.multi_seat_eq_consensus_engine seats --preset localized-toolchest-peak-warn
```

```text
localized-toolchest-peak-warn: warn
  Seat          weight  RMS error  highest at Hz    lowest at Hz
  bench              1       1.19     +5.0     63     +0.0     25
  lift               1       1.19     +5.0     63     +0.0     25
  toolchest          1       2.36    +11.0    160     +0.0     25
  WARN: 160 Hz: local peak at toolchest. Only a dampened cut; check what is near that seat.
Read-only: no sound was played and no setting was applied.
```

### One seat that counts most

<!-- exit 0 -->
```sh
python3 -m garage_audio.multi_seat_eq_consensus_engine compare --preset weighted-workbench-priority
```

```text
weighted-workbench-priority: pass
  EQ           filters   score  worst RMS dB  guard broken at
  flat               0   86.15          1.34  -
  stated             0   86.15          1.34  -
  consensus          2   89.23          0.94  -
  A global EQ shifts every seat by the same dB: spatial deviation and spread are unchanged. The score measures fit to the target, not seat-to-seat variation.
Read-only: no sound was played and no setting was applied.
```

### The CamillaDSP configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.multi_seat_eq_consensus_engine dsp-config --preset three-zone-shop-uniform
```

```yaml
# Consensus EQ: three-zone-shop-uniform (2.1)
# Outputs: 0 left, 1 right, 2 sub
# Replace both device names, and set the format and channel counts of your interface.
# Play cap: 240 min. This setup's levels: sweeps at most -20 dBFS (hard ceiling -12), identify at most -30 dBFS (hard ceiling -20).
# CamillaDSP does not enforce the play cap or these levels.
# Never boost, and never remove the limiter or a high-pass.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 3, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  consensus_1: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 100.0, "q": 4.3, "gain": -2.0}}
  consensus_2: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 125.0, "q": 3.0, "gain": -5.0}}
  main_highpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 80.0, "order": 4}}
  sub_lowpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 80.0, "order": 4}}
  sub_delay: {"type": "Delay", "parameters": {"delay": 3.5, "unit": "ms", "subsample": true}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
mixers:
  split: {"channels": {"in": 2, "out": 3}, "labels": ["left", "right", "sub"], "mapping": [{"dest": 0, "sources": [{"channel": 0, "gain": 0.0, "inverted": false}]}, {"dest": 1, "sources": [{"channel": 1, "gain": 0.0, "inverted": false}]}, {"dest": 2, "sources": [{"channel": 0, "gain": -6.0206, "inverted": false}, {"channel": 1, "gain": -6.0206, "inverted": false}]}]}
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["consensus_1", "consensus_2"]}
  - {"type": "Mixer", "name": "split"}
  - {"type": "Filter", "channels": [0], "names": ["main_highpass", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["main_highpass", "limiter"]}
  - {"type": "Filter", "channels": [2], "names": ["sub_lowpass", "sub_delay", "limiter"]}
```

Put your own device names in, and check the file with `camilladsp --check` before you use it.

### A boost that is refused

<!-- exit 2 -->
```sh
python3 -m garage_audio.multi_seat_eq_consensus_engine dsp-config --preset unsafe-null-boost-fail
```

```text
# unsafe-null-boost-fail: fail, no configuration
#   eq[0]: a gain of +6 dB is a boost; EQ and shelves only cut.
#   eq[0]: null boost refused. 80 Hz: cancellation null at bench, lift. No boost: move the seat or the speaker, or integrate a second sub.
```

## Presets

<!-- exit 0 -->
```sh
python3 -m garage_audio.multi_seat_eq_consensus_engine presets
```

```text
two-bay-workbench-and-hood         pass  2 seats. Two seats with the same bass peaks
three-zone-shop-uniform            pass  3 seats. Three zones that are much alike, 2.1
corner-boom-all-seats              pass  4 seats. A corner sub that booms at every seat, ported, 2.1
localized-toolchest-peak-warn      warn  3 seats. WARN: a peak at the tool chest only
severe-seat-null-divergence-warn   warn  3 seats. WARN: one seat in a deep null at 80 Hz
weighted-workbench-priority        pass  3 seats. The workbench counts four times, bi-amp
single-seat-degenerate-warn        warn  1 seat. WARN: one seat only
unsafe-null-boost-fail             fail  2 seats. FAIL: a boost is asked for in a null
```

The presets are made-up levels, not measurements. Only `weighted-workbench-priority` states a tweeter high-pass, so `--topology biamp` is refused
for the others. For bi-amp, put your own seats into a file with `"tweeter_hpf_hz"` (800 Hz or higher) under `"system"`.

## Model limits

* The input is what you measured. Noise, a different microphone position or level, and smoothing all change the result. Nothing is measured here.
* 29 band levels say nothing about phase, decay or narrow resonances between the bands. The filters are judged at the band centres only.
* The nominal band values are used as frequencies.
* The sub, the crossover, the delay and the port high-pass are written to the configuration but are not part of the score: it is the effect of
  the EQ on your measured levels. Measure again with the configuration running.
* A peaking filter acts on every seat and every output alike.
* The thresholds are judgement, not a standard.
* Start with the amplifiers turned down.
