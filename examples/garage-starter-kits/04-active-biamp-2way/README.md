# Active 2-way bi-amp

Two 2-way speakers without passive crossovers. CamillaDSP splits the signal at 2200 Hz, and every tweeter and woofer has its own
amplifier channel.

**Use case:** DIY or converted speakers for the garage: the passive crossover is broken or removed, and a 4-channel amplifier is
at hand.

> This is a starting point, not a tuned system. The kit passes the linter and CamillaDSP's own check, but it has not been measured
> or heard in your room, and a pass is not permission to play loud.

## Output map

Stereo in (2 channels), 4 outputs. Outputs count from 0; many interfaces print numbers from 1 on the case.

| Output | Label | Speaker | Filters, in order |
|---|---|---|---|
| 0 | `tweeter_left` | Left tweeter | 2200 Hz high-pass, -3 dB pad, 0 ms delay, limiter |
| 1 | `tweeter_right` | Right tweeter | 2200 Hz high-pass, -3 dB pad, 0 ms delay, limiter |
| 2 | `woofer_left` | Left woofer | 2200 Hz low-pass, PEQ cut, limiter |
| 3 | `woofer_right` | Right woofer | 2200 Hz low-pass, PEQ cut, limiter |

- **Crossover:** Linkwitz-Riley, fourth order (24 dB per octave), 2200 Hz on both sides. Connect both drivers with the same
  polarity.
- **Tweeter protection: mandatory.** The high-pass must never be below 800 Hz, and never below what the tweeter's data sheet
  allows.
- **Not protected here:** the woofers have no high-pass and get all the bass. For small or ported woofers, add a subsonic
  high-pass that fits the box.
- **Limiter:** -1.0 dBFS, last on every output. It catches peaks; it does **not** protect a driver from too much sustained power.
- **Cut-only:** no filter or mixer gain is above 0 dB.

## What you need

- **An audio interface with at least 4 playback channels.** Four-output interfaces are common.
- **An amplifier channel for each output:** four, one for each driver. The passive crossovers must be out of the signal path.
- **A stereo source** that reaches CamillaDSP as a 2-channel ALSA capture device.
- CamillaDSP 4.1 on Linux, and Python 3.13 or newer with a checkout of this repository for the linter.

## Copy and adapt

Run everything from the root of the checkout. Edit a copy **outside** the repository, so your device names are never committed:

```sh
mkdir -p ../my-garage-audio
cp examples/garage-starter-kits/04-active-biamp-2way/camilladsp.yml ../my-garage-audio/
aplay -l      # playback devices
arecord -l    # capture devices
```

In your copy:

1. **Device names:** replace `hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER`. Prefer `hw:CARD=<NAME>` with the card name
   from the lists above: a card number can change after a restart.
2. **Format and rate:** set `format` and `samplerate` to what your interface supports.
3. **Channel count:** many multichannel USB interfaces only open with all their channels. If yours needs 8, set `playback:
   channels` **and** the mixer's `out` to 8 together, and add a label for each new output (`unused_4`, ...). Outputs without a
   mapping stay silent.
4. **Channel indices:** if a speaker is on another output, change its `dest` in the mixer, its `channels: [...]` in the pipeline
   and the position of its label together.
5. **Clocks:** if capture and playback are different devices, their clocks drift apart. See `enable_rate_adjust` and resampling in
   the CamillaDSP documentation; this kit uses neither.

## Verify

These commands only read the file; nothing is played. Point them at your copy after every edit.

```sh
python3 examples/dsp-linter/lint_dsp_config.py \
  --config examples/garage-starter-kits/04-active-biamp-2way/camilladsp.yml \
  --speaker-mode biamp \
  --tweeter-channel tweeter_left --tweeter-channel tweeter_right
```

Expected: `Verdict: PASS`, and no line that starts with `Warning:`. `tweeter_highpass` must say `pass`, not `skipped`. The linter
cannot see your wiring: a pass does not prove that output 0 reaches a tweeter.

```sh
camilladsp --check examples/garage-starter-kits/04-active-biamp-2way/camilladsp.yml
```

Expected: `Config is valid`. This checks the file, not whether your interface accepts the format and channel count. If CamillaDSP
is not installed, extract the vendored x86-64 Linux binary:

```sh
dsp_dir=$(mktemp -d)
tar -xzf vendor/dsp/camilladsp-linux-amd64-v4.1.3.tar.gz -C "$dsp_dir"
"$dsp_dir/camilladsp" --check examples/garage-starter-kits/04-active-biamp-2way/camilladsp.yml
```

## Customize after measuring

- **Crossover frequency:** 2200 Hz is a placeholder. A common rule is at least twice the resonance frequency (Fs) of the tweeter.
  Change `tweeter_highpass` and `woofer_lowpass` together.
- **`tweeter_pad`:** measure each driver, then set the pad so both are equally loud at the crossover. It stays at 0 dB or below.
  If the *woofer* is louder, give the woofer a negative `Gain` instead.
- **`tweeter_delay`:** 0 ms is a placeholder. A tweeter is often closer to the listener than the woofer's voice coil and needs a
  small delay, typically well below 1 ms.
- **`woofer_peq_1`:** 125 Hz is an example of a room mode, not yours. Replace or remove it.
- **Never boost.** Cut clear peaks only. A dip is a cancellation: move the speaker, sub or seat instead of filling it.
- **Delays are never negative**, and stay within 0 to 20 ms here. If an output arrives too late, delay the *other* outputs
  instead.
- New filters go **before** `output_limiter`, never after it.

## Safety

> **A swapped cable or wrong channel order can destroy a tweeter at once.** Neither the high-pass nor the limiter helps if the
> tweeter is connected to a woofer output.

Before you connect any tweeter:

1. Leave both tweeters disconnected. Connect a cheap, robust full-range test speaker to one amplifier channel at a time.
2. Play quietly. Outputs 0 and 1 must have treble only, left and right; outputs 2 and 3 must have the bass.
3. Put a suitable capacitor in series with each tweeter. It also blocks DC and softens turn-on thumps, which come after the DSP.
4. Label every cable and amplifier channel, turn the amplifiers off, and only then connect the tweeters.

Repeat this after every change of wiring, interface or channel order.

- Start with every amplifier turned down, play quietly, and check one output at a time before you raise the level.
- Turn amplifiers on last and off first, and mute them before you load a changed configuration.
- Turn off tone controls, bass boost and "loudness" on the amplifiers: they come after the limiter.

## More

- [Starter DSP profiles](../../dsp-profiles/) and [their guide](../../../docs/guides/starter-dsp-profiles.md)
- [CamillaDSP safety linting guide](../../../docs/guides/camilladsp-safety-linting-guide.md)
- [Active bi-amp crossover guide](../../../docs/guides/active-biamp-crossover-guide.md)
- [Protect the tweeters](../../../docs/guides/hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters)
- [All starter kits](../README.md)

## Share your build

Did it work in your garage, or did you have to change something? Tell us in an
[issue](https://github.com/blankenshipz/garage-audio/issues), or send an improvement as a [pull
request](https://github.com/blankenshipz/garage-audio/pulls). Useful details: room size, speaker and sub types, crossover, and
what the measurement changed. Leave out device serials, host names and IP addresses.
