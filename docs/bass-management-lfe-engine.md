# Bass management and LFE engine

Add a subwoofer to a garage system and two questions come up at once: will the summed bass clip, and will the sub and the speakers add up or
cancel where they cross over? This engine answers both for a 2.1, 2.2 or 5.1 layout, and prints a CamillaDSP 4.1 configuration for a design
that does not fail. The code is in `garage_audio/bass_management_lfe_engine.py` (standard library only).

It is read-only: it plays nothing, writes no file and applies no setting. `--input` reads one JSON file.

**It is a model of the electrical signal, not a measurement.** It does not know your room, your speakers or where you sit, and nothing on this
page was measured on hardware. A `PASS` means that the numbers you gave are consistent and inside the safety bounds.

**Protect your speakers and ears.** Before you load any new configuration, turn the amplifiers down, check which DAC output feeds which speaker,
and bring the level up slowly. A wrong channel order can send full-range bass into a tweeter.

## Quickstart

Run every command from the root of the checkout.

```sh
python3 -m garage_audio.bass_management_lfe_engine presets
```

```text
Presets:
  garage-21-lr4-80       2.1 garage: sealed sub, LR4 at 80 Hz, solved trim
  unattenuated-lr-sum    2.1 with L+R summed at 0 dB: clips
  garage-22-stereo       2.2 garage: one sub per side, no L+R sum
  garage-22-dual-mono    2.2 garage: two subs, both fed L+R
  cinema-51-lfe          5.1: five mains redirected plus LFE at +10 dB
  inverted-polarity      LR4 with the sub inverted: cancels at the crossover
  ported-subsonic        Ported sub tuned to 32 Hz with a 23 Hz subsonic high-pass
  high-crossover         Small satellites crossed at 150 Hz: the sub can be located
  unsafe-delay           25 ms of sub delay: outside the 20 ms bound
  biamp-21               2.1 with bi-amped mains, tweeters from 2000 Hz
```

The commands are `analyze`, `compare`, `dsp-config`, `presets` and `thresholds`. All take `--json`. The first three take `--preset NAME` and
`--input FILE`; `analyze` and `compare` also take `--all`. The exit status is `0` for pass or warn, `1` for fail, and `2` for invalid values or
wrong arguments. It stays the same when the output goes into a pipe that closes early, such as `head`.

## Walkthrough: 2.1 in a garage

Two speakers on the workbench wall and one sealed sub. The sub gets left and right added together, so two full-scale inputs that are in phase
reach twice full scale.

This is what happens when both are mixed into the sub at 0 dB:

```sh
python3 -m garage_audio.bass_management_lfe_engine analyze --preset unattenuated-lr-sum
```

```text
Bass management: unattenuated-lr-sum: FAIL
  Layout             2.1, LR4 at 80 Hz, sub normal, delay 0 ms
  Full-scale sum     +6.02 dB correlated (peak), +3.01 dB uncorrelated (power)
  Sub bus gain       mains 0.0000 dB, peak +6.0206 dBFS
  Crossover blend    ripple 0.00 dB from 40 to 160 Hz, summation loss 0.00 dB, +0.00 dB at the crossover
  [fail] DIGITAL_SUM_CLIPPING_FAIL: Correlated full-scale inputs reach +6.0206 dBFS at the sub output. Cut the mains inputs to -6.0206 dB or lower.
Read-only: nothing was applied and no sound was played.
```

The engine refuses to write a configuration for it:

```sh
python3 -m garage_audio.bass_management_lfe_engine dsp-config --preset unattenuated-lr-sum
```

```text
refused: DIGITAL_SUM_CLIPPING_FAIL: Correlated full-scale inputs reach +6.0206 dBFS at the sub output. Cut the mains inputs to -6.0206 dB or lower.
```

Leave the trim to the engine and each input of the sub is cut by 6.0206 dB:

```sh
python3 -m garage_audio.bass_management_lfe_engine analyze --preset garage-21-lr4-80
```

```text
Bass management: garage-21-lr4-80: PASS
  Layout             2.1, LR4 at 80 Hz, sub normal, delay 0 ms
  Full-scale sum     +6.02 dB correlated (peak), +3.01 dB uncorrelated (power)
  Sub bus gain       mains -6.0206 dB, peak +0.0000 dBFS
  Crossover blend    ripple 0.60 dB from 40 to 160 Hz, summation loss 0.63 dB, -0.48 dB at the crossover
Read-only: nothing was applied and no sound was played.
```

The ripple comes from the 20 Hz subsonic high-pass of this preset, whose phase shift reaches into the crossover band. Then print the
configuration:

```sh
python3 -m garage_audio.bass_management_lfe_engine dsp-config --preset garage-21-lr4-80
```

