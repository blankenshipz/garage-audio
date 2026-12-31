# Two-car garage 2.1

Two main speakers and one mono subwoofer for a concrete garage, with an 80 Hz crossover and cuts for the bass peaks that hard,
parallel walls cause.

**Use case:** a two-car garage with a bare concrete floor, bookshelf or PA speakers on the back wall and a sealed sub in a corner.
Some bass notes boom at the workbench, others vanish.

> This is a starting point, not a tuned system. The kit passes the linter and CamillaDSP's own check, but it has not been measured
> or heard in your room, and a pass is not permission to play loud.

## Output map

Stereo in (2 channels), 3 outputs. Outputs count from 0; many interfaces print numbers from 1 on the case.

| Output | Label | Speaker | Filters, in order |
|---|---|---|---|
| 0 | `main_left` | Left main | 80 Hz high-pass, PEQ cut, limiter |
| 1 | `main_right` | Right main | 80 Hz high-pass, PEQ cut, limiter |
| 2 | `sub` | Sealed sub | 20 Hz subsonic high-pass, 80 Hz low-pass, two PEQ cuts, 1 ms delay, limiter |

- **Crossover:** Linkwitz-Riley, fourth order (24 dB per octave), 80 Hz.
- **Mono sub:** L and R at -6.02 dB each, so equal bass in both adds up to 0 dB, not +6 dB.
- **Sealed sub assumed.** For a ported one, use the subsonic high-pass and lint options of [kit
  02](../02-woodshop-nearfield-sub/).
- **Limiter:** -1.0 dBFS, last on every output. It catches peaks; it does **not** protect a driver from too much sustained power.
- **Cut-only:** no filter or mixer gain is above 0 dB.

## What you need

- **An audio interface with at least 3 playback channels.** Three-channel interfaces are rare, so in practice this means 4 or
  more; see step 3 below.
- **An amplifier channel for each output:** two for the mains, one for the sub (or a powered sub).
- **A stereo source** that reaches CamillaDSP as a 2-channel ALSA capture device.
- CamillaDSP 4.1 on Linux, and Python 3.13 or newer with a checkout of this repository for the linter.

## Copy and adapt

Run everything from the root of the checkout. Edit a copy **outside** the repository, so your device names are never committed:

```sh
mkdir -p ../my-garage-audio
cp examples/garage-starter-kits/01-two-car-garage-2.1/camilladsp.yml ../my-garage-audio/
aplay -l      # playback devices
arecord -l    # capture devices
```

In your copy:

1. **Device names:** replace `hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER`. Prefer `hw:CARD=<NAME>` with the card name
   from the lists above: a card number can change after a restart.
2. **Format and rate:** set `format` and `samplerate` to what your interface supports.
3. **Channel count:** many multichannel USB interfaces only open with all their channels. If yours needs 8, set `playback:
   channels` **and** the mixer's `out` to 8 together, and add a label for each new output (`unused_3`, ...). Outputs without a
   mapping stay silent.
4. **Channel indices:** if a speaker is on another output, change its `dest` in the mixer, its `channels: [...]` in the pipeline
   and the position of its label together.
5. **Clocks:** if capture and playback are different devices, their clocks drift apart. See `enable_rate_adjust` and resampling in
   the CamillaDSP documentation; this kit uses neither.

## Verify

These commands only read the file; nothing is played. Point them at your copy after every edit.

```sh
python3 examples/dsp-linter/lint_dsp_config.py \
  --config examples/garage-starter-kits/01-two-car-garage-2.1/camilladsp.yml \
  --speaker-mode 2.1
```

Expected: `Verdict: PASS`, and no line that starts with `Warning:`. The tweeter and ported-sub checks say `skipped`: this kit has
neither.

```sh
camilladsp --check examples/garage-starter-kits/01-two-car-garage-2.1/camilladsp.yml
```

Expected: `Config is valid`. This checks the file, not whether your interface accepts the format and channel count. If CamillaDSP
is not installed, extract the vendored x86-64 Linux binary:

```sh
dsp_dir=$(mktemp -d)
tar -xzf vendor/dsp/camilladsp-linux-amd64-v4.1.3.tar.gz -C "$dsp_dir"
"$dsp_dir/camilladsp" --check examples/garage-starter-kits/01-two-car-garage-2.1/camilladsp.yml
```

## Customize after measuring

- **PEQ (`main_peq_1`, `sub_peq_1`, `sub_peq_2`):** 125, 29 and 57 Hz are examples of garage room modes, not yours. Replace or
  remove them.
- **`sub_delay`:** 1 ms is a placeholder. Align the sub with the mains at 80 Hz from a measurement at the listening position.
- **Never boost.** Cut clear peaks only. A dip is a cancellation: move the speaker, sub or seat instead of filling it.
- **Delays are never negative**, and stay within 0 to 20 ms here. If an output arrives too late, delay the *other* outputs
  instead.
- New filters go **before** `output_limiter`, never after it.

## Safety

- Turn off the low-pass of the sub's own amplifier, or set it as high as it goes. Two crossovers in a row leave a hole.
- Start with every amplifier turned down, play quietly, and check one output at a time before you raise the level.
- Turn amplifiers on last and off first, and mute them before you load a changed configuration.
- Turn off tone controls, bass boost and "loudness" on the amplifiers: they come after the limiter.

## More

- [Starter DSP profiles](../../dsp-profiles/) and [their guide](../../../docs/guides/starter-dsp-profiles.md)
- [CamillaDSP safety linting guide](../../../docs/guides/camilladsp-safety-linting-guide.md)
- [Room modes and standing waves](../../../docs/guides/room-modes-and-standing-waves-guide.md)
- [All starter kits](../README.md)

## Share your build

Did it work in your garage, or did you have to change something? Tell us in an
[issue](https://github.com/blankenshipz/garage-audio/issues), or send an improvement as a [pull
request](https://github.com/blankenshipz/garage-audio/pulls). Useful details: room size, speaker and sub types, crossover, and
what the measurement changed. Leave out device serials, host names and IP addresses.
