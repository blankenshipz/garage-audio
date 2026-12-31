# Subwoofer and main crossover topology

The slope you set in the DSP is not the slope you hear. Your mains roll off by themselves in the bass, and that adds to
the electronic high-pass. This tool calculates both together, tries crossover frequencies, filters, polarity and delay,
and gives you the combination with the smoothest sum, as a report or as a CamillaDSP configuration.

It only calculates. It opens no audio device or network connection and changes nothing. It needs Python and this
repository, no other packages.

## Quick start

1. Find the f3 of your mains (the frequency where they are 3 dB down) and whether they are sealed or ported. For the
   sub, find the port tuning, or the f3 if it is sealed. Data sheets are a start, a nearfield measurement is better.
2. Run the tool with those values:

```console
$ python3 -m garage_audio.sub_main_crossover_topology_engine --main-f3-hz 80 --sub-fb-hz 25 --fc-min-hz 70 --fc-max-hz 100
Mains: sealed, f3 80 Hz, Q 0.707
Sub: sealed, 25 Hz, natural low-pass 250 Hz
Best of 252:
  90 Hz, main LR2, sub BW2, sub inverted, main +0.85 ms: ripple 0.13 dB, phase +60.2 deg
  acoustic level at Fc: main -8.1 dB, sub -3.1 dB
Next:
  85 Hz, main LR2, sub BW2, sub inverted, main +0.88 ms: ripple 0.14 dB, phase +62.2 deg
  95 Hz, main LR4, sub BW3, sub normal, sub +0.55 ms: ripple 0.14 dB, phase +60.4 deg
  100 Hz, main LR4, sub BW3, sub normal, sub +0.53 ms: ripple 0.17 dB, phase +59.7 deg
  100 Hz, main BW4, sub BW4, sub normal, main +0.07 ms: ripple 0.23 dB, phase +83.1 deg
Symmetric or asymmetric at 90 Hz, +0.17 octaves from the f3 of the mains:
  symmetric as is     90 Hz, main LR4, sub LR4, sub normal, no delay: ripple 3.15 dB, phase +87.8 deg
  asymmetric as is    90 Hz, main LR4, sub BW3, sub normal, no delay: ripple 0.71 dB, phase +42.8 deg
  symmetric aligned   90 Hz, main LR4, sub LR4, sub inverted, sub +2.94 ms: ripple 0.33 dB, phase +3.0 deg
  asymmetric aligned  90 Hz, main LR4, sub BW3, sub normal, sub +0.55 ms: ripple 0.24 dB, phase +60.6 deg
  asymmetric improves as is by +2.44 dB of ripple and +45.0 deg of phase
  asymmetric improves aligned by +0.09 dB of ripple and -57.6 deg of phase
Note: Distances are not in the model. For every metre that one branch is closer to you, delay it 2.9 ms more.
```

3. Add `--yaml` for the configuration, replace the placeholder device names, and add the delay for your distances.
4. Measure at your seat before you trust it. See the [measurement workflow](measurement-workflow.md).

Without `--fc-min-hz` and `--fc-max-hz` it tries 50 to 140 Hz in steps of 5 Hz.

## Electronic and acoustic slopes

| Part | Model |
| --- | --- |
| sealed mains | second-order high-pass, 3 dB down at `--main-f3-hz`; `--main-q` is `butterworth` (0.7071), `bessel` (0.577) or your Qtc |
| ported mains | fourth-order Butterworth high-pass at `--main-f3-hz` |
| sealed sub | second-order Butterworth high-pass at `--sub-fb-hz` |
| ported sub | fourth-order Butterworth high-pass at `--sub-fb-hz`, plus the electronic subsonic filter |
| top end of the sub | second-order Butterworth low-pass at `--sub-natural-lpf-hz`, default 250 Hz |

The electronic filters are `LR2`, `LR4`, `LR8`, `BW2`, `BW3` and `BW4`: Linkwitz-Riley or Butterworth, and the order.
Each order is 6 dB per octave.

The orders add up. A sealed main with an f3 of 80 Hz and an electronic `BW2` high-pass at 80 Hz is *exactly* an
acoustic LR4: two equal second-order Butterworth filters in a row. An electronic `LR4` on the same speaker is an acoustic
sixth-order filter, 9 dB down at 80 Hz instead of 6 dB.

