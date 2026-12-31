# DAC channel routing guide

A multi-channel USB DAC has a row of equal jacks, and nothing on them says which one feeds a tweeter. One wrong channel
number sends bass into a tweeter or adds left and right to a clipped subwoofer signal. This engine takes a routing plan,
refuses it if it breaks a safety rule, and otherwise writes a CamillaDSP 4.1 configuration and the steps to check every
channel at a low level.

The code is `garage_audio/dac_channel_routing_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens no
audio device and no network connection, plays nothing and changes no setting.

## Quick start

Run these from the top folder of the repository:

```sh
python3 -m garage_audio.dac_channel_routing_engine presets
python3 -m garage_audio.dac_channel_routing_engine analyze --preset garage_2_1_on_8ch_dac
python3 -m garage_audio.dac_channel_routing_engine identify-plan --preset garage_2_1_on_8ch_dac
python3 -m garage_audio.dac_channel_routing_engine dsp-config --preset garage_2_1_on_8ch_dac
python3 -m garage_audio.dac_channel_routing_engine thresholds
```

| Command | Question it answers |
|---|---|
| `analyze`, or `audit` | Is this plan safe, and how much headroom, delay and which polarity has each output? |
| `identify-plan` | How do I check that each channel feeds the right speaker? |
| `dsp-config` | What is the CamillaDSP configuration for it? |
| `presets` | Which examples are there? |
| `thresholds` | Which limits are used? |

The first three take `--preset NAME` or `--plan-file FILE`, where `-` is standard input. `--json` prints JSON, also for a
refusal. The exit status is 0 for a safe plan, and 2 for one that is invalid or unsafe and for wrong arguments.

```console
$ python3 -m garage_audio.dac_channel_routing_engine presets
PASS  stereo_2ch_basic            Two full-range speakers on a 2-channel USB DAC.
PASS  garage_2_1_on_8ch_dac       Two speakers and a ported subwoofer on an 8-channel USB DAC; five outputs are muted.
PASS  dual_sub_2_2_on_8ch_dac     Two speakers and two subwoofers with their own delay on an 8-channel USB DAC.
PASS  active_biamp_4ch_plus_sub   Active two-way speakers and a sealed subwoofer on a 6-channel USB DAC.
PASS  garage_plus_patio_zone_6ch  Garage speakers, a patio pair and a sealed subwoofer on a 6-channel USB DAC.
FAIL  unsafe_channel_collision    The subwoofer on the DAC channel of the right speaker. It is refused.
FAIL  unsafe_unprotected_tweeter  Tweeters without a high-pass. It is refused.
FAIL  unsafe_mono_sum_clipping    Left and right at 0 dB each into one subwoofer, +6 dB. It is refused.
FAIL  unsafe_identify_too_hot     Identify signals at -10 dBFS. It is refused.
```

Exit status: `0`

The last four show what is refused. The values are examples and not measurements: use those of your own drivers.

## Channel maps

CamillaDSP and ALSA count channels from 0, and most interfaces number their jacks from 1. DAC channel 2 is usually jack 3.
Some interfaces put headphones or S/PDIF in between, so check the map with the [identify plan](#identify-every-channel-safely).

| DAC channel | `stereo_2ch_basic` | `garage_2_1_on_8ch_dac` | `dual_sub_2_2_on_8ch_dac` | `active_biamp_4ch_plus_sub` | `garage_plus_patio_zone_6ch` |
|---|---|---|---|---|---|
| 0 | `main_l` | `main_l` | `main_l` | `woofer_l` | `main_l` |
| 1 | `main_r` | `main_r` | `main_r` | `woofer_r` | `main_r` |
| 2 | | `sub_1` | `sub_1` | `tweeter_l` | `zone2_l` |
| 3 | | muted | `sub_2` | `tweeter_r` | `zone2_r` |
| 4 | | muted | muted | `sub_1` | `sub_1` |
| 5 | | muted | muted | muted | muted |
| 6 and 7 | | muted | muted | | |

```console
$ python3 -m garage_audio.dac_channel_routing_engine analyze --preset dual_sub_2_2_on_8ch_dac
DAC routing: PASS (dual_sub_2_2_on_8ch_dac)
  8 DAC outputs, 4 used, 4 muted; 2 capture channels at 48000 Hz
