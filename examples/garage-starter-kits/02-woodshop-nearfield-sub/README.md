# Woodshop nearfield monitors and ported sub

Two nearfield monitors at the bench and one **ported** subwoofer. Gentle cuts between 200 and 400 Hz keep voices clear, and a
subsonic high-pass protects the sub below its port tuning.

**Use case:** podcasts, radio and music at the workbench, with the monitors within arm's reach against a wall and the sub under
the bench. Voices sound boxy, and turning up only adds mud.

> This is a starting point, not a tuned system. The kit passes the linter and CamillaDSP's own check, but it has not been measured
> or heard in your room, and a pass is not permission to play loud.

## Output map

Stereo in (2 channels), 3 outputs. Outputs count from 0; many interfaces print numbers from 1 on the case.

| Output | Label | Speaker | Filters, in order |
|---|---|---|---|
| 0 | `monitor_left` | Left monitor | 80 Hz high-pass, two clarity cuts, limiter |
| 1 | `monitor_right` | Right monitor | 80 Hz high-pass, two clarity cuts, limiter |
| 2 | `sub` | Ported sub | 22 Hz subsonic high-pass, 80 Hz low-pass, PEQ cut, 1 ms delay, limiter |

- **Crossover:** Linkwitz-Riley, fourth order (24 dB per octave), 80 Hz.
- **Mono sub:** L and R at -6.02 dB each, so equal bass in both adds up to 0 dB, not +6 dB.
- **Subsonic high-pass: mandatory.** The placeholder port tuning is **Fb = 30 Hz**. The high-pass has to be at least 18 Hz and at
  least 0.7 × Fb = 21 Hz; this kit uses 22 Hz, Butterworth, fourth order.
- **Limiter:** -1.0 dBFS, last on every output. It catches peaks; it does **not** protect a driver from too much sustained power.
- **Cut-only:** no filter or mixer gain is above 0 dB.

## What you need

- **An audio interface with at least 3 playback channels.** Three-channel interfaces are rare, so in practice this means 4 or
  more; see step 3 below.
- **An amplifier channel for each output:** none if the monitors and sub are powered; otherwise two for the monitors and one for
  the sub.
- **A stereo source** that reaches CamillaDSP as a 2-channel ALSA capture device.
- CamillaDSP 4.1 on Linux, and Python 3.13 or newer with a checkout of this repository for the linter.

## Copy and adapt

Run everything from the root of the checkout. Edit a copy **outside** the repository, so your device names are never committed:

```sh
mkdir -p ../my-garage-audio
cp examples/garage-starter-kits/02-woodshop-nearfield-sub/camilladsp.yml ../my-garage-audio/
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
  --config examples/garage-starter-kits/02-woodshop-nearfield-sub/camilladsp.yml \
  --speaker-mode 2.1 \
  --ported-sub-channel sub --port-tuning-hz 30
```

Expected: `Verdict: PASS`, and no line that starts with `Warning:`. `subsonic_highpass` must say `pass`, not `skipped`. Use the
real tuning of your sub for `--port-tuning-hz`.

```sh
camilladsp --check examples/garage-starter-kits/02-woodshop-nearfield-sub/camilladsp.yml
```

Expected: `Config is valid`. This checks the file, not whether your interface accepts the format and channel count. If CamillaDSP
is not installed, extract the vendored x86-64 Linux binary:

```sh
dsp_dir=$(mktemp -d)
tar -xzf vendor/dsp/camilladsp-linux-amd64-v4.1.3.tar.gz -C "$dsp_dir"
"$dsp_dir/camilladsp" --check examples/garage-starter-kits/02-woodshop-nearfield-sub/camilladsp.yml
```

## Customize after measuring

- **Port tuning first.** Find Fb in the data sheet of your sub, then set `sub_subsonic` to the higher of 18 Hz and 0.7 × Fb, or
  above. For Fb = 40 Hz, that is at least 28 Hz. When in doubt, go higher.
- **`clarity_peq_1` and `clarity_peq_2`:** -2.5 dB at 250 Hz and -2 dB at 380 Hz are gentle placeholders. Remove them if voices
  sound thin.
- **`sub_peq_1` and `sub_delay`:** 45 Hz and 1 ms are placeholders for your own measurement.
- **Never boost.** Cut clear peaks only. A dip is a cancellation: move the speaker, sub or seat instead of filling it.
- **Delays are never negative**, and stay within 0 to 20 ms here. If an output arrives too late, delay the *other* outputs
  instead.
- New filters go **before** `output_limiter`, never after it.

## Safety

- **Never remove or lower `sub_subsonic` without knowing Fb.** Below the tuning, a ported driver can hit its limits even at a
  moderate level.
- Turn off the low-pass of the sub's own amplifier, or set it as high as it goes. Two crossovers in a row leave a hole.
- Do not turn the system up to beat a saw or planer. Hearing protection comes first.
- Start with every amplifier turned down, play quietly, and check one output at a time before you raise the level.
- Turn amplifiers on last and off first, and mute them before you load a changed configuration.
- Turn off tone controls, bass boost and "loudness" on the amplifiers: they come after the limiter.

## More

- [Starter DSP profiles](../../dsp-profiles/) and [their guide](../../../docs/guides/starter-dsp-profiles.md)
- [CamillaDSP safety linting guide](../../../docs/guides/camilladsp-safety-linting-guide.md)
- [Subwoofer enclosures and subsonic protection](../../../docs/guides/subwoofer-enclosure-and-subsonic-protection.md)
- [Speech clarity](../../../docs/guides/speech-clarity-and-workshop-pa-guide.md)
- [All starter kits](../README.md)

## Share your build

Did it work in your garage, or did you have to change something? Tell us in an
[issue](https://github.com/blankenshipz/garage-audio/issues), or send an improvement as a [pull
request](https://github.com/blankenshipz/garage-audio/pulls). Useful details: room size, speaker and sub types, crossover, and
what the measurement changed. Leave out device serials, host names and IP addresses.