## Why a crossover near f3 dips

An LR4 pair adds up flat because both halves are 6 dB down and in phase. The natural roll-off of the mains breaks
both. At its f3, a second-order roll-off takes away another 3 dB and turns the phase by 90 degrees, so the mains and
the sub no longer push together. A ported main turns it by 180 degrees there, and the two cancel.

The effect fades as you move the crossover up, but it is still visible one octave above f3. You can:

* **use a gentler electronic high-pass** on the mains, so that electronics and box together make the slope you want;
* **delay a branch**, which lines up the phase around the crossover;
* **cross higher**, if the sub is close enough to the mains not to be heard as a separate source.

```console
$ python3 -m garage_audio.sub_main_crossover_topology_engine --preset asymmetric_bw2_sealed_main_to_lr4
Mains: sealed, f3 80 Hz, Q 0.707
Sub: sealed, 25 Hz, natural low-pass 250 Hz
Best of 1:
  80 Hz, main BW2, sub LR4, sub normal, main +0.02 ms: ripple 0.68 dB, phase +0.1 deg
  acoustic level at Fc: main -6.0 dB, sub -6.1 dB
Symmetric or asymmetric at 80 Hz, +0.00 octaves from the f3 of the mains:
  symmetric as is     80 Hz, main LR4, sub LR4, sub normal, no delay: ripple 3.62 dB, phase +90.7 deg
  asymmetric as is    80 Hz, main BW2, sub LR4, sub normal, no delay: ripple 0.68 dB, phase +0.7 deg
  symmetric aligned   80 Hz, main LR4, sub LR4, sub normal, main +3.37 ms: ripple 0.53 dB, phase -6.4 deg
  asymmetric aligned  80 Hz, main BW2, sub LR4, sub normal, main +0.02 ms: ripple 0.68 dB, phase +0.1 deg
  asymmetric improves as is by +2.95 dB of ripple and +90.0 deg of phase
  asymmetric improves aligned by -0.15 dB of ripple and +6.3 deg of phase
Note: Distances are not in the model. For every metre that one branch is closer to you, delay it 2.9 ms more.
```

Read the last block like this:

* **As is** (no delay, normal polarity) the asymmetric `BW2`/`LR4` pair clearly beats the usual `LR4`/`LR4`, in ripple
  and in phase.
* **Aligned**, each pair with its own best delay, the difference in ripple is gone, and here `LR4`/`LR4` is even
  slightly smoother. It needs over 3 ms on the mains for that, while the asymmetric pair needs almost none.

So asymmetric filters are not always better. They get the sum right without using up delay, and they matter most when
the crossover is close to f3. A negative improvement in the report means that the symmetric pair won.

## How the search works

For every frequency and filter pair it calculates the complex response of both branches from Fc/2 to 2 Fc, and tries both
polarities and delays of up to 20 ms on either branch.

* **Ripple** is the highest minus the lowest level of the sum in that range.
* **Phase** is that of the mains against the sub at Fc, after delay and polarity. Zero is best.
* **Within a pair**, the delay with the lowest ripple wins, where 1 degree counts as 0.01 dB and 1 ms as 0.02 dB. That
  avoids long delays that gain next to nothing.
* **Between pairs**, the lowest ripple wins, and the phase error decides only between equal ripples.

The winner can therefore be a pair with a flat sum and a phase error of 60 or 90 degrees. That is normal for `LR2` on
real speakers and for `BW3`, but such a sum changes more when you move your head or the distances are off. If the ripples
are close, prefer an entry with a phase near zero, and pick it with `--main-hpf`, `--sub-lpf` and the frequency options.

## Presets