Routing:
  ch  role               sources
  0   main_l             in0 at 0 dB
  1   main_r             in1 at 0 dB
  2   sub_1 (Front sub)  in0 at -6.0206 dB + in1 at -6.0206 dB
  3   sub_2 (Rear sub)   in0 at -6.0206 dB + in1 at -6.0206 dB
  4   unused_muted       muted
  5   unused_muted       muted
  6   unused_muted       muted
  7   unused_muted       muted
Mixer headroom, all inputs at full scale with the worst polarity:
  ch  role               linear sum  worst case  margin   chain peak
  0   main_l             1.0000      0.00 dB     0.00 dB  0.00 dB
  1   main_r             1.0000      0.00 dB     0.00 dB  0.00 dB
  2   sub_1 (Front sub)  1.0000      0.00 dB     0.00 dB  -0.41 dB
  3   sub_2 (Rear sub)   1.0000      0.00 dB     0.00 dB  -1.50 dB
Polarity and delay:
  ch  role               polarity  delay   samples  trim     limiter
  0   main_l             normal    2.5 ms  120      0 dB     -1 dBFS
  1   main_r             normal    2.5 ms  120      0 dB     -1 dBFS
  2   sub_1 (Front sub)  normal    0 ms    0        0 dB     -1 dBFS
  3   sub_2 (Rear sub)   inverted  3.2 ms  154      -1.5 dB  -1 dBFS
DSP linter: 0 violations, 0 warnings
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

* **Worst case** is the level after the mixer if all inputs are at full scale and add up. **Margin** is the distance to 0 dB.
* **Chain peak** is the highest gain at any frequency with the filters and the trim, from the
  [DSP linter](dsp-linter.md).
* A high-pass or low-pass turns the phase too. Measure before you invert a subwoofer.

## Why 0 dB + 0 dB clips

A mono subwoofer needs the sum of left and right. Bass is mostly the same in both, so the two signals add up as numbers and
not as power: two samples at full scale make 2.0, which is +6.02 dB. The DAC cannot output more than 1.0. Without a limiter
it clips, and with one the limiter works all the time.

The rule for N inputs is that the sum of the linear gains, `10^(gain_db / 20)`, is at most 1.0:

| Inputs | Sum | Worst case | |
|---|---|---|---|
| 0 dB + 0 dB | 2.000 | +6.02 dB | refused |
| -3 dB + -3 dB | 1.416 | +3.02 dB | refused |
| -6 dB + -6 dB | 1.002 | +0.02 dB | refused |
| -6.0206 dB + -6.0206 dB | 1.000 | 0.00 dB | accepted |

`{"mono_sum": [0, 1]}` as `sources` gives both inputs -6.0206 dB. The usual rounded value of -6.02 dB is accepted too: it is
0.0006 dB above the limit, and the allowance for this is 0.001 dB. Nothing else is rounded in your favor.

Inverting one input is no way around it. It cancels bass that is the same in both channels, but a signal that has the
opposite sign in left and right then adds up. The engine therefore counts every gain as positive. A `trim_db` after the
mixer does not count either.

```console
$ python3 -m garage_audio.dac_channel_routing_engine analyze --preset unsafe_mono_sum_clipping
error: refused, 1 violated rule
  [mono_sum] outputs[2].sources: the linear gains add up to 2, +6.02 dB in the worst case, and at most 1.0 is allowed; use -6.0206 dB for each of 2 inputs
```

Exit status: `2`

## Why unused channels are muted

An output without a route is silent only as long as nobody changes the mixer. Spare jacks are often wired to a spare
amplifier, and a wrong number in the next edit sends full-range music there. So the mixer has a row for every DAC channel,
and that of an unused one is `mute: true` with no sources. This is so for channels that the plan does not name, and for
those with the role `unused_muted`, which gives a spare channel a label.

This mutes the digital signal. It does not remove hum or DC that comes from the analog side of the DAC: switch spare
amplifiers off.