```yaml
# Bass management: 2.1, LR4 at 80 Hz, verdict pass
# Outputs: 0 left, 1 right, 2 sub
# Sub inputs are cut to -6.0206 dB. Cut-only: keep every gain at 0 dB or less.
# Replace both device names, check the channel order, and start with the amplifiers turned down.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    format: "S32_LE"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
  playback:
    type: "Alsa"
    format: "S32_LE"
    channels: 3
    device: "hw:PLAYBACK_PLACEHOLDER"
filters:
  main_highpass:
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
  sub_subsonic:
    type: "BiquadCombo"
    parameters:
      type: "ButterworthHighpass"
      freq: 20.0
      order: 4
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -3.0
      soft_clip: false
mixers:
  bass_management:
    channels:
      in: 2
      out: 3
    labels: ["left", "right", "sub"]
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
      - dest: 2
        sources:
          - channel: 0
            gain: -6.0206
            inverted: false
          - channel: 1
            gain: -6.0206
            inverted: false
pipeline:
  - type: "Mixer"
    name: "bass_management"
  - type: "Filter"
    channels: [0, 1]
    names: ["main_highpass", "output_limiter"]
  - type: "Filter"
    channels: [2]
    names: ["sub_subsonic", "sub_lowpass", "output_limiter"]
```

Before you use it:

1. Replace both `_PLACEHOLDER` device names, and check the sample format and channel order against your hardware.
2. Make up the 6 dB at the sub amplifier, with its own level control, starting low. Never add digital gain to get it back.
3. Check the file with CamillaDSP, then read the [CamillaDSP safety linting guide](guides/camilladsp-safety-linting-guide.md):

```bash
camilladsp --check bass.yml
```

For a ported sub, give its tuning frequency and a subsonic high-pass. Below the tuning frequency the cone is hardly loaded and can travel too far.
The high-pass must be at `max(18, 0.7*Fb)` Hz or higher.

**The engine cannot tell that a sub is ported.** A sub given without `ported_fb_hz` is treated as sealed: no subsonic high-pass is required, so a
ported sub described that way can pass without protection.

A ported example:

```sh
python3 -m garage_audio.bass_management_lfe_engine analyze --preset ported-subsonic
```

```text
Bass management: ported-subsonic: PASS
  Layout             2.1, LR4 at 80 Hz, sub normal, delay 0 ms
  Full-scale sum     +6.02 dB correlated (peak), +3.01 dB uncorrelated (power)
  Sub bus gain       mains -6.0206 dB, peak +0.0000 dBFS
  Crossover blend    ripple 0.81 dB from 40 to 160 Hz, summation loss 0.84 dB, -0.64 dB at the crossover
Read-only: nothing was applied and no sound was played.
```

## Walkthrough: 2.2 in a garage

Two subs can be wired in two ways, and they need different gains.

- `2.2-stereo`: one sub per side. The left sub gets only left and the right sub only right. There is no L+R sum, so nothing has to be cut.
- `2.2-dual-mono`: both subs get L+R. Each sub bus sums two channels, so each needs the same -6.0206 dB as in 2.1. A second sub does not change
  the digital headroom.

```sh
python3 -m garage_audio.bass_management_lfe_engine analyze --preset garage-22-stereo
```

```text
Bass management: garage-22-stereo: PASS
  Layout             2.2-stereo, LR4 at 80 Hz, sub normal, delay 0 ms
  Full-scale sum     +0.00 dB correlated (peak), +0.00 dB uncorrelated (power)
  Sub bus gain       mains 0.0000 dB, peak +0.0000 dBFS
  Crossover blend    ripple 0.00 dB from 40 to 160 Hz, summation loss 0.00 dB, +0.00 dB at the crossover
Read-only: nothing was applied and no sound was played.
```

```sh
python3 -m garage_audio.bass_management_lfe_engine analyze --preset garage-22-dual-mono
```

```text
Bass management: garage-22-dual-mono: PASS
  Layout             2.2-dual-mono, LR4 at 80 Hz, sub normal, delay 0 ms
  Full-scale sum     +6.02 dB correlated (peak), +3.01 dB uncorrelated (power)
  Sub bus gain       mains -6.0206 dB, peak +0.0000 dBFS
  Crossover blend    ripple 0.00 dB from 40 to 160 Hz, summation loss 0.00 dB, +0.00 dB at the crossover
Read-only: nothing was applied and no sound was played.
```

These two presets have no subsonic high-pass, which suits a sealed sub only. The model treats both subs alike and uses one delay; it does not
model two subs at different places in the room.

## Mono summing headroom

The **peak** is the case in which every input is at 0 dBFS and in phase. It decides about clipping. The **power sum** is the level of
uncorrelated inputs. It is printed for information and is never used to relax a trim, because music often has the same bass in all channels.