```console
$ python3 -m garage_audio.sub_main_crossover_topology_engine --list-presets
compact_sealed_mains_ported_sub_80hz   compact sealed mains, f3 70 Hz, with a ported sub tuned to 28 Hz, crossed at 80 Hz
ported_bookshelf_high_f3_100hz_relief  ported bookshelf mains, f3 65 Hz, relieved of the bass by crossing at 100 Hz
floorstanding_mains_60hz_lr4           ported floorstanding mains, f3 28 Hz, sealed sub, classic LR4/LR4 at 60 Hz
asymmetric_bw2_sealed_main_to_lr4      sealed mains, f3 80 Hz: an electronic BW2 makes an acoustic LR4, with an LR4 on the sub
unsafe_subsonic_below_floor            refused: a 20 Hz subsonic filter on a sub tuned to 40 Hz, which needs 28 Hz
unsafe_negative_delay                  refused: an alignment delay of -3 ms
```

Any other option replaces a value of the preset. The compact preset has a ported sub, so it gets a subsonic filter:

```console
$ python3 -m garage_audio.sub_main_crossover_topology_engine --preset compact_sealed_mains_ported_sub_80hz
Mains: sealed, f3 70 Hz, Q 0.707
Sub: ported, 28 Hz, natural low-pass 250 Hz, subsonic filter 19.6 Hz
Best of 36:
  80 Hz, main LR2, sub LR2, sub inverted, main +2.54 ms: ripple 0.07 dB, phase -57.5 deg
  acoustic level at Fc: main -8.0 dB, sub -6.1 dB
Next:
  80 Hz, main BW3, sub BW3, sub inverted, main +1.04 ms: ripple 0.30 dB, phase +75.7 deg
  80 Hz, main LR4, sub BW3, sub normal, main +0.84 ms: ripple 0.37 dB, phase -53.5 deg
  80 Hz, main BW2, sub BW4, sub normal, main +7.32 ms: ripple 0.43 dB, phase +74.8 deg
  80 Hz, main BW3, sub LR8, sub normal, main +6.89 ms: ripple 0.48 dB, phase -47.8 deg
Symmetric or asymmetric at 80 Hz, +0.19 octaves from the f3 of the mains:
  symmetric as is     80 Hz, main LR4, sub LR4, sub normal, no delay: ripple 0.71 dB, phase +15.7 deg
  asymmetric as is    80 Hz, main BW4, sub BW2, sub normal, no delay: ripple 0.60 dB, phase -74.3 deg
  symmetric aligned   80 Hz, main LR4, sub LR4, sub normal, main +0.54 ms: ripple 0.81 dB, phase +0.1 deg
  asymmetric aligned  80 Hz, main BW4, sub BW2, sub normal, main +0.04 ms: ripple 0.55 dB, phase -75.5 deg
  asymmetric improves as is by +0.11 dB of ripple and -58.7 deg of phase
  asymmetric improves aligned by +0.27 dB of ripple and -75.4 deg of phase
Note: Distances are not in the model. For every metre that one branch is closer to you, delay it 2.9 ms more.
```

Try your own idea with a fixed delay, polarity and filter pair:

```console
$ python3 -m garage_audio.sub_main_crossover_topology_engine --preset compact_sealed_mains_ported_sub_80hz --main-hpf BW2 --sub-lpf LR4 --delay-ms 1.5 --delay-branch main --polarity normal
Mains: sealed, f3 70 Hz, Q 0.707
Sub: ported, 28 Hz, natural low-pass 250 Hz, subsonic filter 19.6 Hz
Best of 1:
  80 Hz, main BW2, sub LR4, sub normal, main +1.50 ms: ripple 5.90 dB, phase -117.5 deg
  acoustic level at Fc: main -5.0 dB, sub -6.1 dB
Symmetric or asymmetric at 80 Hz, +0.19 octaves from the f3 of the mains:
  symmetric as is     80 Hz, main LR4, sub LR4, sub normal, no delay: ripple 0.71 dB, phase +15.7 deg
  asymmetric as is    80 Hz, main BW4, sub BW2, sub normal, no delay: ripple 0.60 dB, phase -74.3 deg
  symmetric aligned   80 Hz, main LR4, sub LR4, sub normal, main +1.50 ms: ripple 0.97 dB, phase -27.5 deg
  asymmetric aligned  80 Hz, main BW4, sub BW2, sub normal, main +1.50 ms: ripple 5.62 dB, phase -117.5 deg
  asymmetric improves as is by +0.11 dB of ripple and -58.7 deg of phase
  asymmetric improves aligned by -4.66 dB of ripple and -90.0 deg of phase
Note: Distances are not in the model. For every metre that one branch is closer to you, delay it 2.9 ms more.
```