## Protection of tweeters and ported subwoofers

* **Tweeter:** a high-pass at 800 Hz or above is mandatory, and exactly one source. The filters come after the mixer, so
  nothing reaches the tweeter past them. 800 Hz is the floor and not a recommendation: use the crossover that the maker of
  the driver gives, which is often 2000 Hz or more.
* **Ported subwoofer:** a high-pass at the higher of 18 Hz and 0.7 times the tuning is mandatory. Below its tuning, the box
  no longer holds the cone. `ported` must be stated for every subwoofer, and `sub_fb_hz` for a ported one. The
  [excursion guide](subwoofer-excursion-protection-engine.md) shows whether your corner is enough.

```console
$ python3 -m garage_audio.dac_channel_routing_engine analyze --preset unsafe_unprotected_tweeter
error: refused, 2 violated rules
  [tweeter_highpass] outputs[2]: tweeter_l has no high-pass, and at least 800 Hz is mandatory
  [tweeter_highpass] outputs[3]: tweeter_r has no high-pass, and at least 800 Hz is mandatory
```

Exit status: `2`

## Identify every channel safely

The routing in software says nothing about the cables. `identify-plan` lists one step for each DAC channel: first the ones
that must stay silent, then the woofers, main speakers and subwoofers, and the tweeters last. By then every channel that
carries bass has been found.

The default level is a peak of -24 dBFS, and above -20 dBFS a plan is refused. The noise is limited to a band that suits the
driver, because a signal that is sent directly to a DAC channel bypasses the filters of CamillaDSP. The engine only writes
the plan. You play the signals with a tool of your choice.

```console
$ python3 -m garage_audio.dac_channel_routing_engine identify-plan --preset active_biamp_4ch_plus_sub
DAC routing: PASS (active_biamp_4ch_plus_sub)
Channel identify plan at -24 dBFS peak (never above -20 dBFS)
Before:
  - Switch all amplifiers off, and turn their level controls down.
  - Disconnect every tweeter that is on an amplifier channel of its own.
  - Set the volume of the system to its lowest value, and raise it slowly in each step.
  - Prepare the signals as files with a peak of -24 dBFS, never above -20 dBFS, and filter them to the band of the step.
In every step:
  - Send the signal to one DAC channel only, with digital silence on all others.
  - Switch on only the amplifier of that channel, and off again after the step.
  - Connect a tweeter only after all channels before it were right.
  - If a step is wrong, switch the amplifier off, correct the wiring or the plan, and start again at step 1.
Steps:
  1. DAC channel 5 (jack 6), unused_muted
     Send:   nothing
     Expect: Silence. The mixer mutes this channel, and nothing is sent to it.
     Stop:   Anything is heard or a meter moves.
  2. DAC channel 0 (jack 1), woofer_l
     Send:   pink noise, high-pass 150 Hz, low-pass 1000 Hz, -24 dBFS peak, 5 s
     Expect: Only the left woofer plays, from 150 to 1000 Hz.
     Stop:   Any other speaker plays, or the sound is harsh or louder than speech.
  3. DAC channel 1 (jack 2), woofer_r
     Send:   pink noise, high-pass 150 Hz, low-pass 1000 Hz, -24 dBFS peak, 5 s
     Expect: Only the right woofer plays, from 150 to 1000 Hz.
     Stop:   Any other speaker plays, or the sound is harsh or louder than speech.
  4. DAC channel 4 (jack 5), sub_1
     Send:   pink noise, high-pass 30 Hz, low-pass 80 Hz, -24 dBFS peak, 5 s
     Expect: Only the first subwoofer plays, from 30 to 80 Hz.
     Stop:   Any other speaker plays, or the sound is harsh or louder than speech.
  5. DAC channel 2 (jack 3), tweeter_l
     Send:   pink noise, high-pass 2000 Hz, low-pass 10000 Hz, -24 dBFS peak, 5 s
     Expect: Only the left tweeter plays, from 2000 to 10000 Hz.
     Stop:   Any other speaker plays, or the sound is harsh or louder than speech.
  6. DAC channel 3 (jack 4), tweeter_r
     Send:   pink noise, high-pass 2000 Hz, low-pass 10000 Hz, -24 dBFS peak, 5 s
     Expect: Only the right tweeter plays, from 2000 to 10000 Hz.
     Stop:   Any other speaker plays, or the sound is harsh or louder than speech.
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

```console
$ python3 -m garage_audio.dac_channel_routing_engine identify-plan --preset unsafe_identify_too_hot
error: refused, 1 violated rule
  [identify_level] identify_level_dbfs: must be a finite number from -60 to -20 dBFS, not -10
