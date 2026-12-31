# Home gym 2.2 with dual opposing subs

Two mains and two subwoofers on opposite walls. Each sub has its own delay, trim and PEQ cut, for bass that is more even across
the whole floor.

**Use case:** a garage gym where people move between the rack, the bike and the mat. With one sub, the bass booms at one station
and is gone at the next.

> This is a starting point, not a tuned system. The kit passes the linter and CamillaDSP's own check, but it has not been measured
> or heard in your room, and a pass is not permission to play loud.

## Output map

Stereo in (2 channels), 4 outputs. Outputs count from 0; many interfaces print numbers from 1 on the case.

| Output | Label | Speaker | Filters, in order |
|---|---|---|---|
| 0 | `main_left` | Left main | 80 Hz high-pass, PEQ cut, limiter |
| 1 | `main_right` | Right main | 80 Hz high-pass, PEQ cut, limiter |
| 2 | `sub_a` | Sealed sub A | 20 Hz subsonic high-pass, 80 Hz low-pass, PEQ cut, -3 dB trim, 1 ms delay, limiter |
| 3 | `sub_b` | Sealed sub B | 20 Hz subsonic high-pass, 80 Hz low-pass, PEQ cut, -4 dB trim, 3 ms delay, limiter |

- **Crossover:** Linkwitz-Riley, fourth order (24 dB per octave), 80 Hz.
- **Mono subs:** each takes L and R at -6.02 dB, so equal bass in both adds up to 0 dB, not +6 dB.
- **Two subs add up in the room**, by up to 6 dB where they arrive together. The trims offset part of that.
- **Sealed subs assumed.** For ported ones, see [Ported subs](#ported-subs).
- **Limiter:** -1.0 dBFS, last on every output. It catches peaks; it does **not** protect a driver from too much sustained power.
- **Cut-only:** no filter or mixer gain is above 0 dB.

## What you need

- **An audio interface with at least 4 playback channels.** Four-output interfaces are common.
- **An amplifier channel for each output:** two for the mains, one for each sub (or two powered subs).
- **A stereo source** that reaches CamillaDSP as a 2-channel ALSA capture device.
- CamillaDSP 4.1 on Linux, and Python 3.13 or newer with a checkout of this repository for the linter.

## Copy and adapt

Run everything from the root of the checkout. Edit a copy **outside** the repository, so your device names are never committed:

```sh
mkdir -p ../my-garage-audio
cp examples/garage-starter-kits/03-home-gym-dual-sub/camilladsp.yml ../my-garage-audio/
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
  --config examples/garage-starter-kits/03-home-gym-dual-sub/camilladsp.yml \
  --speaker-mode 2.2
```

Expected: `Verdict: PASS`, and no line that starts with `Warning:`. The tweeter and ported-sub checks say `skipped`: this kit has
neither.

```sh
camilladsp --check examples/garage-starter-kits/03-home-gym-dual-sub/camilladsp.yml
```

Expected: `Config is valid`. This checks the file, not whether your interface accepts the format and channel count. If CamillaDSP
is not installed, extract the vendored x86-64 Linux binary:

```sh
dsp_dir=$(mktemp -d)
tar -xzf vendor/dsp/camilladsp-linux-amd64-v4.1.3.tar.gz -C "$dsp_dir"
"$dsp_dir/camilladsp" --check examples/garage-starter-kits/03-home-gym-dual-sub/camilladsp.yml
```

## Customize after measuring

1. **Measure each sub alone**, at every station, and set `sub_a_trim` and `sub_b_trim` so both are equally loud. Trims stay at 0
   dB or below.
2. **Set `sub_a_delay` and `sub_b_delay`** so the subs work together at 80 Hz with the mains. 1 and 3 ms are placeholders.
3. **Measure both subs together**, then replace or remove the PEQ cuts at 34, 52 and 125 Hz.

Judge the average of all stations, not one perfect spot.

### Ported subs

The 20 Hz high-pass may be too low for ported subs. Set `sub_subsonic` to at least 18 Hz and at least 0.7 × the port tuning, and
add this to the lint command, with your tuning:

```text
--ported-sub-channel sub_a --ported-sub-channel sub_b --port-tuning-hz <Fb>
```

### Rules

- **Never boost.** Cut clear peaks only. A dip is a cancellation: move the speaker, sub or seat instead of filling it.
- **Delays are never negative**, and stay within 0 to 20 ms here. If an output arrives too late, delay the *other* outputs
  instead.
- New filters go **before** `output_limiter`, never after it.

## Safety

- Turn off the low-pass of each sub's own amplifier, or set it as high as it goes. Two crossovers in a row leave a hole.
- Keep subs, stands and cables clear of dropped weights and moving equipment.
- Loud music for a whole workout adds up. Check the level where people train, not at the door.
- Start with every amplifier turned down, play quietly, and check one output at a time before you raise the level.
- Turn amplifiers on last and off first, and mute them before you load a changed configuration.
- Turn off tone controls, bass boost and "loudness" on the amplifiers: they come after the limiter.

## More

- [Starter DSP profiles](../../dsp-profiles/) and [their guide](../../../docs/guides/starter-dsp-profiles.md)
- [CamillaDSP safety linting guide](../../../docs/guides/camilladsp-safety-linting-guide.md)
- [Multi-sub walkthrough](../../../docs/guides/multi-sub-walkthrough.md)
- [Hearing safety](../../../docs/guides/hearing-safety-and-noise-dose-guide.md)
- [All starter kits](../README.md)

## Share your build

Did it work in your garage, or did you have to change something? Tell us in an
[issue](https://github.com/blankenshipz/garage-audio/issues), or send an improvement as a [pull
request](https://github.com/blankenshipz/garage-audio/pulls). Useful details: room size, speaker and sub types, crossover, and
what the measurement changed. Leave out device serials, host names and IP addresses.