## CamillaDSP configuration

`--yaml` prints a configuration for left, right and sub. The sub gets left plus right at -6.03 dB each. It passes
the [DSP linter](dsp-linter.md) without violations or warnings, or you get no configuration at all.

```console
$ python3 -m garage_audio.sub_main_crossover_topology_engine --preset asymmetric_bw2_sealed_main_to_lr4 --yaml
# python3 -m garage_audio.sub_main_crossover_topology_engine: 2.1, cut-only. Placeholder device names: replace them.
# Outputs: 0 left, 1 right, 2 sub
# Predicted: 80 Hz, main BW2, sub LR4, sub normal, main +0.02 ms: ripple 0.68 dB, phase +0.1 deg
# Distances are not in the model. For every metre that one branch is closer to you, delay it 2.9 ms more.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 3
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  mains_highpass:
    type: "BiquadCombo"
    parameters:
      type: "ButterworthHighpass"
      freq: 80.0
      order: 2
  sub_lowpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyLowpass"
      freq: 80.0
      order: 4
  main_delay:
    type: "Delay"
    parameters:
      delay: 0.02
      unit: "ms"
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
mixers:
  layout:
    channels:
      in: 2
      out: 3
    labels:
      - "left"
      - "right"
      - "sub"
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
            gain: -6.03
          - channel: 1
            gain: -6.03
pipeline:
  - type: "Mixer"
    name: "layout"
  - type: "Filter"
    channels:
      - 0
    names:
      - "mains_highpass"
      - "main_delay"
      - "output_limiter"
  - type: "Filter"
    channels:
      - 1
    names:
      - "mains_highpass"
      - "main_delay"
      - "output_limiter"
  - type: "Filter"
    channels:
      - 2
    names:
      - "sub_lowpass"
      - "output_limiter"
```

`--eq FREQ:GAIN[:Q]` and `--shelf FREQ:GAIN[:Q]` add cuts. They go on all three outputs, so the alignment stays as it is.
`--json` prints the whole report with the ten best candidates and the configuration.

## Safety bounds

These are fixed. A value outside is refused with exit status 2 and a message, never quietly corrected.

| What | Bound |
| --- | --- |
| subsonic high-pass on a ported sub | at least the higher of 18 Hz and 0.7 times the port tuning; always on |
| alignment delay | 0 to 20 ms |
| EQ and shelf gain | 0 dB or less |
| shelf Q | 0.7071 or less |
| limiter | -12 to -0.1 dBFS, last on every output |

Below its port tuning a ported cone has no air spring to hold it, so the subsonic filter protects the driver:

```console
$ python3 -m garage_audio.sub_main_crossover_topology_engine --preset unsafe_subsonic_below_floor
error: subsonic_hz: 20 Hz is below the floor of 28 Hz for a ported sub tuned to 40 Hz, max(18, 0.7 Fb)
```

A negative delay does not exist. Delay the other branch instead:

```console
$ python3 -m garage_audio.sub_main_crossover_topology_engine --preset unsafe_negative_delay
error: delay_ms: must be a finite number from 0 to 20 ms
```

Exit status 0 means there is a result; 2 means refused or wrong arguments. With `--json`, a refusal is also printed
as JSON with a `code`.

## Limits of the model

* **No distances.** Both branches are taken to arrive together. For every metre that one is closer to you, delay it
  2.9 ms more. If the result is negative, delay the other one.
* **No room.** Room modes are often larger than anything here. Measure at the seat.
* **Ideal boxes.** Real speakers differ from the textbook curves, above all near a port tuning.
* **Equal levels.** Mains and sub are taken to be equally loud. Match them first.
* **Analog filters.** The difference to the digital ones at 48 kHz is negligible at these frequencies.

Start quietly when you load a new configuration.

## Related tools

* [Crossover advisor](crossover-advisor.md): electronic crossovers and distance alignment, without the box roll-off.
* [Multi-sub optimizer](multisub-optimizer-engine.md): several subs in one room.