```

Exit status: `2`

## Emit the configuration

```console
$ python3 -m garage_audio.dac_channel_routing_engine dsp-config --preset garage_2_1_on_8ch_dac
# DAC routing: PASS (garage_2_1_on_8ch_dac)
#   8 DAC outputs, 3 used, 5 muted; 2 capture channels at 48000 Hz
# Routing:
#   ch  role          sources
#   0   main_l        in0 at 0 dB
#   1   main_r        in1 at 0 dB
#   2   sub_1         in0 at -6.0206 dB + in1 at -6.0206 dB
#   3   unused_muted  muted
#   4   unused_muted  muted
#   5   unused_muted  muted
#   6   unused_muted  muted
#   7   unused_muted  muted
# The DSP linter passes this configuration without violations and warnings.
# Set the device names and check with camilladsp --check before use.
# Verify every channel with the identify plan before a tweeter is connected.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:Loopback,1"
    format: S32_LE
  playback:
    type: Alsa
    channels: 8
    device: "hw:AudioInterface,0"
    format: S32_LE
filters:
  out0_f1_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 80.0
      order: 4
  out0_delay:
    type: Delay
    parameters:
      delay: 2.5
      unit: ms
  out0_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
  out1_f1_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 80.0
      order: 4
  out1_delay:
    type: Delay
    parameters:
      delay: 2.5
      unit: ms
  out1_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
  out2_f1_highpass:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 25.0
      order: 4
  out2_f2_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 80.0
      order: 4
  out2_limiter:
    type: Limiter
    parameters:
      clip_limit: -2.0
      soft_clip: false
mixers:
  dac_routing:
    channels:
      in: 2
      out: 8
    mapping:
      - dest: 0
        mute: false
        sources:
          - channel: 0
            gain: 0.0
            inverted: false
      - dest: 1
        mute: false
        sources:
          - channel: 1
            gain: 0.0
            inverted: false
      - dest: 2
        mute: false
        sources:
          - channel: 0
            gain: -6.0206
            inverted: false
          - channel: 1
            gain: -6.0206
            inverted: false
      - dest: 3
        mute: true
        sources: []
      - dest: 4
        mute: true
        sources: []
      - dest: 5
        mute: true
        sources: []
      - dest: 6
        mute: true
        sources: []
      - dest: 7
        mute: true
        sources: []
pipeline:
  - type: Mixer
    name: dac_routing
  - type: Filter
    channels: [0]
    names: [out0_f1_highpass, out0_delay, out0_limiter]
  - type: Filter
    channels: [1]
    names: [out1_f1_highpass, out1_delay, out1_limiter]
  - type: Filter
    channels: [2]
    names: [out2_f1_highpass, out2_f2_lowpass, out2_limiter]
