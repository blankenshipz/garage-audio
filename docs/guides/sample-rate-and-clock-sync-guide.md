# Sample Rate, Resampling & Clock Sync Guide

How to choose one sample rate for a CamillaDSP system, convert the music only once, keep two digital clocks from clicking, and not lose
quality to a short word length. A small script checks your chain first.

> **The one rule: one rate, one clock, one conversion at most.** If a second clock cannot be avoided, something has to follow it.

> **Planning only.** The script judges the values that you state. It opens no audio device, measures no clock, and writes and applies
> nothing. The presets are examples, not your system. The settings are for a CamillaDSP that you run yourself: the Garage Audio device
> worker builds its own configuration and does not read them.

| You want to | Go to |
|---|---|
| Know the rules in one minute | [The short version](#the-short-version) |
| Choose between 44.1, 48 and 96 kHz | [Choose the sample rate](#choose-the-sample-rate) |
| Get rid of a click every few minutes | [Two clocks: periodic clicks and pops](#two-clocks-periodic-clicks-and-pops) |
| Play Spotify or AirPlay on a 48 kHz system | [Resample once, and well](#resample-once-and-well) |
| Know if you need dither, or headroom | [Bit depth, dither and headroom](#bit-depth-dither-and-headroom) |
| Fit many channels through one USB cable | [USB bandwidth](#usb-bandwidth) |
| Keep several rooms together | [Several rooms](#several-rooms) |
| Know what the verdict does not cover | [What the advisor does not know](#what-the-advisor-does-not-know) |
| Check your own chain | [Use the script](#use-the-script) |
| See a PASS, a WARN, a FAIL and a refusal | [Examples](#examples) |

| File | What it is |
|---|---|
| [`audit_clock_chain.py`](../../examples/sample-rate/audit_clock_chain.py) | The script. Standard library only, no network |
| [`test_clock_chain.py`](../../examples/sample-rate/test_clock_chain.py) | Its tests |
| [`sample_rate_advisor.py`](../../garage_audio/sample_rate_advisor.py) | The advisor that gives the verdict |
| [Sample rate advisor](../sample-rate-advisor.md) | Its reference: every field, limit and formula |

## The short version

- **Turn the amplifier down before you change a rate, a format or a buffer.** A wrong one can play as loud noise.
- **48 kHz is a good default.** Take 44.1 kHz if nearly all your music has that rate, and 96 kHz only if you have a reason and the processor
  has room.
- **Clicks at regular intervals usually mean two clocks.** Use one interface for input and output with one clock source, or set
  `enable_rate_adjust: true`, with an asynchronous resampler if CamillaDSP cannot tune the capture clock.
- **A larger buffer does not cure drift.** It only makes the time between the clicks longer.
- **Convert once, in CamillaDSP, straight to the rate of the DAC.** `AsyncSinc` with `Balanced` is enough.
- **Play in 24 bits or more.** Then you need no dither, and digital volume costs nothing that you can hear.
- **Leave about 3 dB of digital headroom** for boosts and inter-sample peaks. The script does **not** check this one.
- **A new rate needs new filters.** FIR taps and raw biquad coefficients belong to one rate. With the wrong ones, a crossover moves and can
  send bass to a tweeter.

## Choose the sample rate

A rate of 44.1 kHz carries sound up to 22.05 kHz, and that covers human hearing. A higher rate does not make the music more detailed. It
moves the filters of the converters further away from the audible range, and it costs work.

| Rate | Good for | The price |
|---|---|---|
| 44.1 kHz | A system for Spotify, AirPlay and CDs only | Films and most video at 48 kHz have to be converted |
| 48 kHz | A mix of music, TV and films; microphones and most studio gear | Music at 44.1 kHz has to be converted once |
| 96 kHz | Recordings that are made at 96 kHz, and an interface that already runs there | Twice the samples for each filter, twice the USB traffic |

**Do not go up to 96 kHz to improve 44.1 kHz music.** The conversion adds nothing, and the ratio is still no whole number. If the DAC can
follow the music, 44.1 kHz straight through is the cleanest.

### What 96 kHz costs in CamillaDSP

- **IIR filters** (biquads, for EQ and crossovers) do the same work for every sample. Twice the rate is twice the work. That is seldom a
  problem.
- **FIR filters** are different. What a FIR filter can do in the bass depends on its **length in time**, `taps / rate`. At 96 kHz the same
  number of taps lasts half as long and is half as precise in the bass. For the same filter you need twice the taps, and there are twice as many samples to
  run through it. Convolved directly, that is four times the work. CamillaDSP uses FFTs, so it is only a little more than twice.
- **Chunks** are counted in frames. The same `chunksize` at 96 kHz takes half the time: half the delay per chunk, but also half the time to
  finish the work before the buffer runs empty.

The advisor keeps the duration of a chunk about equal and doubles the frames. **So with its settings, 96 kHz does not lower the delay.** These numbers come from it, with 65536 taps
as an example of a FIR filter:

```sh
python3 - <<'PY'
from garage_audio import sample_rate_advisor as advisor

for rate in (44100, 48000, 96000):
    clocks = advisor.plan_clock_domains({'capture_type': 'streamer', 'dac_rate_hz': rate})
    print(f"{rate} Hz  chunksize {clocks['chunksize']} = {clocks['chunk_ms']:.1f} ms   1024 frames = {1000 * 1024 / rate:.1f} ms   "
          f"65536 taps = {65536 / rate:.2f} s, {rate / 65536:.2f} Hz per step")
PY
```

```text
44100 Hz  chunksize 1024 = 23.2 ms   1024 frames = 23.2 ms   65536 taps = 1.49 s, 0.67 Hz per step
48000 Hz  chunksize 1024 = 21.3 ms   1024 frames = 21.3 ms   65536 taps = 1.37 s, 0.73 Hz per step
96000 Hz  chunksize 2048 = 21.3 ms   1024 frames = 10.7 ms   65536 taps = 0.68 s, 1.46 Hz per step
```

For less delay, make the base smaller, at any rate. The base is the chunk size at 48 kHz, so 256 becomes 512 at 96 kHz:

```sh
python3 examples/sample-rate/audit_clock_chain.py --source-rate 96000 --dac-rate 96000 --base-chunksize 256 | grep -E 'chunksize|target_level|^Result'
```

```text
  base_chunksize:              256   (given)
  chunksize:                   512 frames, 5.3 ms
  target_level:                512 frames, 5.3 ms
  chunksize:                   512
  target_level:                512
Result: PASS
```

The advisor calculates this, but **it does not know if your processor keeps up**. Small chunks make long FIR filters more expensive. Watch
the processing load that CamillaDSP reports, and the number of dropouts, over a whole evening. A linear-phase FIR filter also has a delay of
its own, about half its length, which no chunk size takes away. For the delay of the whole chain see the
[lip-sync and latency guide](av-lipsync-and-codec-latency.md).

### Three garage decisions

- **Streaming corner, one stereo DAC.** Everything is Spotify and AirPlay: run the DAC at 44.1 kHz. No resampler, no warning.
- **TV, music and an active crossover.** Run everything at 48 kHz and convert the music once.
- **Home studio.** Use the rate of the project, and one interface for recording and playback. 48 kHz with 24 bits is enough for nearly every
  recording. Take 96 kHz if the project asks for it, not for the speakers.

**When you change the rate, make the filters again.** CamillaDSP calculates its named filters, such as a `Peaking` or a `LinkwitzRileyLowpass`,
for the new `samplerate`. It cannot do that for FIR files and raw coefficients. Check the new configuration with the
[DSP linter](../dsp-linter.md) before any sound.

## Two clocks: periodic clicks and pops

Every digital device counts its samples with a crystal, and no two crystals agree exactly. A Toslink output that says 48000 Hz and a USB DAC that
says 48000 Hz differ by some millionths (ppm). One delivers a little more than the other takes. The buffer in between slowly fills up or runs
empty, and then it clicks. After that it starts again: **that is why the clicks come at regular intervals.**

```text
  TV or CD player             computer                    USB DAC
  crystal A   --Toslink-->  [ capture > CamillaDSP > playback buffer ]  --USB-->  crystal B
                                                     fills or runs empty
```

How long it takes for one buffer of 1024 frames at 48 kHz. The differences are examples, **not values that anybody measured for you**:

```sh
python3 - <<'PY'
for ppm in (10, 50, 100):
    samples = 48000 * ppm / 1e6
    print(f'{ppm:>3} ppm  {samples:.2f} samples per second   1024 frames after {1024 / samples / 60:4.1f} min   '
          f'8192 frames after {8192 / samples / 60:5.1f} min')
PY
```

```text
 10 ppm  0.48 samples per second   1024 frames after 35.6 min   8192 frames after 284.4 min
 50 ppm  2.40 samples per second   1024 frames after  7.1 min   8192 frames after  56.9 min
100 ppm  4.80 samples per second   1024 frames after  3.6 min   8192 frames after  28.4 min
```

Eight times the buffer gives eight times the interval, and a lot more delay. The click still comes.

### Is it the clock?

| What you hear | Likely cause |
|---|---|
| A click or a short gap at a steady interval of minutes, whatever is playing | Two clocks |
| Crackling that gets worse when the computer is busy | The processor or too small a chunk |
| Random dropouts on wireless streams only | The network: see [network audio and Wi-Fi tuning](network-audio-and-wifi-tuning.md) |
| Ticks when a machine or a light is switched | Electrical noise or a bad cable |
| Loud noise at once after a change | A wrong format or bit stream. **Turn off the amplifier** |

A count of the intervals with a stopwatch helps. The buffer level that CamillaDSP reports helps more: a level that moves slowly in one direction is
drift.

### Which chains have two clocks

| Chain | Clocks | What to do |
|---|---|---|
| A player on the same computer straight into CamillaDSP | One: the DAC sets the pace | Rate adjust off |
| S/PDIF, Toslink or AES from another device, USB DAC for output | Two | Rate adjust on, with an asynchronous resampler |
| A USB microphone or USB turntable, another USB DAC for output | Two, even on one USB hub | The same |
| HDMI capture and a USB DAC | Two | The same |
| An ALSA loopback | The advisor counts one, but it often behaves as two. [See below](#the-alsa-loopback) | `clock_relation` `independent`, rate adjust on |
| ADAT between two interfaces | Two, unless one follows the other | Make one the clock source, and set the other to its ADAT or word clock input |
| Analog inputs and outputs of **one** interface | One | Rate adjust off |

ADAT has no `capture_type` of its own. State what is true for the clocks: an ADAT expander that follows your interface is part of this interface, so
`--capture-type adc --same-device`.

### Fix 1: one common clock

The best repair has no resampler. **One device is the clock source, and all others follow it.**

- **Use one interface for input and output.** A stereo DAC plus a USB microphone are two clocks; an interface with both is one.
- **Digital inputs need one more setting.** The TV that sends Toslink keeps its own crystal, even if the input is on the interface that also plays. Set
  the clock source of the interface to `S/PDIF`, so that it follows the TV. On `Internal`, there are still two clocks, unless the input has a sample rate converter
  of its own. **`--same-device` cannot see this setting**: use it for a digital input only if the interface follows it.
- **Studio gear** can share a word clock cable: one source, all others on external clock, with the cable terminated as the manual says. Exactly one source, and the
  same rate on all devices.
- If the source stops, an interface that follows it can lose its clock. Try once what it does then, with the amplifier turned down.

With an interface or a word clock, tell the script what you have. Both are a PASS without a resampler:

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset unsynced-dual-clock-fail --clock-relation shared | grep -E '  Clocks|resampler:  |^Result'
python3 examples/sample-rate/audit_clock_chain.py --preset unsynced-dual-clock-fail --same-device | grep -E '  Clocks|resampler:  |^Result'
```

```text
  Clocks:                      1
  resampler:                   null
Result: PASS
  Clocks:                      1
  resampler:                   null
Result: PASS
```

### Fix 2: let CamillaDSP follow

If two clocks have to stay, CamillaDSP can watch its playback buffer and correct the rate a tiny bit. For Toslink into a USB DAC at 48 kHz the advisor recommends this. Your own
configuration also needs `capture`, `playback`, filters and so on; this is not a complete file:

```yaml
devices:
  samplerate: 48000
  capture_samplerate: 48000
  chunksize: 1024
  enable_rate_adjust: true
  target_level: 2048
  adjust_period: 5
  resampler:
    type: AsyncSinc
    profile: Balanced
```

| Setting | What it does |
|---|---|
| `enable_rate_adjust` | Turns the correction on |
| `resampler` | Does the correction. **Needed at equal rates too**, because only an asynchronous resampler can change its ratio while it plays. `Synchronous` cannot |
| `target_level` | The buffer level that is kept, in frames. The advisor takes two chunks with rate adjust: room for both directions |
| `chunksize` | The frames that are worked on at once. Larger is safer and slower |
| `adjust_period` | Seconds between two corrections. The advisor takes 5; the default of CamillaDSP is 10 |

If it still clicks with rate adjust on, look for another reason: too small a chunk, a busy processor, or a source whose rate is not the one that you
stated.

**Rate adjust with one clock is not a safety net.** There is nothing to correct, and the advisor warns.

### The ALSA loopback

A loopback connects a player to CamillaDSP on the same computer. It takes its pace from a timer of the system unless it is tied to the DAC, so it can drift
against the DAC. By default, the advisor counts it as one clock and passes, with a note about this. **If the buffer level moves, state
`--clock-relation independent`.** The repair is cheap: CamillaDSP can tune the clock of the loopback itself, so there is no resampler at equal rates. The USB gadget works the
same way. The preset [`hires-96k-camilladsp-budget`](#96-khz-and-eight-channels-pass) shows it.

## Resample once, and well

Spotify Connect and classic AirPlay deliver 44.1 kHz. For a DAC at 48 kHz, 147 samples have to become 160. Nearly every new sample falls between two old ones, so the
filter has to be good. A good one is far below anything you can hear, and then the `WARN` is only a hint that a DAC at 44.1 kHz would need no conversion.

| Resampler | Use it for |
|---|---|
| `AsyncSinc`, `Balanced` | **The default.** 44.1 to 48 kHz, 96 to 48 kHz, and following a second clock |
| `AsyncSinc`, `Accurate` | The same with more work. No DAC shows the difference |
| `AsyncSinc`, `Fast` | Whole ratios on a weak computer. For 44.1 to 48 kHz, the advisor raises it to `Balanced` |
| `AsyncPoly`, `Cubic` | Very light, but no filter against aliases. Never for going to a lower rate |
| `Synchronous` | Quick and very good for a fixed ratio with **one** clock. Cannot follow a second one |

### Find the hidden converters

Conversions like to hide in front of CamillaDSP. Look at each stage:

- **The player or receiver.** Turn off "resample to 96 kHz", "upsampling" and the like.
- **The sound server or `plug` device.** They convert without asking. The `plug` type of ALSA can use a simple converter. Open the `hw` device where you can.
- **Behind CamillaDSP.** CamillaDSP opens the DAC at its own `samplerate`. If another rate comes out in the end, something converts again.

A sound server at 48 kHz, between music at 44.1 kHz and a DAC at 44.1 kHz, converts twice for nothing. `--stage-rate` tells the script about it:

```sh
python3 examples/sample-rate/audit_clock_chain.py --source-rate 44100 --stage-rate 48000 --dac-rate 44100 | sed -n '/^Conversions/,/^$/p;/^Warnings/,/^Recommended/p'
```

```text
Conversions:
  Step                            From           To  Ratio         Kind
  source > stage_1            44100 Hz     48000 Hz  160/147       non_integer
  stage_1 > processing        48000 Hz     44100 Hz  147/160       non_integer
  processing > dac            44100 Hz     44100 Hz  1/1           exact
  Conversions: 2, needed: 0

Warnings:
  - sample_rates.multi_stage: The chain 44100 > 48000 > 44100 > 44100 converts the rate 2 times, but no conversion is needed.
  - sample_rates.conversion_ratio: The ratio is no whole number for 44100 to 48000 Hz, 48000 to 44100 Hz.

Recommendations:
  - Run every stage at 44100 Hz, so that nothing has to be resampled.
  - Take out the stages at other rates: 44100 to 44100 Hz needs no such ratio.
  - Rate adjust is off, so the Synchronous resampler would do as well: it is quicker and about as good as the Accurate profile, but it cannot follow a second clock.

Recommended CamillaDSP settings:
```

**A lower rate in the middle is worse**: what it cuts off does not come back. Here a 96 kHz recording goes through a stage at 44.1 kHz:

```sh
python3 examples/sample-rate/audit_clock_chain.py --source-rate 96000 --stage-rate 44100 --dac-rate 96000 | grep -E '^  - sample_rates|^Result'
```

```text
  - sample_rates.multi_stage: The chain 96000 > 44100 > 96000 > 96000 converts the rate 2 times, but no conversion is needed.
  - sample_rates.conversion_ratio: The ratio is no whole number for 96000 to 44100 Hz, 44100 to 96000 Hz.
  - sample_rates.audio_bandwidth: A stage at 44100 Hz cuts off everything above 22050 Hz, and a higher rate behind it does not bring that back.
Result: WARN
```

### Streamers and their buffers

- **A streamer that plays into CamillaDSP on the same computer** is read at the pace of the DAC. That is one clock: `--capture-type streamer`.
- **An AirPlay receiver has a second job**: it follows the clock of the sender and corrects small differences by itself. That is between the
  sender and the receiver, and the advisor does not judge it.
- **A streamer that plays into an ALSA loopback** is a loopback for the advisor: `--capture-type loopback --clock-relation independent`.
- **A separate streamer box with a Toslink output** is a second clock: `--capture-type toslink`.

Spotify streams are lossy unless your plan and your device say otherwise. No resampler repairs what a codec has left out, and none is needed to hide it.

## Bit depth, dither and headroom

### 24 bits to the DAC

Each bit is about 6 dB. 16 bits have a range of 98 dB, 24 bits have 146 dB, and no real DAC is better than about 21 bits. So 24 bits are enough, and 32 bits
do not sound better. They are only another container.

**Digital volume takes bits from the bottom.** 20 dB down in 16 bits leaves 78 dB, which can hiss or sound grainy at a close speaker. In 24 bits there are still
126 dB:

```sh
python3 - <<'PY'
from garage_audio import sample_rate_advisor as advisor

for playback in ('S16_LE', 'S24_3_LE'):
    for volume in (0, -20, -40):
        depth = advisor.evaluate_bit_depth({'source_format': 'S24_3_LE', 'playback_format': playback, 'dither': True,
                                            'digital_volume_db': volume})
        print(f"{playback:<9}{volume:>4} dB  effective SNR {depth['effective_snr_db']:6.2f} dB  {depth['status']}")
PY
```

```text
S16_LE      0 dB  effective SNR  98.08 dB  pass
S16_LE    -20 dB  effective SNR  78.08 dB  warn
S16_LE    -40 dB  effective SNR  58.08 dB  warn
S24_3_LE    0 dB  effective SNR 146.24 dB  pass
S24_3_LE  -20 dB  effective SNR 126.24 dB  pass
S24_3_LE  -40 dB  effective SNR 106.24 dB  pass
```

If the volume is always far down, lower the gain of the amplifier and not the digital volume. See [gain staging](gain-staging-and-limiter-guide.md).

### When dither is needed

CamillaDSP calculates with floats. To play in 16 bits, the rest is cut off, and this error follows the music: quiet reverb gets rough. Dither is a very quiet noise that is
added before the cut, so that the error becomes a steady hiss instead.

- **16-bit playback after any filter, volume or resampler: yes**, also for a 16-bit source.
- **24-bit or 32-bit playback: no.**
- **Untouched 16-bit music into a 16-bit DAC: no.**

The filter the advisor recommends goes **last** in the pipeline of each channel. Anything after it undoes it:

```yaml
filters:
  dither16:
    type: Dither
    parameters:
      type: Flat
      bits: 16
      amplitude: 2.0
```

Before you add it, look if the DAC takes 24 bits. That is the better repair.

### Headroom and inter-sample peaks

> **The advisor does not model inter-sample peaks.** Neither the script nor `sample_rate_advisor.py` looks at the level of the music, at boosts or at clipping. Its
> `DSP headroom` is something else: how much finer the numbers inside the DSP are than the playback format. A `PASS` says nothing about
> clipping. This section is general knowledge.

A sample is a point on a wave, and the top of the wave can lie between two points. So music whose samples just reach 0 dBFS can have a real peak above it: an **inter-sample
peak**, measured as **true peak** in dBTP. A resampler calculates new points on the same wave and can hit exactly this top. The textbook case is a tone at a
quarter of the sample rate:

```sh
python3 - <<'PY'
import math

def peak_db(step):                       # a tone of 12 kHz at 48 kHz; step 1 = the samples, less = in between
    return 20 * math.log10(max(abs(math.sqrt(2) * math.sin(math.pi / 2 * n * step + math.pi / 4)) for n in range(int(400 / step))))

print(f'highest sample {peak_db(1):+.2f} dBFS, true peak {peak_db(1 / 16):+.2f} dBTP')
PY
```

```text
highest sample +0.00 dBFS, true peak +3.01 dBTP
```

Loud modern masters often go a few tenths of a dB to 2 dB over, and lossy codecs can add to that. Special test signals go further.

- **Inside CamillaDSP nothing clips**, because floats go above 0 dBFS. It clips at the end, at the conversion to the format of the DAC.
- **Put a gain of about -3 dB in front**, plus the largest boost of your EQ. A boost of 4 dB needs about -7 dB. In 24 bits, this costs nothing that you can hear.
- **A limiter is no replacement for headroom.** The [limiter of CamillaDSP](gain-staging-and-limiter-guide.md#why-the-ceiling-is-3-db-lower-than-you-expect) cuts samples off, and does not see what is between them.
- Watch the counter of clipped samples in CamillaDSP. It has to stay at 0. **It does not see peaks between the samples** either, which can still
  clip in the DAC.
- **Do not turn up the amplifier to make up for it** before you know the new levels. The [DSP linter](../dsp-linter.md#how-the-level-is-worked-out) calculates the boosts of a configuration.

## USB bandwidth

`channels x rate x bytes x 8` is the traffic in bit/s, and playback and recording share the bus.

| | USB Audio Class 1 (`uac1`) | USB Audio Class 2 (`uac2`) |
|---|---|---|
| Speed | Full Speed, 12 Mbit/s | High Speed, 480 Mbit/s |
| Usable, as the advisor counts | 8.5 Mbit/s | 300 Mbit/s |
| Stereo, 24 bits, 96 kHz | Yes, but not with stereo recording at once | Yes |
| 8 channels, 24 bits, 48 kHz | No | Yes |

The first limit that people meet: stereo at 96 kHz works, and it stops when recording starts.

```sh
python3 examples/sample-rate/audit_clock_chain.py --source-rate 96000 --dac-rate 96000 --usb-mode uac1 --capture-channels 2 | grep -E '^USB|^  [> ] uac|^  - |^Result'; echo "exit status ${PIPESTATUS[0]}"
```

```text
USB bandwidth: 9.216 Mbit/s (playback 4.608, capture 4.608)
  > uac1  FAIL  108.4 % of 8.5 Mbit/s, packets of 576 of 1023 bytes
    uac2  PASS  3.1 % of 300 Mbit/s, packets of 72 of 3072 bytes
  - usb_bandwidth.usb_bandwidth: 9.216 Mbit/s take 108.423529 % of the 8.5 Mbit/s that uac1 can use, and packets of 576 of 1023 bytes: that does not fit.
  - Use fewer channels, a lower sample rate or a smaller format such as S24_3_LE, or an interface with USB Audio Class 2 on a High Speed port.
Result: FAIL
exit status 1
```

- **Count the channels that the device opens**, not your speakers. Many 8-channel interfaces always send all eight.
- **`auto` does not know your DAC.** It takes `uac1` if that is enough, and `uac2` otherwise. If yours is Class 1, or on an old hub, state `--usb-mode uac1`.
- **S24_3_LE** (3 bytes) saves a quarter against `S32_LE` and `S24_4_LE` (4 bytes), if the DAC takes it.
- Connect the interface directly to the computer, not together with disks and cameras on one hub.
- **Do not split an active crossover over two DACs.** Woofer and tweeter would run on two clocks and drift apart, and rate adjust follows only one playback device.

The [tables of the reference](../sample-rate-advisor.md#channel-limits) show how many channels fit at each rate.

## Several rooms

**The advisor judges one chain: one source, one CamillaDSP, one DAC.** It says nothing about two rooms against each other. Three presets that `PASS`
do not make three rooms that play together.

Each room has a DAC with a crystal of its own. If each one just plays at its own pace, they move apart, again with example values:

```sh
python3 - <<'PY'
for ppm in (10, 50, 100):
    print(f'{ppm:>3} ppm  {ppm * 3600 / 1000:5.0f} ms after one hour')
PY
```

```text
 10 ppm     36 ms after one hour
 50 ppm    180 ms after one hour
100 ppm    360 ms after one hour
```

A distance of a few ten milliseconds is already an echo in a doorway. So the rooms need something that keeps correcting:

- **Use one synchronized system for all rooms**, such as a group in AirPlay 2 or Snapcast. Its players share a time over the network, buffer the stream and adjust
  the pace for each device. That is a reclock per room, and it happens before this advisor looks.
- **Do not mix systems.** AirPlay in one room and Spotify Connect in another have no common time.
- **Spotify Connect to two separate devices** is two streams, not one group.
- **A fixed delay corrects an offset, not a drift.** If the rooms are right at first and wrong after an hour, it is a clock problem. If they are always wrong by the
  same amount, it is an offset.
- **Wired speakers from one interface** have one clock and never drift. For two zones close together, that is the simplest solution.
- CamillaDSP adds its delay to its room. Set the offset after the buffers are final.

Plan the offsets with the [zone sync planner](../zone-sync.md), and look at
[echo or drift between garage and patio](troubleshooting.md#echo-or-drift-between-garage-and-patio) if they move.

## What the advisor does not know

`sample_rate_advisor.py` **judges the values that you state. It measures nothing.** A `PASS` means that the numbers fit together.

| It cannot know | So you have to |
|---|---|
| Which rates, formats and channel counts the DAC really supports | Read the data sheet or the ALSA information of the device |
| How far two clocks are apart, and so when it will click | Watch the buffer level over an hour |
| If your interface really follows the digital input or word clock | Look at its clock source setting and its lock light |
| What else is on the USB bus | Leave room, and connect the interface directly |
| If the processor keeps up | Watch the load and the dropouts |
| The analogue noise of DAC and amplifier, mostly higher than its SNR | Listen with nothing playing; see [noise floor](../noise-floor-advisor.md) |
| Levels, clipping, boosts and inter-sample peaks | Leave [headroom](#headroom-and-inter-sample-peaks) |
| Jitter, cable faults, codec quality, and drift between rooms | Use the pages under [Where next](#where-next) |

**What it simplifies:**

- **A loopback counts as one clock**, and so does a pipe. For a loopback on the system timer or a live recorder, state `independent`.
- **`same_device` is believed**, for digital inputs too. [See Fix 1](#fix-1-one-common-clock).
- **The noise of the dither**, some 5 dB, is not taken off the SNR.
- **`F32_LE` counts as 24 bits**, for its significand. So 32-bit float has the same SNR here as 24-bit integers.
- **Playback and capture are both counted at the DAC rate** on USB.
- `uac1` means Full Speed and `uac2` means High Speed. Class 2 over Full Speed and Class 3 are not modelled, and the usable rates are cautious numbers of the advisor,
  not of the USB standard.
- The names of resamplers and formats follow CamillaDSP 4.1. Check your file with `camilladsp --check <file>`.

**What can surprise you:**

- **"Set enable_rate_adjust to true" can appear although it is on.** With two clocks the advice is always listed, also in a `PASS`. It is no error: read the `Checks`.
- **`processed: false` does not count if something resamples.** A resampler changes every sample, so the audit takes `true` then. `Inputs` still shows your value.
- **A clock `FAIL` still has recommended settings**, because they are the repair. **A USB `FAIL` has none**, because the format does not fit through the cable.
- **The settings belong to the chain as you stated it.** If you take out a stage, run the audit again.
- **Rates in a file must be whole numbers.** `48000.0` is refused.
- **The two commands have different exit codes for invalid values**: 2 from the script, 1 from the advisor's own command. [See below](#invalid-input-exit-status-2).

More: [limitations in the reference](../sample-rate-advisor.md#limitations).

## Use the script

You need Python 3.13 or newer and a checkout. Run every command from its root.

```sh
python3 examples/sample-rate/audit_clock_chain.py                          # the default preset
python3 examples/sample-rate/audit_clock_chain.py --list-presets
python3 examples/sample-rate/audit_clock_chain.py --preset airplay-44k1-to-48k-resample
python3 examples/sample-rate/audit_clock_chain.py --preset airplay-44k1-to-48k-resample --dac-rate 44100 --json
python3 examples/sample-rate/audit_clock_chain.py --help
```

### Presets

| Preset | What it is | Verdict |
|---|---|---|
| `usb-dac-48k-clean` | The default. 48 kHz from a streamer on the same computer into a 24-bit USB DAC | `PASS` |
| `airplay-44k1-to-48k-resample` | 44.1 kHz from AirPlay or Spotify Connect into a DAC at 48 kHz | `WARN`; `PASS` with `--dac-rate 44100` |
| `unsynced-dual-clock-fail` | **What not to do:** Toslink with a clock of its own, rate adjust off | `FAIL`; `PASS` with `--current-rate-adjust on` |
| `hires-96k-camilladsp-budget` | 96 kHz through a loopback into 8 channels of 32 bits | `PASS`; `FAIL` with `--usb-mode uac1` |
| `legacy-16bit-no-dither` | 24-bit music into a 16-bit DAC without dither | `WARN`; `PASS` with `--dither yes` |

### Your own values

Start from the closest preset and replace **every** value that differs. What you do not give stays that of the preset. The output marks yours with `(given)`.

| Option | Value |
|---|---|
| `--source-rate HZ` | Rate of the music, 8000 to 768000 |
| `--stage-rate HZ` | Rate of a stage before CamillaDSP. Up to 8 times, in order; replaces all stages |
| `--processing-rate HZ` | `samplerate` of CamillaDSP. Without it, the DAC rate |
| `--dac-rate HZ` | Rate of the DAC |
| `--quality` | `fast`, `balanced` or `accurate` |
| `--capture-type` | `loopback`, `streamer`, `pipe`, `file`, `spdif`, `toslink`, `aes`, `adc`, `hdmi`, `usb_capture` or `usb_gadget` |
| `--same-device`, `--no-same-device` | If the input is on the interface that also plays |
| `--clock-relation` | `auto`, `shared` or `independent` |
| `--current-rate-adjust` | `on` or `off`: what is set in CamillaDSP **now** |
| `--base-chunksize N` | Chunk size at 48 kHz, 64 to 8192 |
| `--usb-mode` | `auto`, `uac1`, `uac2` or `none` |
| `--playback-channels N`, `--capture-channels N` | Channels on this USB connection: 1 to 64, and 0 to 64 |
| `--playback-format`, `--capture-format` | `S16_LE`, `S24_3_LE`, `S24_4_LE`, `S32_LE` or `F32_LE` |
| `--source-format` | The same, or `F64_LE` |
| `--internal-format` | `F64_LE`, or `F32_LE` for a 32-bit build of CamillaDSP |
| `--processed` | `yes` or `no`: if the DSP changes the samples |
| `--dither` | `yes` or `no`: if the DSP already adds dither |
| `--digital-volume-db DB` | -150 to 0. Write `--digital-volume-db=-20` |

Also `--preset NAME`, `--spec FILE.json` for a file instead of a preset, `--list-presets`, `--print-spec`, `--json` and `--help`.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. Read every warning. Also `--help`, `--list-presets` and `--print-spec` |
| 1 | `FAIL` |
| 2 | An option, a value or a file is invalid. One line on standard error that starts with `error:` |

The script also calls the five functions of the advisor directly and compares them with the audit. `[AGREES]` means the same report. A `[DIFFERS]`
makes the result a `FAIL`. This finds a fault in the program. It is no second opinion on your chain.

## Examples

All output on this page is from real runs. `[...]` on a line of its own marks sections that are left out here. Where a command ends in `grep` or `sed`, that is what shortens the
output, and `${PIPESTATUS[0]}` is the exit status of the script and not of the filter.

### List the presets

```sh
python3 examples/sample-rate/audit_clock_chain.py --list-presets; echo "exit status $?"
```

```text
usb-dac-48k-clean             PASS  48 kHz streamer into a 24-bit USB DAC at 48 kHz, one clock (default)
airplay-44k1-to-48k-resample  WARN  44.1 kHz AirPlay or Spotify Connect receiver into a DAC at 48 kHz
unsynced-dual-clock-fail      FAIL  BROKEN example: Toslink input with its own clock, and rate adjust is off
hires-96k-camilladsp-budget   PASS  96 kHz through an ALSA loopback into 8 channels of an active crossover
legacy-16bit-no-dither        WARN  24-bit music into an older 16-bit USB DAC without dither
exit status 0
```

### One clock, no resampler: PASS

The whole output, once:

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset usb-dac-48k-clean; echo "exit status $?"
```

```text
Clock Chain Audit: usb-dac-48k-clean
48 kHz streamer into a 24-bit USB DAC at 48 kHz, one clock
Status: PASS

Inputs:
  source_rate_hz:              48000
  dac_rate_hz:                 48000
  quality:                     balanced
  capture_type:                streamer
  current_enable_rate_adjust:  no
  base_chunksize:              1024
  usb_mode:                    auto
  playback_channels:           2
  capture_channels:            0
  source_format:               S24_3_LE
  internal_format:             F64_LE
  playback_format:             S24_3_LE
  processed:                   yes
  dither:                      no
  digital_volume_db:           0

Conversions:
  Step                            From           To  Ratio         Kind
  source > processing         48000 Hz     48000 Hz  1/1           exact
  processing > dac            48000 Hz     48000 Hz  1/1           exact
  Conversions: 0, needed: 0

Clock domains:
  Clocks:                      1
  enable_rate_adjust:          no
  chunksize:                   1024 frames, 21.3 ms
  target_level:                1024 frames, 21.3 ms
  adjust_period:               10 s (no effect)

Resampler:
  Recommended:                 none
  The rates are equal and rate adjust is off, so no resampler is needed.

USB bandwidth: 2.304 Mbit/s (playback 2.304, capture 0)
  > uac1  PASS  27.1 % of 8.5 Mbit/s, packets of 288 of 1023 bytes
    uac2  PASS  0.8 % of 300 Mbit/s, packets of 36 of 3072 bytes
  > is the class that is judged.

Bit depth:
  Playback:                    24 bits, SNR 146.24 dB
  Effective SNR:               146.24 dB, limited by: source
  DSP headroom:                174.58 dB
  Dither needed:               no

Checks:
  [PASS] structure: The spec can be read.
  [PASS] sample_rates: The sample_rates section passes.
  [PASS] clock_domains: The clock_domains section passes.
  [PASS] resampler: The resampler section passes.
  [PASS] usb_bandwidth: The usb_bandwidth section passes.
  [PASS] bit_depth: The bit_depth section passes.

Violations:
  none

Warnings:
  none

Recommendations:
  none

Recommended CamillaDSP settings:
  samplerate:                  48000
  capture_samplerate:          48000
  chunksize:                   1024
  resampler:                   null
  enable_rate_adjust:          false
  target_level:                1024
  adjust_period:               10
  format:                      "S24_3_LE"
  dither:                      null

Cross-checks of the audit with direct calls:
  [AGREES] sample_rates: pass
  [AGREES] clock_domains: pass
  [AGREES] resampler: pass
  [AGREES] usb_bandwidth: pass
  [AGREES] bit_depth: pass
  [AGREES] verdict: pass
  [AGREES] recommended_camilladsp

Safety note: Read-only: nothing was changed. This judges stated values and is no measurement. Turn the amplifier down before you change a sample rate, a format or a buffer: a wrong one can play loud noise. Change one setting at a time and listen for dropouts.
Result: PASS
exit status 0
```

This is the goal: one rate, one clock and no conversion.

### AirPlay or Spotify at 48 kHz: WARN

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset airplay-44k1-to-48k-resample; echo "exit status $?"
```

```text
Clock Chain Audit: airplay-44k1-to-48k-resample
44.1 kHz AirPlay or Spotify Connect receiver into a DAC at 48 kHz
Status: WARN

[...]

Conversions:
  Step                            From           To  Ratio         Kind
  source > processing         44100 Hz     48000 Hz  160/147       non_integer
  processing > dac            48000 Hz     48000 Hz  1/1           exact
  Conversions: 1, needed: 1

Clock domains:
  Clocks:                      1
  enable_rate_adjust:          no
  chunksize:                   1024 frames, 21.3 ms
  target_level:                1024 frames, 21.3 ms
  adjust_period:               10 s (no effect)

Resampler:
  Recommended:                 type AsyncSinc, profile Balanced
  AsyncSinc with the Balanced profile filters out aliases.

[...]

Bit depth:
  Playback:                    24 bits, SNR 146.24 dB
  Effective SNR:               98.08 dB, limited by: source
  DSP headroom:                174.58 dB
  Dither needed:               no

Checks:
  [PASS] structure: The spec can be read.
  [WARN] sample_rates: sample_rates.conversion_ratio: The ratio is no whole number for 44100 to 48000 Hz.
  [PASS] clock_domains: The clock_domains section passes.
  [PASS] resampler: The resampler section passes.
  [PASS] usb_bandwidth: The usb_bandwidth section passes.
  [PASS] bit_depth: The bit_depth section passes.

[...]

Warnings:
  - sample_rates.conversion_ratio: The ratio is no whole number for 44100 to 48000 Hz.

Recommendations:
  - If the DAC supports 44100 Hz or a multiple of it, run it at that rate for this source. Otherwise convert once, with an AsyncSinc resampler of at least the Balanced profile.
  - Rate adjust is off, so the Synchronous resampler would do as well: it is quicker and about as good as the Accurate profile, but it cannot follow a second clock.

Recommended CamillaDSP settings:
  samplerate:                  48000
  capture_samplerate:          44100
  chunksize:                   1024
  resampler:                   {"type": "AsyncSinc", "profile": "Balanced"}
  enable_rate_adjust:          false
  target_level:                1024
  adjust_period:               10
  format:                      "S24_3_LE"
  dither:                      null

[...]

Result: WARN
exit status 0
```

**You can live with this warning.** One conversion is needed, one is done, and the resampler is good. The effective SNR is that of the 16-bit music, not of the DAC.

If the DAC can run at 44.1 kHz, nothing is left to convert:

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset airplay-44k1-to-48k-resample --dac-rate 44100 | grep -E '^  Conversions|samplerate|resampler:  |^Result'; echo "exit status ${PIPESTATUS[0]}"
```

```text
  Conversions: 0, needed: 0
  samplerate:                  44100
  capture_samplerate:          44100
  resampler:                   null
Result: PASS
exit status 0
```

### Toslink into a USB DAC, not synchronized: FAIL

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset unsynced-dual-clock-fail; echo "exit status $?"
```

```text
Clock Chain Audit: unsynced-dual-clock-fail
BROKEN example: Toslink input with its own clock, and rate adjust is off
Status: FAIL

Inputs:
  source_rate_hz:              48000
  dac_rate_hz:                 48000
  quality:                     balanced
  capture_type:                toslink
  same_device:                 no
  current_enable_rate_adjust:  no
  base_chunksize:              1024
  usb_mode:                    auto
  playback_channels:           2
  capture_channels:            0
  source_format:               S24_3_LE
  internal_format:             F64_LE
  playback_format:             S24_3_LE
  processed:                   yes
  dither:                      no
  digital_volume_db:           0

[...]

Clock domains:
  Clocks:                      2
  enable_rate_adjust:          yes
  chunksize:                   1024 frames, 21.3 ms
  target_level:                2048 frames, 42.7 ms
  adjust_period:               5 s

Resampler:
  Recommended:                 type AsyncSinc, profile Balanced
  AsyncSinc with the Balanced profile filters out aliases.

[...]

Checks:
  [PASS] structure: The spec can be read.
  [PASS] sample_rates: The sample_rates section passes.
  [FAIL] clock_domains: clock_domains.clock_domains: toslink and the DAC have two independent clocks and rate adjust is off: the buffer runs empty or full sooner or later, which drops out.
  [PASS] resampler: The resampler section passes.
  [PASS] usb_bandwidth: The usb_bandwidth section passes.
  [PASS] bit_depth: The bit_depth section passes.

Violations:
  - clock_domains.clock_domains: toslink and the DAC have two independent clocks and rate adjust is off: the buffer runs empty or full sooner or later, which drops out.

[...]

Recommendations:
  - Set enable_rate_adjust to true together with an asynchronous resampler, which has to follow the clock.

Recommended CamillaDSP settings:
  samplerate:                  48000
  capture_samplerate:          48000
  chunksize:                   1024
  resampler:                   {"type": "AsyncSinc", "profile": "Balanced"}
  enable_rate_adjust:          true
  target_level:                2048
  adjust_period:               5
  format:                      "S24_3_LE"
  dither:                      null

Cross-checks of the audit with direct calls:
  [AGREES] sample_rates: pass
  [AGREES] clock_domains: fail
  [AGREES] resampler: pass
  [AGREES] usb_bandwidth: pass
  [AGREES] bit_depth: pass
  [AGREES] verdict: fail
  [AGREES] recommended_camilladsp

[...]

Result: FAIL
exit status 1
```

The rates are equal, and it fails all the same: **the same number is not the same clock.** `Clock domains` shows what the settings should be, and not what you have now.

### The same chain with rate adjust: PASS

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset unsynced-dual-clock-fail --current-rate-adjust on; echo "exit status $?"
```

```text
Clock Chain Audit: unsynced-dual-clock-fail
BROKEN example: Toslink input with its own clock, and rate adjust is off
Status: PASS

Inputs:
  source_rate_hz:              48000
  dac_rate_hz:                 48000
  quality:                     balanced
  capture_type:                toslink
  same_device:                 no
  current_enable_rate_adjust:  yes   (given)
  base_chunksize:              1024
  usb_mode:                    auto
  playback_channels:           2
  capture_channels:            0
  source_format:               S24_3_LE
  internal_format:             F64_LE
  playback_format:             S24_3_LE
  processed:                   yes
  dither:                      no
  digital_volume_db:           0

[...]

Clock domains:
  Clocks:                      2
  enable_rate_adjust:          yes
  chunksize:                   1024 frames, 21.3 ms
  target_level:                2048 frames, 42.7 ms
  adjust_period:               5 s

Resampler:
  Recommended:                 type AsyncSinc, profile Balanced
  AsyncSinc with the Balanced profile filters out aliases.

[...]

Checks:
  [PASS] structure: The spec can be read.
  [PASS] sample_rates: The sample_rates section passes.
  [PASS] clock_domains: The clock_domains section passes.
  [PASS] resampler: The resampler section passes.
  [PASS] usb_bandwidth: The usb_bandwidth section passes.
  [PASS] bit_depth: The bit_depth section passes.

Violations:
  none

Warnings:
  none

Recommendations:
  - Set enable_rate_adjust to true together with an asynchronous resampler, which has to follow the clock.

Recommended CamillaDSP settings:
  samplerate:                  48000
  capture_samplerate:          48000
  chunksize:                   1024
  resampler:                   {"type": "AsyncSinc", "profile": "Balanced"}
  enable_rate_adjust:          true
  target_level:                2048
  adjust_period:               5
  format:                      "S24_3_LE"
  dither:                      null

[...]

Result: PASS
exit status 0
```

The first lines still describe the preset. `(given)` marks your change, and the recommendation stays although rate adjust is on. The option asks only about rate adjust, **not
about the resampler**: look yourself that an asynchronous one is in your configuration.

### 96 kHz and eight channels: PASS

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset hires-96k-camilladsp-budget; echo "exit status $?"
```

```text
Clock Chain Audit: hires-96k-camilladsp-budget
96 kHz through an ALSA loopback into 8 channels of an active crossover
Status: PASS

Inputs:
  source_rate_hz:              96000
  dac_rate_hz:                 96000
  quality:                     accurate
  capture_type:                loopback
  clock_relation:              independent
  current_enable_rate_adjust:  yes
  base_chunksize:              1024
  usb_mode:                    uac2
  playback_channels:           8
  capture_channels:            0
  source_format:               S24_3_LE
  internal_format:             F64_LE
  playback_format:             S32_LE
  processed:                   yes
  dither:                      no
  digital_volume_db:           -10

[...]

Clock domains:
  Clocks:                      2
  enable_rate_adjust:          yes
  chunksize:                   2048 frames, 21.3 ms
  target_level:                4096 frames, 42.7 ms
  adjust_period:               5 s

Resampler:
  Recommended:                 none
  The rates are equal and rate adjust tunes the clock of the capture device, so no resampler is needed.

USB bandwidth: 24.576 Mbit/s (playback 24.576, capture 0)
    uac1  FAIL  289.1 % of 8.5 Mbit/s, packets of 3072 of 1023 bytes
  > uac2  PASS  8.2 % of 300 Mbit/s, packets of 384 of 3072 bytes
  > is the class that is judged.

Bit depth:
  Playback:                    32 bits, SNR 194.40 dB
  Effective SNR:               146.24 dB, limited by: source
  DSP headroom:                126.42 dB
  Dither needed:               no

Checks:
  [PASS] structure: The spec can be read.
  [PASS] sample_rates: The sample_rates section passes.
  [PASS] clock_domains: The clock_domains section passes.
  [PASS] resampler: The resampler section passes.
  [PASS] usb_bandwidth: The usb_bandwidth section passes.
  [PASS] bit_depth: The bit_depth section passes.

[...]

Recommendations:
  - Set enable_rate_adjust to true.

Recommended CamillaDSP settings:
  samplerate:                  96000
  capture_samplerate:          96000
  chunksize:                   2048
  resampler:                   null
  enable_rate_adjust:          true
  target_level:                4096
  adjust_period:               5
  format:                      "S32_LE"
  dither:                      null

[...]

Result: PASS
exit status 0
```

Two clocks and still no resampler, because CamillaDSP tunes the loopback. On a Class 1 connection it does not fit, and there are no settings:

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset hires-96k-camilladsp-budget --usb-mode uac1 | sed -n '/^Violations/,/^Cross-checks/p'; echo "exit status ${PIPESTATUS[0]}"
```

```text
Violations:
  - usb_bandwidth.usb_bandwidth: 24.576 Mbit/s take 289.129412 % of the 8.5 Mbit/s that uac1 can use, and packets of 3072 of 1023 bytes: that does not fit.

Warnings:
  none

Recommendations:
  - Use fewer channels, a lower sample rate or a smaller format such as S24_3_LE, or an interface with USB Audio Class 2 on a High Speed port.
  - Set enable_rate_adjust to true.

Recommended CamillaDSP settings:
  none, because the USB connection cannot carry this format

Cross-checks of the audit with direct calls:
exit status 1
```

### 16 bits without dither: WARN

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset legacy-16bit-no-dither; echo "exit status $?"
```

```text
Clock Chain Audit: legacy-16bit-no-dither
24-bit music into an older 16-bit USB DAC without dither
Status: WARN

Inputs:
  source_rate_hz:              48000
  dac_rate_hz:                 48000
  quality:                     balanced
  capture_type:                streamer
  current_enable_rate_adjust:  no
  base_chunksize:              1024
  usb_mode:                    uac1
  playback_channels:           2
  capture_channels:            0
  source_format:               S24_3_LE
  internal_format:             F64_LE
  playback_format:             S16_LE
  processed:                   yes
  dither:                      no
  digital_volume_db:           -6

[...]

Bit depth:
  Playback:                    16 bits, SNR 98.08 dB
  Effective SNR:               92.08 dB, limited by: playback
  DSP headroom:                222.74 dB
  Dither needed:               yes

Checks:
  [PASS] structure: The spec can be read.
  [PASS] sample_rates: The sample_rates section passes.
  [PASS] clock_domains: The clock_domains section passes.
  [PASS] resampler: The resampler section passes.
  [PASS] usb_bandwidth: The usb_bandwidth section passes.
  [WARN] bit_depth: bit_depth.dither: More than 16 bits are cut to 16 without dither, which distorts quiet passages.

[...]

Warnings:
  - bit_depth.dither: More than 16 bits are cut to 16 without dither, which distorts quiet passages.

Recommendations:
  - Add a Dither filter of 16 bits at the very end of the pipeline of each channel, or play in a 24-bit format.

Recommended CamillaDSP settings:
  samplerate:                  48000
  capture_samplerate:          48000
  chunksize:                   1024
  resampler:                   null
  enable_rate_adjust:          false
  target_level:                1024
  adjust_period:               10
  format:                      "S16_LE"
  dither:                      {"type": "Flat", "bits": 16, "amplitude": 2.0}

[...]

Result: WARN
exit status 0
```

With `--dither yes` it passes. With `--dither yes --digital-volume-db=-20` it warns again: dither does not bring back the range that the volume has taken.

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset legacy-16bit-no-dither --dither yes | grep -E 'Effective|^  \[WARN|^Result'
python3 examples/sample-rate/audit_clock_chain.py --preset legacy-16bit-no-dither --dither yes --digital-volume-db=-20 | grep -E 'Effective|^  \[WARN|^Result'
```

```text
  Effective SNR:               92.08 dB, limited by: playback
Result: PASS
  Effective SNR:               78.08 dB, limited by: playback
  [WARN] bit_depth: bit_depth.effective_snr: The effective SNR is 78.08 dB, limited by the playback format with 20 dB of digital attenuation; at least 90 dB is recommended.
Result: WARN
```

### JSON

`--json` prints one object: the spec, the whole report under `audit`, and `cross_checks`. Here a filter picks a few fields:

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset unsynced-dual-clock-fail --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
short = {name: result[name] for name in ("preset", "applied", "status", "exit_code")}
short["violations"] = result["audit"]["violations"]
short["recommended_camilladsp"] = result["audit"]["recommended_camilladsp"]
print(json.dumps(short, indent=2))'; echo "exit status ${PIPESTATUS[0]}"
```

```text
{
  "preset": "unsynced-dual-clock-fail",
  "applied": false,
  "status": "FAIL",
  "exit_code": 1,
  "violations": [
    "clock_domains.clock_domains: toslink and the DAC have two independent clocks and rate adjust is off: the buffer runs empty or full sooner or later, which drops out."
  ],
  "recommended_camilladsp": {
    "samplerate": 48000,
    "capture_samplerate": 48000,
    "chunksize": 1024,
    "resampler": {
      "type": "AsyncSinc",
      "profile": "Balanced"
    },
    "enable_rate_adjust": true,
    "target_level": 2048,
    "adjust_period": 5,
    "format": "S24_3_LE",
    "dither": null
  }
}
exit status 1
```

### Hand the spec to the advisor

`--print-spec` prints only the spec, without a verdict. The advisor's own command reads it and always prints JSON. The first lines of the report:

```sh
python3 examples/sample-rate/audit_clock_chain.py --preset airplay-44k1-to-48k-resample --print-spec | python3 -m garage_audio.sample_rate_advisor | head -n 23; s=("${PIPESTATUS[@]}"); echo "[...]"; echo "exit status ${s[0]} and ${s[1]}"
```

```text
{
  "schema_version": 1,
  "kind": "sample_rate_audit",
  "applied": false,
  "live_sound_changed": false,
  "ok": true,
  "status": "warn",
  "verdict": "warn",
  "recommended_camilladsp": {
    "samplerate": 48000,
    "capture_samplerate": 44100,
    "chunksize": 1024,
    "resampler": {
      "type": "AsyncSinc",
      "profile": "Balanced"
    },
    "enable_rate_adjust": false,
    "target_level": 1024,
    "adjust_period": 10,
    "format": "S24_3_LE",
    "dither": null
  },
  "bandwidth": {
[...]
exit status 0 and 0
```

You can also save the spec, edit it, and give it to the script with `--spec`.

### Invalid input: exit status 2

One line, and no result:

```sh
python3 examples/sample-rate/audit_clock_chain.py --dac-rate 1000; echo "exit status $?"
```

```text
error: --dac-rate: must be a whole number from 8000 to 768000
exit status 2
```

```sh
python3 examples/sample-rate/audit_clock_chain.py --digital-volume-db 3; echo "exit status $?"
```

```text
error: --digital-volume-db: must be a number from -150 to 0 dB
exit status 2
```

The same kind of mistake in the advisor's own command, here a rate that is no whole number, is a report with the verdict `fail` and **exit status 1**:

```sh
echo '{"source_rate_hz": 48000.0, "dac_rate_hz": 48000, "capture_type": "streamer", "source_format": "S16_LE", "playback_format": "S24_3_LE"}' |
  python3 -m garage_audio.sample_rate_advisor | grep -E '"verdict": "fail"|refused' | head -n 2; echo "exit status ${PIPESTATUS[1]}"
```

```text
  "verdict": "fail",
      "message": "sample_rates: the section is refused: spec.source_rate_hz: must be a whole number from 8000 to 768000"
exit status 1
```

So in a script of your own, do not take a 1 from this command for a bad chain without reading the message.

## From Python

`audit_sample_rate_chain` takes one flat dict, judges everything and never raises. Run this from the root of the checkout too. A USB turntable into a separate USB DAC, as it is and with
the repairs:

```sh
python3 - <<'PY'
from garage_audio import sample_rate_advisor as advisor

chain = {'source_rate_hz': 48000, 'dac_rate_hz': 48000, 'capture_type': 'usb_capture', 'source_format': 'S16_LE',
         'playback_format': 'S24_3_LE', 'current_enable_rate_adjust': False}
for name, changes in (('as it is', {}), ('rate adjust', {'current_enable_rate_adjust': True}),
                      ('one interface', {'same_device': True})):
    report = advisor.audit_sample_rate_chain({**chain, **changes})
    settings = report['recommended_camilladsp']
    print(f"{name:<14}{report['verdict']:<5} rate adjust {settings['enable_rate_adjust']}, target {settings['target_level']},",
          settings['resampler'])

try:
    advisor.plan_clock_domains({'capture_type': 'adc', 'dac_rate_hz': 48000, 'same_device': True,
                                'clock_relation': 'independent'})
except advisor.SampleRateAdvisorError as error:
    print('refused:', error.code, '-', error)
PY
```

```text
as it is      fail  rate adjust True, target 2048, {'type': 'AsyncSinc', 'profile': 'Balanced'}
rate adjust   pass  rate adjust True, target 2048, {'type': 'AsyncSinc', 'profile': 'Balanced'}
one interface pass  rate adjust False, target 1024, None
refused: invalid_argument - spec.clock_relation: independent contradicts same_device
```

A bad chain is a result with the verdict `fail`, not an exception. The single functions raise `SampleRateAdvisorError` for values that cannot be used; the audit reports them as a
failed check. More in the [reference](../sample-rate-advisor.md#functions).

## Safety and limitations

### Before you change a rate, a format or a buffer

- [ ] Keep a copy of the configuration that works.
- [ ] Turn the amplifier down, or off. With an active crossover, make sure that the tweeters are [protected](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters).
- [ ] Make FIR files and raw coefficients again for the new rate.
- [ ] Check the file with `camilladsp --check <file>` and the [DSP linter](../dsp-linter.md).
- [ ] Change **one** setting, start quietly, and check that every channel still goes to the right speaker.
- [ ] Listen for longer than the old interval between two clicks. An hour without one says more than five minutes.

### Do not

- **Do not play a compressed bit stream as PCM.** Set the TV or player to PCM: Dolby or DTS over Toslink is loud noise to CamillaDSP.
- **Do not raise the amplifier gain to make up for digital attenuation** without checking the levels first.
- **Do not hide drift behind a huge buffer.** It comes back, with lip-sync trouble on top.

What the verdict leaves out is under [What the advisor does not know](#what-the-advisor-does-not-know).

## Run the tests

```sh
python3 -m unittest examples/sample-rate/test_clock_chain.py -v
```

## Where next

- [Sample rate advisor](../sample-rate-advisor.md): all fields, formulas and limits
- [Lip-sync, live monitoring and codec latency](av-lipsync-and-codec-latency.md): what the buffers cost in delay
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): the levels behind the DAC
- [Network audio and Wi-Fi tuning](network-audio-and-wifi-tuning.md): dropouts that are not the clock
- [Zone sync planner](../zone-sync.md): offsets between rooms
- [Turntable, tape deck or mixer](analog-and-vinyl-setup.md): analog sources and their converter
- [Hardware buying guide](hardware-buying-guide.md#usb-dac-or-audio-interface): what to look for in an interface