"LFE" means that an LFE channel at +10 dB is mixed into the same sub. The trim is the gain of every main input; the LFE input gets the trim plus
10 dB.

| Layout | LFE | Peak (dB) | Power sum (dB) | Trim (dB) |
|---|---|---|---|---|
| 2.1 | no | +6.02 | +3.01 | -6.0206 |
| 2.1 | yes | +14.26 | +10.79 | -14.2569 |
| 2.2-dual-mono | no | +6.02 | +3.01 | -6.0206 |
| 2.2-dual-mono | yes | +14.26 | +10.79 | -14.2569 |
| 2.2-stereo | no | +0.00 | +0.00 | 0.0000 |
| 2.2-stereo | yes | +12.39 | +10.41 | -12.3867 |
| 5.1 | yes | +18.24 | +11.76 | -18.2363 |

Trims are rounded to four decimals **toward more cut**. 20·log10(2) is 6.0206 dB, so a trim of exactly -6.02 dB would still leave the sum a
little above full scale.

In 5.1 the sum is not six times one channel. Five redirected mains count 1 each and the LFE counts 10^(10/20), about 3.16, so the worst case is
8.16 times full scale:

```sh
python3 -m garage_audio.bass_management_lfe_engine analyze --preset cinema-51-lfe
```

```text
Bass management: cinema-51-lfe: PASS
  Layout             5.1, LFE +10 dB, LR4 at 80 Hz, sub normal, delay 0 ms
  Full-scale sum     +18.24 dB correlated (peak), +11.76 dB uncorrelated (power)
  Sub bus gain       mains -18.2363 dB, LFE -8.2363 dB, peak -0.0001 dBFS
  Crossover blend    ripple 0.00 dB from 40 to 160 Hz, summation loss 0.00 dB, +0.00 dB at the crossover
Read-only: nothing was applied and no sound was played.
```

The capture channels of 5.1 are front left 0, front right 1, center 2, LFE 3, surround left 4 and surround right 5. In the 2.x layouts an LFE
input, set with `"lfe": true`, is capture channel 2.

**LFE above the crossover is attenuated.** The LFE signal goes through the sub low-pass too, and it is not sent to the main speakers. With the
default crossover, LFE content above 80 Hz therefore comes out quieter, more so the higher it is.

### Where the clipping happens

CamillaDSP processes in floating point, so a sum above 0 dBFS does not clip inside the pipeline. The overload happens when the signal is
converted to the integer format of the DAC. The trim keeps the mixer sum at or below full scale before any later filter.

The trim is computed for the mixer sum only. A high-pass or low-pass filter shifts phase and can raise the peaks of some material above its
input peaks. The limiter at the end of every output is the backstop for that.

**A design that passes can still clip.** The emitted limiter is CamillaDSP's `Limiter` with `soft_clip: false`, a memoryless clamp: it bounds
the output level and distorts on overs; it is not a look-ahead limiter. A `PASS` allows a sum up to full scale, so with the default of
-3 dBFS the limiter can hard-clip it by up to 3 dB at full scale, and by more with a lower limit.

## Crossover blending and polarity

The engine adds mains and sub as complex numbers from 20 to 300 Hz, with the filter slopes, the polarity, the sub delay, the subsonic high-pass
and any sub EQ. Whether "inverted" is right depends on the slope. This table shows the level of the sum at the crossover, for an 80 Hz crossover
with level-matched arms, no delay and no subsonic high-pass. `null` means that the two cancel.

| Slope | Sub polarity | Sum at the crossover (dB) | Verdict |
|---|---|---|---|
| LR2 | normal | null | fail |
| LR2 | inverted | 0.00 | pass |
| LR4 | normal | 0.00 | pass |
| LR4 | inverted | null | fail |
| BW2 | normal | null | fail |
| BW2 | inverted | +3.01 | pass |
| BW4 | normal | +3.01 | pass |
| BW4 | inverted | null | fail |

So LR2 and BW2 need the sub inverted, and LR4 and BW4 need it normal. LR pairs add up flat; the Butterworth pairs have a bump of about 3 dB at
the crossover.

Two numbers describe the blend:

- **Summation loss** is the largest amount by which the sum stays below the two arms added in phase. A roll-off that you asked for does not
  count. Above 1.5 dB it is `POLARITY_CANCELLATION_WARN`, above 6 dB `POLARITY_CANCELLATION_FAIL`.
- **Ripple** is the spread of the summed level from half to twice the crossover. In a full null, levels are limited to -120 dB, so the loss and
  ripple figures there only mean "cancelled".

A delay that is wrong can cancel as much as a wrong polarity. `sub_delay_ms` is the delay added to the sub. If you know that the sub's sound
arrives earlier than that of the mains, give that time as `sub_arrival_lead_ms`; the model then sees the difference of the two. It does not
measure either of them.