```

Exit status: `0`

```sh
python3 -m garage_audio.dac_channel_routing_engine dsp-config --preset garage_2_1_on_8ch_dac > routing.yml
camilladsp --check routing.yml
```

Set the device names, the sample format and the sample rate to those of your devices first. The text is read back and
checked again before it is printed, and the DSP linter must find no violation and no warning. A plan that is refused gives no
configuration. Start at a low volume.

## Your own plan

```json
{
  "total_outputs": 8,
  "capture_channels": 2,
  "limiter_dbfs": -1.0,
  "identify_level_dbfs": -24.0,
  "label": "Workshop",
  "outputs": [
    {"dac_channel": 0, "role": "main_l", "sources": [{"capture": 0, "gain_db": 0.0}],
     "filters": [{"type": "highpass", "freq_hz": 80}], "delay_ms": 1.5},
    {"dac_channel": 1, "role": "main_r", "sources": [{"capture": 1, "gain_db": 0.0}],
     "filters": [{"type": "highpass", "freq_hz": 80}], "delay_ms": 1.5},
    {"dac_channel": 2, "role": "sub_1", "label": "Bench sub", "sources": {"mono_sum": [0, 1]},
     "ported": true, "sub_fb_hz": 30, "limiter_dbfs": -2.0,
     "filters": [{"type": "highpass", "freq_hz": 25, "family": "butterworth"},
                 {"type": "lowpass", "freq_hz": 80},
                 {"type": "peaking", "freq_hz": 45, "gain_db": -4, "q": 3}]},
    {"dac_channel": 3, "role": "unused_muted", "label": "Spare amp"}
  ]
}
```

Then run `analyze --plan-file my-routing.json`. The key `plan` in the `--json` output of a preset is a complete plan to
start from.

* **Roles:** `main_l`, `main_r`, `sub_1`, `sub_2`, `tweeter_l`, `tweeter_r`, `woofer_l`, `woofer_r`, `zone2_l`, `zone2_r` and
  `unused_muted`. Only the last one can be there more than once.
* **Filters:** `highpass` and `lowpass` have `freq_hz`, `order` (2, 4, 6 or 8, default 4) and `family` (`linkwitz_riley`,
  the default, or `butterworth`). `peaking`, `lowshelf` and `highshelf` have `freq_hz`, `gain_db` and `q`. An output can have
  10 filters.
* **Polarity:** `invert` on an output turns the whole output, and `invert` on a source only that input.
* **Unknown keys** are refused, as a mistyped one could switch a check off.
* A subwoofer without a low-pass, or a woofer without one next to a tweeter, is accepted with a warning.

## Safety bounds

These are refused with exit status 2. Every violated rule is listed, and the engine never moves a value to a safe one.

| Rule | What | Allowed |
|---|---|---|
| `channel_range` | `dac_channel` | A whole number from 0 to `total_outputs` - 1 |
| `channel_collision` | Outputs on one DAC channel | One, also counting `unused_muted` |
| `duplicate_role` | Outputs with one role | One, except `unused_muted` |
| `capture_range` | `capture` | A whole number from 0 to `capture_channels` - 1 |
| `tweeter_highpass` | High-pass of a tweeter | Mandatory, at least 800 Hz |
| `tweeter_sum` | Sources of a tweeter | One |
| `subsonic_highpass` | High-pass of a ported subwoofer | Mandatory, at least the higher of 18 Hz and 0.7 Fb |
| `mono_sum` | Sum of the linear gains of an output | At most 1.0 (0 dB) |
| `unused_muted` | Signal on an unused output | None, always muted |
| `cut_only` | `gain_db`, `trim_db` | -60 to 0 dB |
| `shelf_q` | `q` of a shelf | 0.1 to 0.7071, so that it does not overshoot |
| `delay_range` | `delay_ms` | 0 to 20 ms |
| `limiter_range` | `limiter_dbfs` | -12 to -0.1 dBFS, mandatory, and the last filter |
| `identify_level` | `identify_level_dbfs` | -60 to -20 dBFS |
| `dsp_linter` | The finished configuration | No violation and no warning |

`unknown_key`, `missing_key` and `invalid_value` are for a plan that cannot be used, such as one with NaN, or `true` for a
number.

## What it does not know

* Whether the cables match the plan. Only the identify plan finds that out.
* Whether a crossover suits your drivers, and how much power they take.
* Whether the peaks of one output add up with those of another in the air.
* What a source does that is connected past CamillaDSP. It has no filter, no limiter and no mute.

See also the [DAC routing verifier](../examples/dac-routing/verify_dac_routing.py), which checks a plan with other roles and
a play cap, and [`dsp_linter.py`](../garage_audio/dsp_linter.py).

## Test

```sh
python3 scripts/run-synthetic-tests dac_channel_routing_engine.py
```