```sh
python3 -m garage_audio.bass_management_lfe_engine compare --preset garage-21-lr4-80 --preset unattenuated-lr-sum --preset inverted-polarity
```

```text
design                 verdict  sub trim peak dBFS ripple   loss
garage-21-lr4-80       pass      -6.0206     +0.00   0.60   0.63
unattenuated-lr-sum    fail       0.0000     +6.02   0.00   0.00
inverted-polarity      fail      -6.0206     +0.00 118.91 120.00
```

A crossover above 100 Hz gives a `HIGH_CROSSOVER_LOCALIZATION_WARN`, because a single sub can then often be located by ear.

## Your own design

Put only the fields that differ from the defaults into a JSON file:

```json
{"slope": "LR2", "sub_polarity": "inverted", "crossover_hz": 90, "ported_fb_hz": 30, "subsonic_hz": 22}
```

```bash
python3 -m garage_audio.bass_management_lfe_engine analyze --input design.json
```

With `--preset`, the fields of the file go over those of the preset.

| Field | Default | Meaning |
|---|---|---|
| `topology` | `2.1` | `2.1`, `2.2-dual-mono`, `2.2-stereo` or `5.1` |
| `crossover_hz` | 80 | 40 to 200 |
| `slope` | `LR4` | `LR2`, `LR4`, `BW2` or `BW4` |
| `sub_polarity` | `normal` | `normal` or `inverted` |
| `sub_delay_ms` | 0 | Delay of the sub; safe from 0 to 20 ms |
| `sub_arrival_lead_ms` | 0 | 0 to 20; used by the model only |
| `sum_trim_db` | solved | Your own gain for the main inputs of the sub |
| `lfe` | only 5.1 | Whether an LFE channel is mixed in |
| `lfe_offset_db` | 10 | 0 to 10 |
| `ported_fb_hz` | none | Port tuning of a ported sub; leave out for a sealed one |
| `subsonic_hz` | none | Corner of a fourth-order Butterworth high-pass on the sub |
| `biamp`, `tweeter_hpf_hz` | off | Bi-amped 2.x mains, split with LR4 at this frequency |
| `sub_eq` | empty | Up to 8 of `{"type", "freq_hz", "q", "gain_db"}`; `type` is `Peaking`, `Lowshelf` or `Highshelf` |
| `limiter_dbfs` | -3 | Hard limiter of every output; at -3 it can clip a passing design by up to 3 dB at full scale |
| `sweep_ceiling_dbfs` | -12 | Highest level of a measurement sweep |
| `identify_ceiling_dbfs` | -20 | Highest level of a direct channel identify signal |
| `play_cap_min` | 60 | Longest playing time, in minutes |

The last three are checked but do not go into the configuration. A file may be at most 64 KiB and 8 levels deep. Unknown fields, a key given
twice, `NaN`, `Infinity` and `true` or `false` where a number belongs are refused with exit status 2.

## Safety bounds

A value outside a bound fails the design. Nothing is moved back inside silently, and `dsp-config` writes nothing for a failing design. The
emitted configuration is checked again, also by the [DSP linter](../garage_audio/dsp_linter.py).

| Bound | Limit |
|---|---|
| EQ gains and mixer trims | 0 dB or less |
| Shelf Q | 0.7071 or less |
| Limiter | from -12.0 to -0.1 dBFS |
| Measurement sweep ceiling | -12.0 dBFS or less |
| Direct identify ceiling | -20.0 dBFS or less |
| Bi-amped tweeter high-pass | required, 800 Hz or higher |
| Subsonic high-pass of a ported sub | required, `max(18, 0.7*Fb)` Hz or higher, and below the crossover |
| Sub delay | from 0 to 20 ms |
| Play cap | 240 minutes or less |

```sh
python3 -m garage_audio.bass_management_lfe_engine thresholds
```

```text
Thresholds:
  max_gain_db                 0.0
  max_shelf_q                 0.7071
  limiter_dbfs                [-12.0, -0.1]
  max_sweep_dbfs              -12.0
  max_identify_dbfs           -20.0
  min_tweeter_hpf_hz          800.0
  min_subsonic_hz             18.0
  subsonic_share_of_fb        0.7
  sub_delay_ms                [0.0, 20.0]
  max_play_min                240.0
  summation_loss_warn_db      1.5
  summation_loss_fail_db      6.0
  localization_warn_above_hz  100.0
```

## Help make it better

- Does a number not match what you measure, or is your layout missing? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with
  the JSON design and the report. Leave out device names and anything else that identifies your machine.
- Fixes and new presets are welcome as [pull requests](https://github.com/blankenshipz/garage-audio/pulls). Read
  [CONTRIBUTING.md](../CONTRIBUTING.md) first.
