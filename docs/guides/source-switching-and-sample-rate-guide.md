# Source switching and sample-rate guide

Spotify plays from the phone, then somebody turns on the garage TV, then a friend wants to connect a DJ phone over Bluetooth. Each change can end in one of
four ways: it works, it is silent, it clicks, or it blasts the shop. This guide shows how to put several sources through one CamillaDSP into one
multichannel USB DAC so that it works every time. A small script checks the numbers of your chain first.

> **The one rule: bring every source to one rate and one loudness before you switch.** The rate decides whether you hear anything. The loudness decides
> whether you regret it.

> **Turn the amplifier down before you change a sample rate, a buffer, a route or a trim**, and raise it slowly afterwards.

> **Status:** the presets of the script are **illustrative values** and not measurements. The script judges what you type in. It plays, measures and applies
> nothing.

| You want to | Go to |
|---|---|
| Hear something: the receiver is visible, but silent | [Visible in Spotify Connect or AirPlay, no sound](#visible-in-spotify-connect-or-airplay-no-sound) |
| Get a first answer from the script | [Quick start](#quick-start) |
| Connect several sources to one DSP | [Two ways to switch](#two-ways-to-switch) |
| Know why 44.1 kHz and 48 kHz matter | [One DAC clock, several rates](#one-dac-clock-several-rates) |
| Stop clicks from the TV input | [Two clocks: the optical input](#two-clocks-the-optical-input) |
| Choose chunks and periods | [Buffers, xruns and lip-sync](#buffers-xruns-and-lip-sync) |
| Stop the shop from being blasted | [Cut-only trims](#cut-only-trims) |
| See all presets, options and JSON | [The ten presets](#the-ten-presets), [Your own chain](#your-own-chain), [JSON for scripts](#json-for-scripts) |
| Know what a `PASS` does not tell you | [Verifier Limits](#verifier-limits) |

| File | What it is |
|---|---|
| [`verify_source_chain.py`](../../examples/source-switching/verify_source_chain.py) | The verifier. Standard library only, read-only, no network |
| [`test_source_chain.py`](../../examples/source-switching/test_source_chain.py) | Its tests |

## The short version

1. **Pick one DAC rate and leave it there.** 48 kHz suits a mix of TV and music.
2. **Convert 44.1 kHz once**, with `AsyncSinc` and the profile `Balanced`. With the resampler disabled, a different rate is a failure, not a small loss.
3. **`capture_samplerate` is the rate that arrives. `samplerate` is the rate of the DAC.** Mixing them up gives silence or the wrong pitch.
4. **An optical input has its own clock.** Turn on rate adjust and keep an asynchronous resampler, also at 48 to 48 kHz.
5. **Start with 1024 frames for music and 512 for TV**, and three playback periods.
6. **The quietest source sets the level.** Cut the others down to it. No trim is ever above 0.0 dB.
7. **The limiter is a safety net**, from -12.0 to -0.1 dBFS. It does not match loudness.
8. **"Visible" only means that the network works.** It says nothing about the sound path.

## Who plays in this garage

```text
 Spotify Connect  44.1 kHz --+
 AirPlay          44.1 kHz --+--> [ one input ] --> CamillaDSP --> multichannel USB DAC --> amplifiers
 Music Assistant    48 kHz --+     rate, trim       resampler,     one clock, 48 kHz        outputs 1, 2, ...
 TV, optical        48 kHz --+                      crossover,
 Bluetooth, line-in 48 kHz --+                      limiter last
```

These are the typical values that the verifier uses for each `--source`. They are **illustrative**: your phone, TV and player can differ, so look them up.

| `--source` | Rate | Loudness | Clock | Typical trouble when you switch to it |
|---|---|---|---|---|
| `spotify` | 44100 Hz | -14 LUFS | Paced by the DAC | The input still expects 48 kHz |
| `airplay` | 44100 Hz | -16 LUFS | Paced by the DAC | The same, and it is late for video |
| `music_assistant` | 48000 Hz | -14 LUFS | Paced by the DAC | The player converts without telling you |
| `optical` | 48000 Hz | -23 LUFS | Its own | Clicks every few minutes; everything else is far louder |
| `line_in` | 48000 Hz | -18 LUFS | Its own, unless it is on the same interface as the outputs | Hum, or a second clock that nobody thought of |
| `bluetooth` | 48000 Hz | -8 LUFS | Its own | Much too loud, and too late for video |

**Music Assistant is a player and a switch in one.** It can play your library, and with its plugins also be the Spotify Connect receiver. What counts for
CamillaDSP is the rate that comes *out* of it, not the rate of the song.

> **If you use the Garage Audio stack**, most of the rate work is done. The device worker builds its own CamillaDSP configuration with a 48 kHz input, an
> `AsyncSinc`/`Balanced` resampler and rate adjust, and does not read the settings on this page. Spotify Connect through Music Assistant is the path that
> has been used. [The stack includes no AirPlay receiver](architecture-and-safety.md#the-stack), and `optical`, `bluetooth` and `line_in` in the
> [routing rules](../source-routing.md#sources) are labels, not inputs that you get. The settings here are for a CamillaDSP that you run yourself.

### Real evenings

| You are doing this | What has to be right | Start with |
|---|---|---|
| Workday playlist from Spotify, one DAC at 48 kHz | One conversion | `spotify-connect-44k1-to-48k-asyncsinc` |
| Library in Music Assistant, already at 48 kHz | Nothing converts | `music-assistant-48k-native` |
| Match on the TV, AirPlay in the breaks | Two rates, a second clock, a 7 dB difference | `airplay-tv-optical-switching` |
| Party, and a DJ phone comes along | A trim **before** the phone connects | `bluetooth-hot-dj-input-trim` |
| Karaoke with a microphone | Short buffers | `tv-karaoke-high-latency` |

## Two ways to switch

One CamillaDSP process captures from **one** device. It does not choose between inputs. Something else has to do that.

**A. Mix in front, at one rate.** A sound server or a player such as Music Assistant takes all sources, converts them to 48 kHz and hands one stream to
CamillaDSP. The capture rate never changes, so switching cannot stop the DSP. The trims go in front, one for each source. Two sources can also play at
once, and then they add up: stop the first one. The conversion now happens in the server, so check how good it is, and that it happens only once
([hidden converters](sample-rate-and-clock-sync-guide.md#find-the-hidden-converters)).

**B. One configuration for each source.** Each has its own capture device, `capture_samplerate` and trim, and switching loads another file. The music stays
untouched until CamillaDSP, but there is a short gap, and something has to load the right file. If nothing does, you get silence.

**A is easier to live with** if people switch often. Take B for a few fixed sources, such as a TV and one streamer. In both cases:

1. Stop or pause the old source.
2. With B, load the configuration of the new source.
3. Start the new source at a low volume in its app.
4. Bring it up slowly.

**Check every configuration that you load** with the [DSP linter](../dsp-linter.md). With B, a limiter that is missing from one of four files is missing on
one evening out of four.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. Every output below is what the command prints, without changes. Where only a
part is of interest, `sed` or `grep` in the command cuts it out.

```sh
python3 examples/source-switching/verify_source_chain.py; echo "exit status: $?"
```

```text
Source chain

Preset: spotify-connect-44k1-to-48k-asyncsinc
  Spotify Connect at 44.1 kHz into a DAC at 48 kHz, resampled once by CamillaDSP.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

1. Sample rate and resampling: PASS
  spotify           source 44100 Hz, capture 44100 Hz, DAC 48000 Hz; recommended resampler:
                    AsyncSinc/Balanced
  Resampler         AsyncSinc/Balanced, rate adjust off

2. Buffer latency and xrun margin: PASS
  Capture buffer       46.44 ms  (2 periods of 1024 frames)
  CamillaDSP           42.67 ms  (2 chunks of 1024 frames)
  Resampler             2.18 ms  (estimate)
  Target level          0.00 ms  (above the playback buffer)
  Playback buffer      64.00 ms  (3 periods of 1024 frames)
  Total               155.28 ms  (use case music)
  Xrun margin          42.67 ms

3. Source loudness and limiter headroom: PASS
  Limits            reference -14 LUFS, limiter -1 dBFS, play cap 240 of at most 240 min
  spotify           -14.0 LUFS, trim 0.0 dB, so -14.0 LUFS and 13.0 dB below the limiter

4. Output routing and "no sound": PASS
  Channel map       1:1, 2:2 (input:output), 2 inputs, 8 outputs, loudspeakers on 1,2
  State             sink camilladsp, CamillaDSP running, muted no, source peak -12 dBFS
  Sound expected    yes
  "I see Garage Speakers, but hear no sound", in this order:
    1. [ok]        Does the receiver play into the input of CamillaDSP and not into another device?
                   Garage Speakers can be visible either way.
    2. [ok]        Is there a level at the input? Unpause, and turn up the volume in the app.
    3. [ok]        Does CamillaDSP run, and does it move audio?
    4. [ok]        Do source, capture_samplerate and DAC agree? A device that is held at another
                   rate does not open.
    5. [ok]        Does the mixer send the music to the outputs with the amplifier?
    6. [ok]        Is the ALSA mixer control of the DAC unmuted and above zero?

Findings:
  [PASS] RESAMPLER_OK: spotify: 44100 to 48000 Hz with AsyncSinc/Balanced (not a whole-number
    ratio).
  [PASS] XRUN_MARGIN_OK: A chunk may come 42.67 ms late before an xrun.
  [PASS] LATENCY_OK: The pipeline takes 155.28 ms, within the 500 ms for music.
  [PASS] SOURCE_LEVEL_OK: spotify: -14.0 LUFS after a trim of 0.0 dB, 13.0 dB below the limiter
    ceiling.
  [PASS] LIMITER_AND_PLAY_CAP_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS, and 240
    min is within the play cap of 240 min.
  [PASS] CHANNEL_MAP_OK: The mapping 1:1, 2:2 reaches every loudspeaker output.
  [PASS] SIGNAL_PATH_OK: The path from the receiver through CamillaDSP to the loudspeakers is
    complete.

Recommended input trim (cut-only, not applied):
  spotify              0.0 dB

Read-only: nothing was changed. Turn the amplifier down before you change a sample rate, a buffer or
a route, and raise it slowly afterwards.

STATUS: PASS
exit status: 0
```

The report has four checks, then all findings with a repair after `->`, then a trim for each source.

| Status | Meaning | Exit status |
|---|---|---|
| `PASS` | Nothing to complain about in what you stated | 0 |
| `WARN` | It plays, but something is weak, too loud or needless | **0** |
| `FAIL` | Silence, dropouts or a delay that cannot be used | 1 |
| None, one line `error:` | Invalid input; nothing was judged | 2 |

The worst finding decides. **A `WARN` exits with 0**, so a script that has to notice it must read `status` in the [JSON](#json-for-scripts).

## One DAC clock, several rates

Spotify Connect and classic AirPlay deliver 44100 samples per second. A DAC that runs at 48 kHz takes 48000. Somebody has to make 160 samples out of every
147, or the music plays about 9 % too fast and 1.5 semitones too high, or does not play at all.

Two settings of CamillaDSP say who does it:

| Setting | What it is | Spotify into a 48 kHz DAC |
|---|---|---|
| `samplerate` | The rate of the pipeline, all filters and the DAC | 48000 |
| `capture_samplerate` | The rate at which the input is opened. If it is left out, it is `samplerate` | **44100** |
| `resampler` | What converts between the two. `null` or left out means disabled | `AsyncSinc`, `Balanced` |

```yaml
devices:
  samplerate: 48000
  capture_samplerate: 44100
  chunksize: 1024
  enable_rate_adjust: false
  resampler:
    type: AsyncSinc
    profile: Balanced
```

This is only a part of a configuration: `capture`, `playback`, filters, mixer and pipeline are missing.

**CamillaDSP does not adapt to a new source.** `capture_samplerate` is a fixed number in the file. If it says 48000 and Spotify arrives with 44100, the
input does not open, or plays at the wrong speed. That is this chain:

```sh
python3 examples/source-switching/verify_source_chain.py --capture-rate-hz 48000 | sed -n '/CAPTURE_RATE_MISMATCH/,/->/p;/^STATUS/p'
```

```text
  [FAIL] CAPTURE_RATE_MISMATCH: spotify delivers 44100 Hz, but CamillaDSP opens its input at 48000
    Hz: the input stays closed, or the pitch is wrong.
    -> Set capture_samplerate to 44100.
STATUS: FAIL
```

CamillaDSP can at least stop by itself when the measured rate changes: set `stop_on_rate_change: true`. It is off by default, and stopping is all it does.
Something still has to load the right configuration.

### Which resampler

| Resampler | Use it for | Verdict for 44.1 to 48 kHz |
|---|---|---|
| `AsyncSinc`, `Balanced` | **The default**, and for following a second clock | `PASS` |
| `AsyncSinc`, `Accurate` | The same with more processor work | `PASS` |
| `AsyncSinc`, `Fast` | A weak computer, whole-number ratios | `WARN`: the least exact, and a little less treble |
| `AsyncPoly` | Very light, but without an anti-aliasing filter | `WARN` |
| Disabled | Equal rates **and** one clock | `FAIL` |

```sh
for r in Fast Balanced Accurate; do python3 examples/source-switching/verify_source_chain.py --resampler AsyncSinc/$r | grep -E '^  Resampler  |^STATUS'; done
```

```text
  Resampler         AsyncSinc/Fast, rate adjust off
  Resampler             1.45 ms  (estimate)
STATUS: WARN
  Resampler         AsyncSinc/Balanced, rate adjust off
  Resampler             2.18 ms  (estimate)
STATUS: PASS
  Resampler         AsyncSinc/Accurate, rate adjust off
  Resampler             2.90 ms  (estimate)
STATUS: PASS
```

The delay of the resampler is no reason to choose: it is 1 to 3 ms, and an estimate. `AsyncSinc` without a profile counts as `Balanced` in the verifier. In a
CamillaDSP file, write the profile out. CamillaDSP also has `VeryFast` and the type `Synchronous`, which the verifier does not know.

The [sample rate and clock sync guide](sample-rate-and-clock-sync-guide.md#resample-once-and-well) has the details, and says when 44.1 or 96 kHz is the
better choice for the DAC.

### Disabled resampler: FAIL

"Bit-perfect, so I switched the resampler off" works only while all rates are equal. AirPlay into a DAC at 48 kHz:

```sh
python3 examples/source-switching/verify_source_chain.py --preset resample-disabled-rate-mismatch; echo "exit status: $?"
```

```text
Source chain

Preset: resample-disabled-rate-mismatch
  AirPlay at 44.1 kHz into a DAC at 48 kHz with the resampler switched off.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

1. Sample rate and resampling: FAIL
  airplay           source 44100 Hz, capture 44100 Hz, DAC 48000 Hz; recommended resampler:
                    AsyncSinc/Balanced
  Resampler         disabled, rate adjust off

2. Buffer latency and xrun margin: PASS
  Capture buffer       46.44 ms  (2 periods of 1024 frames)
  CamillaDSP           42.67 ms  (2 chunks of 1024 frames)
  Resampler             0.00 ms  (estimate)
  Target level          0.00 ms  (above the playback buffer)
  Playback buffer      64.00 ms  (3 periods of 1024 frames)
  Total               153.11 ms  (use case music)
  Xrun margin          42.67 ms

3. Source loudness and limiter headroom: PASS
  Limits            reference -16 LUFS, limiter -1 dBFS, play cap 240 of at most 240 min
  airplay           -16.0 LUFS, trim 0.0 dB, so -16.0 LUFS and 15.0 dB below the limiter

4. Output routing and "no sound": PASS
  Channel map       1:1, 2:2 (input:output), 2 inputs, 8 outputs, loudspeakers on 1,2
  State             sink camilladsp, CamillaDSP running, muted no, source peak -14 dBFS
  Sound expected    no
  "I see Garage Speakers, but hear no sound", in this order:
    1. [ok]        Does the receiver play into the input of CamillaDSP and not into another device?
                   Garage Speakers can be visible either way.
    2. [ok]        Is there a level at the input? Unpause, and turn up the volume in the app.
    3. [ok]        Does CamillaDSP run, and does it move audio?
    4. [PROBLEM]   Do source, capture_samplerate and DAC agree? A device that is held at another
                   rate does not open.
    5. [ok]        Does the mixer send the music to the outputs with the amplifier?
    6. [ok]        Is the ALSA mixer control of the DAC unmuted and above zero?

Findings:
  [FAIL] RATE_MISMATCH_NO_RESAMPLER: airplay delivers 44100 Hz, the DAC runs at 48000 Hz and the
    resampler is disabled: the device refuses to open, or the pitch is wrong.
    -> Set capture_samplerate 44100 with the resampler AsyncSinc/Balanced, or run the DAC at 44100
       Hz. If another program converts before CamillaDSP, give its output rate as --source-rate-hz.
  [PASS] XRUN_MARGIN_OK: A chunk may come 42.67 ms late before an xrun.
  [PASS] LATENCY_OK: The pipeline takes 153.11 ms, within the 500 ms for music.
  [PASS] SOURCE_LEVEL_OK: airplay: -16.0 LUFS after a trim of 0.0 dB, 15.0 dB below the limiter
    ceiling.
  [PASS] LIMITER_AND_PLAY_CAP_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS, and 240
    min is within the play cap of 240 min.
  [PASS] CHANNEL_MAP_OK: The mapping 1:1, 2:2 reaches every loudspeaker output.

Recommended input trim (cut-only, not applied):
  airplay              0.0 dB

Read-only: nothing was changed. Turn the amplifier down before you change a sample rate, a buffer or
a route, and raise it slowly afterwards.

STATUS: FAIL
exit status: 1
```

"Sound expected: no" and the one `[PROBLEM]` line say the same thing: the receiver is connected and has a signal, and it is still silent.

**Repair 1: enable `AsyncSinc`.** An option replaces one value of the preset:

```sh
python3 examples/source-switching/verify_source_chain.py --preset resample-disabled-rate-mismatch --resampler AsyncSinc/Balanced | sed -n '/^Overrides/,/^2/p;/^STATUS/p'
```

```text
Overrides:
  --resampler AsyncSinc/Balanced

1. Sample rate and resampling: PASS
  airplay           source 44100 Hz, capture 44100 Hz, DAC 48000 Hz; recommended resampler:
                    AsyncSinc/Balanced
  Resampler         AsyncSinc/Balanced, rate adjust off

2. Buffer latency and xrun margin: PASS
STATUS: PASS
```

**Repair 2: run the DAC at 44.1 kHz.** Then nothing is converted:

```sh
python3 examples/source-switching/verify_source_chain.py --preset resample-disabled-rate-mismatch --dac-rate-hz 44100 | sed -n '/^Overrides/,/^2/p;/^STATUS/p'
```

```text
Overrides:
  --dac-rate-hz 44100

1. Sample rate and resampling: PASS
  airplay           source 44100 Hz, capture 44100 Hz, DAC 44100 Hz; recommended resampler: none
  Resampler         disabled, rate adjust off

2. Buffer latency and xrun margin: PASS
STATUS: PASS
```

Repair 2 is cleaner for a streaming corner, and wrong as soon as a TV with 48 kHz joins. A new rate also needs new FIR files and new raw biquad coefficients.
With the old ones a crossover moves and can send bass to a tweeter.

### Two clocks: the optical input

48 kHz from the TV and 48 kHz of the DAC are not the same 48 kHz. Each device counts with its own crystal, so the buffer between them slowly fills or runs
empty. You hear a click or a gap at a steady interval. **A larger buffer only makes the interval longer.**

A streamer on the same computer is different: it delivers as fast as the DAC asks, so there is one clock. Optical, Bluetooth and a line input on **another**
interface have their own.

Two settings belong together: `enable_rate_adjust: true` lets CamillaDSP watch its playback buffer, and an asynchronous resampler lets it act on what it
sees. The TV with rate adjust off:

```sh
python3 examples/source-switching/verify_source_chain.py --source optical --rate-adjust no | grep -A3 -E 'CLOCK_DRIFT|^STATUS'
```

```text
  [FAIL] CLOCK_DRIFT: optical: toslink and the DAC have two independent clocks and rate adjust is
    off: the buffer runs empty or full sooner or later, which drops out.
    -> Set enable_rate_adjust to true together with an asynchronous resampler, which has to follow
       the clock.
--
STATUS: FAIL
```

Here the resampler is not called needless, although both rates are 48 kHz: with two clocks it has a job once rate adjust follows the clock of the source.
With rate adjust on, the `FAIL` is gone too:

```sh
python3 examples/source-switching/verify_source_chain.py --source optical --rate-adjust yes | sed -n '/^1/,/^2/p;/^Findings/,/XRUN/p;/^STATUS/p'
```

```text
1. Sample rate and resampling: PASS
  optical           source 48000 Hz, capture 48000 Hz, DAC 48000 Hz; recommended resampler:
                    AsyncSinc/Balanced
  Resampler         AsyncSinc/Balanced, rate adjust on

2. Buffer latency and xrun margin: PASS
Findings:
  [PASS] RESAMPLER_OK: optical: 48000 to 48000 Hz with AsyncSinc/Balanced (only to follow the clock
    of the source).
  [PASS] XRUN_MARGIN_OK: A chunk may come 42.67 ms late before an xrun.
STATUS: PASS
```

The other repair is one common clock: an interface whose clock source is set to the optical input. Then tell the verifier `--clock shared`. The
[clock guide](sample-rate-and-clock-sync-guide.md#two-clocks-periodic-clicks-and-pops) explains both.

> **Set the TV to PCM or stereo.** Dolby Digital or DTS over optical is not PCM. Without a decoder you get silence, or loud noise. The verifier does not
> check this.

### TV and AirPlay on one evening: WARN

Two rates, two clocks and two levels, with everything set as well as it can be. This is way B from [above](#two-ways-to-switch):

```sh
python3 examples/source-switching/verify_source_chain.py --preset airplay-tv-optical-switching; echo "exit status: $?"
```

```text
Source chain

Preset: airplay-tv-optical-switching
  A TV on the optical input and AirPlay for music. AirPlay is cut down to the level of the TV; the
  change of the capture rate has to be handled.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

1. Sample rate and resampling: WARN
  optical           source 48000 Hz, capture 48000 Hz, DAC 48000 Hz; recommended resampler:
                    AsyncSinc/Balanced
  airplay           source 44100 Hz, capture 44100 Hz, DAC 48000 Hz; recommended resampler:
                    AsyncSinc/Balanced
  Resampler         AsyncSinc/Balanced, rate adjust on

2. Buffer latency and xrun margin: PASS
  Capture buffer       21.33 ms  (2 periods of 512 frames)
  CamillaDSP           21.33 ms  (2 chunks of 512 frames)
  Resampler             2.00 ms  (estimate)
  Target level          0.00 ms  (above the playback buffer)
  Playback buffer      32.00 ms  (3 periods of 512 frames)
  Total                76.67 ms  (use case tv)
  Xrun margin          21.33 ms

3. Source loudness and limiter headroom: PASS
  Limits            reference -23 LUFS, limiter -1 dBFS, play cap 240 of at most 240 min
  optical           -23.0 LUFS, trim 0.0 dB, so -23.0 LUFS and 22.0 dB below the limiter
  airplay           -16.0 LUFS, trim -7.0 dB, so -23.0 LUFS and 22.0 dB below the limiter

4. Output routing and "no sound": PASS
  Channel map       1:1, 2:2 (input:output), 2 inputs, 8 outputs, loudspeakers on 1,2
  State             sink camilladsp, CamillaDSP running, muted no, source peak -20 dBFS
  Sound expected    yes
  "I see Garage Speakers, but hear no sound", in this order:
    1. [ok]        Does the receiver play into the input of CamillaDSP and not into another device?
                   Garage Speakers can be visible either way.
    2. [ok]        Is there a level at the input? Unpause, and turn up the volume in the app.
    3. [ok]        Does CamillaDSP run, and does it move audio?
    4. [ok]        Do source, capture_samplerate and DAC agree? A device that is held at another
                   rate does not open.
    5. [ok]        Does the mixer send the music to the outputs with the amplifier?
    6. [ok]        Is the ALSA mixer control of the DAC unmuted and above zero?

Findings:
  [PASS] RESAMPLER_OK: optical: 48000 to 48000 Hz with AsyncSinc/Balanced (only to follow the clock
    of the source).
  [PASS] RESAMPLER_OK: airplay: 44100 to 48000 Hz with AsyncSinc/Balanced (not a whole-number
    ratio).
  [WARN] CAPTURE_RATE_CHANGES: The sources have different rates, so the capture rate changes when
    you switch. CamillaDSP does not follow by itself and stops or stays silent.
    -> Load a configuration with the right capture_samplerate when you switch, or have the sources
       converted to one rate before CamillaDSP.
  [PASS] XRUN_MARGIN_OK: A chunk may come 21.33 ms late before an xrun.
  [PASS] LATENCY_OK: The pipeline takes 76.67 ms, within the 150 ms for tv.
    -> A delay setting can only make sound later. If the sound is late, make the buffers smaller
       instead.
  [PASS] SOURCE_LEVEL_OK: optical: -23.0 LUFS after a trim of 0.0 dB, 22.0 dB below the limiter
    ceiling.
  [PASS] SOURCE_LEVEL_OK: airplay: -23.0 LUFS after a trim of -7.0 dB, 22.0 dB below the limiter
    ceiling.
  [PASS] LIMITER_AND_PLAY_CAP_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS, and 240
    min is within the play cap of 240 min.
  [PASS] CHANNEL_MAP_OK: The mapping 1:1, 2:2 reaches every loudspeaker output.
  [PASS] SIGNAL_PATH_OK: The path from the receiver through CamillaDSP to the loudspeakers is
    complete.

Recommended input trim (cut-only, not applied):
  optical              0.0 dB
  airplay             -7.0 dB

Read-only: nothing was changed. Turn the amplifier down before you change a sample rate, a buffer or
a route, and raise it slowly afterwards.

STATUS: WARN
exit status: 0
```

The one `WARN` cannot be repaired by a number: the capture rate has to change when you switch. It is a reminder to load the other configuration, or to convert
in front.

## Buffers, xruns and lip-sync

Sound waits in three places. The verifier adds them up, in ms:

```text
capture buffer   = 1000 * period size * capture periods  / capture rate
CamillaDSP       = 1000 * 2 * chunk size                 / DAC rate
resampler        = 1000 * half the filter length         / capture rate      (estimate)
playback buffer  = 1000 * period size * playback periods / DAC rate
xrun margin      = 1000 * (playback buffer - one chunk)  / DAC rate          (buffer and chunk in frames)
```

A `target_level` above the playback buffer adds the difference. It also warns, because it does not fit.

An **xrun** is a buffer that runs empty or full because a chunk came too late: a click or a short dropout. The **xrun margin** is how late a chunk may come.
Delay and margin grow together, so there is no setting that is best for everything. The same chain with a period as large as the chunk:

```sh
for n in 256 512 1024 2048; do echo "chunk and period $n"; python3 examples/source-switching/verify_source_chain.py --source optical --use-case tv --chunksize $n --period-size $n | grep -E '^  Total|^  Xrun margin|^STATUS'; done
```

```text
chunk and period 256
  Total                39.33 ms  (use case tv)
  Xrun margin          10.67 ms
STATUS: WARN
chunk and period 512
  Total                76.67 ms  (use case tv)
  Xrun margin          21.33 ms
STATUS: PASS
chunk and period 1024
  Total               151.33 ms  (use case tv)
  Xrun margin          42.67 ms
STATUS: WARN
chunk and period 2048
  Total               300.67 ms  (use case tv)
  Xrun margin          85.33 ms
STATUS: FAIL
```

| Use | Start with | The verifier warns above | It fails above |
|---|---|---|---|
| Music | 1024 frames, 3 playback periods | 500 ms | Never |
| TV | 512 frames, 3 playback periods | 150 ms | 185 ms |
| Karaoke | 256 frames, 3 playback periods | 50 ms | 150 ms |

If you hear dropouts, change **one** thing at a time: first a third or fourth playback period, then the next larger chunk. An xrun at the same interval every
time is a [clock problem](#two-clocks-the-optical-input), and no buffer cures it.

### A USB hub: WARN

On a hub the DAC shares its connection with everything else that is plugged in. The verifier asks for a margin of 10 ms instead of 5 ms, and for more than two
playback periods.

```sh
python3 examples/source-switching/verify_source_chain.py --preset usb-hub-small-buffer-xrun-risk | sed -n '/^2/,/^3/p;/^Findings/,/LATENCY_OK/p;/^STATUS/p'
```

```text
2. Buffer latency and xrun margin: WARN
  Capture buffer        5.33 ms  (2 periods of 128 frames)
  CamillaDSP            5.33 ms  (2 chunks of 128 frames)
  Resampler             0.00 ms  (estimate)
  Target level          0.00 ms  (above the playback buffer)
  Playback buffer       5.33 ms  (2 periods of 128 frames)
  Total                16.00 ms  (use case music)
  Xrun margin           2.67 ms  (on a USB hub)

3. Source loudness and limiter headroom: PASS
Findings:
  [PASS] RATE_NATIVE: music_assistant: 48000 Hz from the source to the DAC, without a resampler.
  [WARN] CHUNK_SMALL: Chunks of 128 frames on a USB hub risk ALSA xruns, heard as clicks and
    dropouts.
    -> Use a chunksize of at least 512, or 1024 on a hub, and connect the DAC directly.
  [WARN] XRUN_MARGIN_LOW: A chunk may only come 2.67 ms late before an xrun; at least 10 ms is
    recommended on a USB hub.
    -> Use more playback periods or a larger period size, so that the buffer holds at least two
       chunks.
  [WARN] PERIODS_FEW_ON_HUB: Two playback periods are the bare minimum on a USB hub.
    -> Use 3 or 4 playback periods.
  [PASS] LATENCY_OK: The pipeline takes 16.00 ms, within the 500 ms for music.
STATUS: WARN
```

Best is the DAC on its own port, straight on the computer. If the hub has to stay, take larger buffers:

```sh
python3 examples/source-switching/verify_source_chain.py --preset usb-hub-small-buffer-xrun-risk --chunksize 1024 --period-size 1024 --playback-periods 3 | sed -n '/^2/,/^3/p;/^STATUS/p'
```

```text
2. Buffer latency and xrun margin: PASS
  Capture buffer       42.67 ms  (2 periods of 1024 frames)
  CamillaDSP           42.67 ms  (2 chunks of 1024 frames)
  Resampler             0.00 ms  (estimate)
  Target level          0.00 ms  (above the playback buffer)
  Playback buffer      64.00 ms  (3 periods of 1024 frames)
  Total               149.33 ms  (use case music)
  Xrun margin          42.67 ms  (on a USB hub)

3. Source loudness and limiter headroom: PASS
STATUS: PASS
```

149 ms is no problem for music. It is close to the limit for a TV.

### TV: lips and sound

- **Use a wire for the picture.** The verifier reports about 220 ms for Bluetooth and 250 ms for AirPlay on its own line and **does not count it** in the
  total. Add it yourself.
- **You can delay sound, but not advance it.** An audio delay setting of the TV helps when the sound is *early*. If it is late, make the buffers smaller, or
  delay the picture if the player can.
- **A `PASS` here is no proof of lip-sync.** 150 ms is a limit for this pipeline alone. The
  [latency guide](bluetooth-airplay-and-latency-guide.md#pick-the-transport-by-the-job) judges the whole chain up to your ears, and more strictly: `PASS` up to
  45 ms for video. [Film the screen](av-lipsync-and-codec-latency.md#film-the-screen) to know.

### Karaoke: your own voice

A singer hears the delay of their own voice long before anybody notices the lips. Chunks of 4096 frames are hopeless:

```sh
python3 examples/source-switching/verify_source_chain.py --preset tv-karaoke-high-latency | sed -n '/^2/,/^3/p;/^STATUS/p'
```

```text
2. Buffer latency and xrun margin: FAIL
  Capture buffer      170.67 ms  (2 periods of 4096 frames)
  CamillaDSP          170.67 ms  (2 chunks of 4096 frames)
  Resampler             2.00 ms  (estimate)
  Target level          0.00 ms  (above the playback buffer)
  Playback buffer     256.00 ms  (3 periods of 4096 frames)
  Total               599.33 ms  (use case karaoke)
  Xrun margin         170.67 ms

3. Source loudness and limiter headroom: PASS
STATUS: FAIL
```

```sh
python3 examples/source-switching/verify_source_chain.py --preset tv-karaoke-high-latency --chunksize 256 --period-size 256 | sed -n '/^2/,/^3/p;/CHUNK_SMALL/,/LATENCY_OK/p;/^STATUS/p'
```

```text
2. Buffer latency and xrun margin: WARN
  Capture buffer       10.67 ms  (2 periods of 256 frames)
  CamillaDSP           10.67 ms  (2 chunks of 256 frames)
  Resampler             2.00 ms  (estimate)
  Target level          0.00 ms  (above the playback buffer)
  Playback buffer      16.00 ms  (3 periods of 256 frames)
  Total                39.33 ms  (use case karaoke)
  Xrun margin          10.67 ms

3. Source loudness and limiter headroom: PASS
  [WARN] CHUNK_SMALL: Chunks of 256 frames risk ALSA xruns, heard as clicks and dropouts.
    -> Use a chunksize of at least 512, or 1024 on a hub, and connect the DAC directly.
  [PASS] XRUN_MARGIN_OK: A chunk may come 10.67 ms late before an xrun.
  [PASS] LATENCY_OK: The pipeline takes 39.33 ms, within the 50 ms for karaoke.
STATUS: WARN
```

39 ms is within the limit, and small chunks are the price. **It is still easier not to send the microphone through the DSP at all**: with a mixer or direct
monitoring, the voice has next to no delay, and only the music comes from CamillaDSP. Such a path also skips the limiter of CamillaDSP, so it needs its own. A
microphone near loudspeakers can howl; read the [workshop PA and feedback margin guide](workshop-pa-feedback-margin-guide.md) first.

## Cut-only trims

LUFS says how loud something is on average. TV programmes in Europe are made for -23 LUFS, Spotify normally plays at about -14 LUFS, and a DJ phone without
normalization can reach -8 LUFS. **From the TV to that phone is 15 dB.** You set the amplifier for the TV, somebody connects the phone, and it takes about 32
times the power.

There are two ways to make them equal. Only one is safe:

| | What happens |
|---|---|
| Boost the TV by 15 dB | Its peaks hit the limiter, its noise comes up, and one wrong switch puts the boost on the DJ phone |
| **Cut the phone by 15 dB** | Nothing can clip. A forgotten switch is only too quiet |

So **a trim is never above 0.0 dB**. The verifier accepts -24.0 to 0.0 and refuses the rest. This is the arithmetic, rounded down to 0.1 dB:

```text
target = the lower of: reference loudness, limiter ceiling - 10 dB
trim   = target - loudness of the source      at most 0.0 dB, at least -24.0 dB
```

The 10 dB leave room for the peaks of music. That is a rule of thumb. A source that is already quieter than the target gets 0.0 dB and stays quiet.

### Step by step

1. **Find the loudness of each source.** Use the value of the service, or record a few minutes at the usual volume and measure it, for example with
   `ffmpeg -nostats -i recording.wav -af ebur128 -f null -`. The volume setting of the app changes it, so always use the same one.
2. **Take the quietest source as the reference.** Here it is the TV, at -23 LUFS.
3. **Ask the verifier**, with every other source as `--other-source NAME:RATE:LUFS:TRIM`. What you leave out gets the typical value, and a trim of 0:

```sh
python3 examples/source-switching/verify_source_chain.py --preset airplay-tv-optical-switching --other-source spotify --other-source bluetooth | sed -n '/^3/,/^4/p;/HOT_SOURCE:/,/boost the quiet/p;/^Recommended/,/^$/p;/^STATUS/p'
```

```text
3. Source loudness and limiter headroom: WARN
  Limits            reference -23 LUFS, limiter -1 dBFS, play cap 240 of at most 240 min
  optical           -23.0 LUFS, trim 0.0 dB, so -23.0 LUFS and 22.0 dB below the limiter
  spotify           -14.0 LUFS, trim 0.0 dB, so -14.0 LUFS and 13.0 dB below the limiter
  bluetooth         -8.0 LUFS, trim 0.0 dB, so -8.0 LUFS and 7.0 dB below the limiter

4. Output routing and "no sound": PASS
  [WARN] HOT_SOURCE: spotify: -14.0 LUFS after a trim of 0.0 dB, 9.0 dB above the reference of -23
    LUFS.
    -> Set the input trim of spotify to -9.0 dB (cut-only).
  [WARN] HOT_SOURCE_LIMITING: bluetooth: -8.0 LUFS after a trim of 0.0 dB, only 7.0 dB below the
    limiter ceiling of -1 dBFS, so its peaks are slammed into the limiter.
    -> Set the input trim of bluetooth to -15.0 dB (cut-only).
  [WARN] SOURCE_LEVEL_JUMP: The loudness jumps by 15.0 dB when you switch the source.
    -> Use the quietest source as the reference (--reference-lufs -23) and cut the others down to
       it. Never boost the quiet one.
Recommended input trim (cut-only, not applied):
  optical              0.0 dB
  spotify             -9.0 dB
  bluetooth          -15.0 dB

STATUS: WARN
```

4. **Enter the trims with the amplifier down**, and check again. Here Spotify is also converted to 48 kHz in front of CamillaDSP, which is way A:

```sh
python3 examples/source-switching/verify_source_chain.py --preset airplay-tv-optical-switching --other-source spotify:48000:-14:-9 --other-source bluetooth:48000:-8:-15 | sed -n '/^3/,/^4/p;/\[WARN\]/,/->/p;/^STATUS/p'
```

```text
3. Source loudness and limiter headroom: PASS
  Limits            reference -23 LUFS, limiter -1 dBFS, play cap 240 of at most 240 min
  optical           -23.0 LUFS, trim 0.0 dB, so -23.0 LUFS and 22.0 dB below the limiter
  spotify           -14.0 LUFS, trim -9.0 dB, so -23.0 LUFS and 22.0 dB below the limiter
  bluetooth         -8.0 LUFS, trim -15.0 dB, so -23.0 LUFS and 22.0 dB below the limiter

4. Output routing and "no sound": PASS
  [WARN] RESAMPLER_NEEDLESS: spotify: 48000 to 48000 Hz with AsyncSinc/Balanced. The rates are equal
    and no second clock has to be followed.
    -> Take the resampler out; it only costs processing time and delay.
STATUS: WARN
```

The loudness passes, and so does the capture rate, because there is only one. The last `WARN` is harmless: the TV needs the resampler and Spotify at 48 kHz
does not, but both go through the same configuration. Leave it in.
5. **Now set the amplifier once**, with the TV playing. Everything is quieter than before, so the knob goes up.

> **The higher knob is the new danger.** A source **without** a trim is now much louder than before: a new phone, a notification, another input. Set the trim
> before it connects, start it at low volume, and choose the limiter for the new position of the knob.

The verifier judges the source that plays now more closely than the others, so run it once for each one as `--source`.

### Where the trim goes

With way A, it is the input volume of that source in the sound server or player. With way B, it is a `Gain` filter at the start of the configuration of that
source, and the limiter stays the last step:

```yaml
filters:
  trim_bluetooth:
    type: Gain
    parameters:
      gain: -15.0        # never above 0.0
  safety_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0   # -12.0 to -0.1
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [trim_bluetooth]
  # crossover, EQ and mixer go here
  - type: Filter
    channels: [0, 1]     # every output that has a loudspeaker
    names: [safety_limiter]
```

In Garage Audio, a [routing rule](../source-routing.md) can store a cut for each source as `cut_only_trim_db`, with the same range. **Nothing applies these
rules yet**, so a stored trim does not make anything quieter by itself.

### A hot phone at -8 LUFS: WARN

The same phone with music at -14 LUFS as the reference:

```sh
python3 examples/source-switching/verify_source_chain.py --preset bluetooth-hot-dj-input-trim | sed -n '/^3/,/^4/p;/HOT_SOURCE/,/->/p;/^STATUS/p'
```

```text
3. Source loudness and limiter headroom: WARN
  Limits            reference -14 LUFS, limiter -1 dBFS, play cap 240 of at most 240 min
  bluetooth         -8.0 LUFS, trim 0.0 dB, so -8.0 LUFS and 7.0 dB below the limiter

4. Output routing and "no sound": PASS
  [WARN] HOT_SOURCE_LIMITING: bluetooth: -8.0 LUFS after a trim of 0.0 dB, only 7.0 dB below the
    limiter ceiling of -1 dBFS, so its peaks are slammed into the limiter.
    -> Set the input trim of bluetooth to -6.0 dB (cut-only).
STATUS: WARN
```

```sh
python3 examples/source-switching/verify_source_chain.py --preset bluetooth-hot-dj-input-trim --input-trim-db -6; echo "exit status: $?"
```

```text
Source chain

Preset: bluetooth-hot-dj-input-trim
  A DJ phone on Bluetooth at -8 LUFS without normalization. It needs a cut-only input trim.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.
Overrides:
  --input-trim-db -6

1. Sample rate and resampling: PASS
  bluetooth         source 48000 Hz, capture 48000 Hz, DAC 48000 Hz; recommended resampler:
                    AsyncSinc/Balanced
  Resampler         AsyncSinc/Balanced, rate adjust on

2. Buffer latency and xrun margin: PASS
  Capture buffer       42.67 ms  (2 periods of 1024 frames)
  CamillaDSP           42.67 ms  (2 chunks of 1024 frames)
  Resampler             2.00 ms  (estimate)
  Target level          0.00 ms  (above the playback buffer)
  Playback buffer      64.00 ms  (3 periods of 1024 frames)
  Total               151.33 ms  (use case music)
  Xrun margin          42.67 ms

3. Source loudness and limiter headroom: PASS
  Limits            reference -14 LUFS, limiter -1 dBFS, play cap 240 of at most 240 min
  bluetooth         -8.0 LUFS, trim -6.0 dB, so -14.0 LUFS and 13.0 dB below the limiter

4. Output routing and "no sound": PASS
  Channel map       1:1, 2:2 (input:output), 2 inputs, 8 outputs, loudspeakers on 1,2
  State             sink camilladsp, CamillaDSP running, muted no, source peak -0.5 dBFS
  Sound expected    yes
  "I see Garage Speakers, but hear no sound", in this order:
    1. [ok]        Does the receiver play into the input of CamillaDSP and not into another device?
                   Garage Speakers can be visible either way.
    2. [ok]        Is there a level at the input? Unpause, and turn up the volume in the app.
    3. [ok]        Does CamillaDSP run, and does it move audio?
    4. [ok]        Do source, capture_samplerate and DAC agree? A device that is held at another
                   rate does not open.
    5. [ok]        Does the mixer send the music to the outputs with the amplifier?
    6. [ok]        Is the ALSA mixer control of the DAC unmuted and above zero?

Findings:
  [PASS] RESAMPLER_OK: bluetooth: 48000 to 48000 Hz with AsyncSinc/Balanced (only to follow the
    clock of the source).
  [PASS] XRUN_MARGIN_OK: A chunk may come 42.67 ms late before an xrun.
  [PASS] LATENCY_OK: The pipeline takes 151.33 ms, within the 500 ms for music.
  [PASS] SOURCE_LEVEL_OK: bluetooth: -14.0 LUFS after a trim of -6.0 dB, 13.0 dB below the limiter
    ceiling.
  [PASS] LIMITER_AND_PLAY_CAP_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS, and 240
    min is within the play cap of 240 min.
  [PASS] CHANNEL_MAP_OK: The mapping 1:1, 2:2 reaches every loudspeaker output.
  [PASS] SIGNAL_PATH_OK: The path from the receiver through CamillaDSP to the loudspeakers is
    complete.

Recommended input trim (cut-only, not applied):
  bluetooth           -6.0 dB

Read-only: nothing was changed. Turn the amplifier down before you change a sample rate, a buffer or
a route, and raise it slowly afterwards.

STATUS: PASS
exit status: 0
```

**A trim does not repair a recording that is already clipped.** The preset peaks at -0.5 dBFS before the trim. If the phone distorts by itself, turn it down there.

### The limiter ceiling

The ceiling has to be from -12.0 to -0.1 dBFS; the default is -1. It is the last step before the DAC and is there for accidents. A lower ceiling protects more, and
needs lower trims, or it works all the time and distorts:

```sh
python3 examples/source-switching/verify_source_chain.py --limiter-dbfs -12 | sed -n '/^3/,/^4/p;/HOT_SOURCE/,/->/p;/^STATUS/p'
```

```text
3. Source loudness and limiter headroom: WARN
  Limits            reference -14 LUFS, limiter -12 dBFS, play cap 240 of at most 240 min
  spotify           -14.0 LUFS, trim 0.0 dB, so -14.0 LUFS and 2.0 dB below the limiter

4. Output routing and "no sound": PASS
  [WARN] HOT_SOURCE_LIMITING: spotify: -14.0 LUFS after a trim of 0.0 dB, only 2.0 dB below the
    limiter ceiling of -12 dBFS, so its peaks are slammed into the limiter.
    -> Set the input trim of spotify to -8.0 dB (cut-only).
STATUS: WARN
```

The right ceiling depends on your DAC, amplifier and drivers. Work it out with the [gain staging and limiter guide](gain-staging-and-limiter-guide.md#5-set-the-limiter).
**The default protects no particular driver.** A limiter stops peaks, not hours of high level.

### Four hours, then stop

The play time is at most 240 minutes. A forgotten playlist heats voice coils and annoys neighbors all night. The verifier only checks the number that you state. In
the Garage Audio stack the device worker enforces the [playback cap](safety-invariants.md#playback-cap); with a CamillaDSP of your own, **you** need a timer
that stops the player. Hearing has limits of its own, and they can be much shorter: see the [hearing safety guide](hearing-safety-and-noise-dose-guide.md).

## Visible in Spotify Connect or AirPlay, no sound

"Garage Speakers" is in the list, the progress bar moves, and the garage is silent. **Being visible only proves that the receiver runs and that your phone can reach
it.** Everything behind it can be broken.

Turn the amplifier down **first**, so that success does not come at full volume. Then go from the source to the DAC and stop at the first step that is not as
expected. The numbers are those of the report. The commands only read, and are for a Linux host with a CamillaDSP of your own.

- **With the Garage Audio stack, use [All speakers silent](sound-troubleshooting.md#all-speakers-silent) instead.** Do not open its DAC with other programs.
- **Not in the list at all?** That is the network: [Not visible in Spotify](sound-troubleshooting.md#not-visible-in-spotify).
- **Before all else:** is the amplifier on, on the right input and not muted? The verifier cannot know that.

### 1. The receiver path

- [ ] Does the receiver play into the input that CamillaDSP captures?

A receiver often starts with the default sound card, perhaps the HDMI output of the computer. Look at its output device, such as `output_device` in the `alsa`
section of Shairport Sync or `--device` of librespot, and compare it with `capture` in the CamillaDSP configuration. List the names, then see who holds a device:

```sh
aplay -L
sudo fuser -v /dev/snd/*
```

**Expected:** the receiver holds the input side of CamillaDSP, and **only CamillaDSP** holds the DAC. With an ALSA loopback, the player writes to one end and
CamillaDSP reads from the *other* end, with the same subdevice number. If the receiver itself holds the DAC, it bypasses your crossover and limiter: stop it.

### 2. The input level

- [ ] Does CamillaDSP get a level, clearly above -80 dBFS?

Look at the capture level in the interface of CamillaDSP, or in its [websocket API](https://github.com/HEnquist/camilladsp/blob/master/websocket.md)
(`GetCaptureSignalRms`). **If it is silent:** playback is paused, the volume in the app is at zero, another phone has taken over, or step 1 is wrong. -80 dBFS
or less counts as silence for the verifier.

### 3. The DSP process

- [ ] Does CamillaDSP run, **and** does it move audio?

```sh
pgrep -a camilladsp
```

**Expected:** one process. None: it stopped, and its log says why. If there is a process but no movement, look at its state (`GetState`): `Running` is right,
`Paused` means a silent input, `Stalled` means that the input delivers nothing, `Inactive` means that no configuration is loaded. Read the log **before** you
restart it. A restart can hide the cause, and the music can start at once.

### 4. The sample-rate lock

- [ ] Do the source, `capture_samplerate` and the DAC agree?

```sh
grep -H . /proc/asound/card*/pcm*/sub*/hw_params
```

**Expected:** a `rate:` line for the input with the rate of the source, and one for the DAC with `samplerate`. `closed` means that nobody plays there. **The first
program that opens a device sets its rate**, and the next one has to take it. That is why it can work after a restart and fail after a switch: Spotify left the loopback at
44.1 kHz, and the TV configuration wants 48. Stop all players, then start them in order. Errors such as "Invalid argument" or "Sample rate not available" in the log
belong here.

### 5. The channel map

- [ ] Does the mixer send the music to the outputs that have an amplifier?

Sockets are numbered from 1, and the channels in CamillaDSP from 0. Output 3 on the interface is `dest: 2`. On a multichannel DAC this is an easy way to get perfect
silence, with a meter that moves:

```sh
python3 examples/source-switching/verify_source_chain.py --preset wrong-channel-map-no-sound | sed -n '/^4/,/Sound expected/p;/WRONG_OUTPUT/,/->/p;/^STATUS/p'
```

```text
4. Output routing and "no sound": FAIL
  Channel map       1:1, 2:2 (input:output), 2 inputs, 8 outputs, loudspeakers on 3,4
  State             sink camilladsp, CamillaDSP running, muted no, source peak -12 dBFS
  Sound expected    no
  [FAIL] WRONG_OUTPUT_CHANNELS: The music goes to output 1, 2, but the amplifier is on output 3, 4.
    -> Map the inputs to the outputs of the amplifier, or move the cables with the amplifier off.
STATUS: FAIL
```

```sh
python3 examples/source-switching/verify_source_chain.py --preset wrong-channel-map-no-sound --channel-map 1:3,2:4 | grep -E 'Channel map|Sound expected|CHANNEL_MAP|^STATUS'
```

```text
  Channel map       1:3, 2:4 (input:output), 2 inputs, 8 outputs, loudspeakers on 3,4
  Sound expected    yes
  [PASS] CHANNEL_MAP_OK: The mapping 1:3, 2:4 reaches every loudspeaker output.
STATUS: PASS
```

> **With an active crossover, do not try outputs at random.** A tweeter on the wrong output gets bass and can die at once. Amplifiers off, then follow
> [identify each output](../recipes/bi-amp.md#identify-each-output).

### 6. The ALSA mixer

- [ ] Is the DAC unmuted, and its level above zero?

```sh
cat /proc/asound/cards
amixer -c CARD
```

Put the number or name of the DAC in the place of `CARD`. **Expected:** `[on]` and a percentage above 0. `[off]`, or `MM` in `alsamixer`, is muted. With the
amplifier down, press `M` in `alsamixer` to unmute, then `sudo alsactl store` so that it stays that way after a restart. Many multichannel DACs have no such control. Then
there is nothing to check here except a knob or a monitor button on the device.

### The same case in the verifier

Enter what you found in each step, and the report marks the problem:

| Step | Option |
|---|---|
| 1. Receiver path | `--sink camilladsp`, `other` or `none` |
| 2. Input level | `--signal-dbfs N` |
| 3. DSP process | `--dsp-state running`, `stalled` or `stopped` |
| 4. Sample rate | `--source-rate-hz`, `--capture-rate-hz`, `--dac-rate-hz`, `--resampler` |
| 5. Channel map | `--channel-map`, `--speaker-outputs`, `--playback-channels` |
| 6. ALSA mixer | `--muted yes` or `no` |

```sh
python3 examples/source-switching/verify_source_chain.py --preset visible-in-spotify-muted-sink | sed -n '/^4/,/^Findings/p;/SINK_MUTED/,/->/p;/^STATUS/p'
```

```text
4. Output routing and "no sound": FAIL
  Channel map       1:1, 2:2 (input:output), 2 inputs, 8 outputs, loudspeakers on 1,2
  State             sink camilladsp, CamillaDSP running, muted yes, source peak -12 dBFS
  Sound expected    no
  "I see Garage Speakers, but hear no sound", in this order:
    1. [ok]        Does the receiver play into the input of CamillaDSP and not into another device?
                   Garage Speakers can be visible either way.
    2. [ok]        Is there a level at the input? Unpause, and turn up the volume in the app.
    3. [ok]        Does CamillaDSP run, and does it move audio?
    4. [ok]        Do source, capture_samplerate and DAC agree? A device that is held at another
                   rate does not open.
    5. [ok]        Does the mixer send the music to the outputs with the amplifier?
    6. [PROBLEM]   Is the ALSA mixer control of the DAC unmuted and above zero?

Findings:
  [FAIL] SINK_MUTED: The ALSA mixer control of the DAC is muted.
    -> Turn the amplifier down, then unmute the control in alsamixer.
STATUS: FAIL
```

Two faults at once are common after a rebuild. The report shows both, and not only the first:

```sh
python3 examples/source-switching/verify_source_chain.py --preset dsp-stalled-no-sound --sink other | sed -n '/^4/,/^Findings/p;/^STATUS/p'
```

```text
4. Output routing and "no sound": FAIL
  Channel map       1:1, 2:2 (input:output), 2 inputs, 8 outputs, loudspeakers on 1,2
  State             sink other, CamillaDSP stalled, muted no, source peak -14 dBFS
  Sound expected    no
  "I see Garage Speakers, but hear no sound", in this order:
    1. [PROBLEM]   Does the receiver play into the input of CamillaDSP and not into another device?
                   Garage Speakers can be visible either way.
    2. [ok]        Is there a level at the input? Unpause, and turn up the volume in the app.
    3. [PROBLEM]   Does CamillaDSP run, and does it move audio?
    4. [ok]        Do source, capture_samplerate and DAC agree? A device that is held at another
                   rate does not open.
    5. [ok]        Does the mixer send the music to the outputs with the amplifier?
    6. [ok]        Is the ALSA mixer control of the DAC unmuted and above zero?

Findings:
STATUS: FAIL
```

**All six fine and still silent?** The fault is behind the DAC: cable, amplifier input, speaker switch.

## The ten presets

```sh
python3 examples/source-switching/verify_source_chain.py --list-presets; echo "exit status: $?"
```

```text
The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.
  spotify-connect-44k1-to-48k-asyncsinc [PASS] (default): Spotify Connect at 44.1 kHz into a DAC at
      48 kHz, resampled once by CamillaDSP.
  music-assistant-48k-native [PASS]: Music Assistant plays 48 kHz into a DAC at 48 kHz. Nothing is
      resampled.
  airplay-tv-optical-switching [WARN]: A TV on the optical input and AirPlay for music. AirPlay is
      cut down to the level of the TV; the change of the capture rate has to be handled.
  bluetooth-hot-dj-input-trim [WARN]: A DJ phone on Bluetooth at -8 LUFS without normalization. It
      needs a cut-only input trim.
  usb-hub-small-buffer-xrun-risk [WARN]: Chunks of 128 frames and two short periods through a USB
      hub. One late transfer is a dropout.
  tv-karaoke-high-latency [FAIL]: Karaoke with the microphones on the line input and chunks of 4096
      frames. The voice comes back far too late.
  resample-disabled-rate-mismatch [FAIL]: AirPlay at 44.1 kHz into a DAC at 48 kHz with the
      resampler switched off.
  visible-in-spotify-muted-sink [FAIL]: Garage Speakers is visible in Spotify and plays, but the
      ALSA mixer control of the DAC is muted.
  wrong-channel-map-no-sound [FAIL]: The music goes to outputs 1 and 2, but the amplifier is
      connected to outputs 3 and 4.
  dsp-stalled-no-sound [FAIL]: AirPlay is connected and plays, but the CamillaDSP process is stalled
      and moves no audio.
exit status: 0
```

The list always exits with 0. `--all` judges every preset, and the worst one decides. Exit status 1 is right here: five of the presets are broken on purpose.

```sh
python3 examples/source-switching/verify_source_chain.py --all; echo "exit status: $?"
```

```text
Source chains of all presets

The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Status  Preset                                  Rates  Buffers  Loudness  Routing       Delay
PASS    spotify-connect-44k1-to-48k-asyncsinc   PASS   PASS     PASS      PASS       155.3 ms
PASS    music-assistant-48k-native              PASS   PASS     PASS      PASS       149.3 ms
WARN    airplay-tv-optical-switching            WARN   PASS     PASS      PASS        76.7 ms
WARN    bluetooth-hot-dj-input-trim             PASS   PASS     WARN      PASS       151.3 ms
WARN    usb-hub-small-buffer-xrun-risk          PASS   WARN     PASS      PASS        16.0 ms
FAIL    tv-karaoke-high-latency                 PASS   FAIL     PASS      PASS       599.3 ms
FAIL    resample-disabled-rate-mismatch         FAIL   PASS     PASS      PASS       153.1 ms
FAIL    visible-in-spotify-muted-sink           PASS   PASS     PASS      FAIL       155.3 ms
FAIL    wrong-channel-map-no-sound              PASS   PASS     PASS      FAIL       149.3 ms
FAIL    dsp-stalled-no-sound                    PASS   PASS     PASS      FAIL       155.3 ms

Read-only: nothing was changed. Turn the amplifier down before you change a sample rate, a buffer or
a route, and raise it slowly afterwards.

WORST STATUS: FAIL
exit status: 1
```

"Delay" is the pipeline alone, without Bluetooth, AirPlay or the TV.

## Your own chain

Without `--preset`, the options change the default preset. Give every value that you know; what you leave out stays illustrative. Here those are the DAC rate and the
buffers:

```sh
python3 examples/source-switching/verify_source_chain.py --source line_in --source-rate-hz 48000 --clock shared --rate-adjust no --resampler disabled --source-lufs -20 --reference-lufs -20 --signal-dbfs -9 --limiter-dbfs -3 --play-cap-min 180 --playback-channels 4 --channel-map 1:3,2:4 --speaker-outputs 3,4; echo "exit status: $?"
```

```text
Source chain

Preset: spotify-connect-44k1-to-48k-asyncsinc
  Spotify Connect at 44.1 kHz into a DAC at 48 kHz, resampled once by CamillaDSP.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.
Overrides:
  --source line_in
  --source-rate-hz 48000
  --resampler disabled
  --rate-adjust no
  --clock shared
  --source-lufs -20
  --reference-lufs -20
  --limiter-dbfs -3
  --play-cap-min 180
  --playback-channels 4
  --channel-map 1:3, 2:4
  --speaker-outputs 3,4
  --signal-dbfs -9

1. Sample rate and resampling: PASS
  line_in           source 48000 Hz, capture 48000 Hz, DAC 48000 Hz; recommended resampler: none
  Resampler         disabled, rate adjust off

2. Buffer latency and xrun margin: PASS
  Capture buffer       42.67 ms  (2 periods of 1024 frames)
  CamillaDSP           42.67 ms  (2 chunks of 1024 frames)
  Resampler             0.00 ms  (estimate)
  Target level          0.00 ms  (above the playback buffer)
  Playback buffer      64.00 ms  (3 periods of 1024 frames)
  Total               149.33 ms  (use case music)
  Xrun margin          42.67 ms

3. Source loudness and limiter headroom: PASS
  Limits            reference -20 LUFS, limiter -3 dBFS, play cap 180 of at most 240 min
  line_in           -20.0 LUFS, trim 0.0 dB, so -20.0 LUFS and 17.0 dB below the limiter

4. Output routing and "no sound": PASS
  Channel map       1:3, 2:4 (input:output), 2 inputs, 4 outputs, loudspeakers on 3,4
  State             sink camilladsp, CamillaDSP running, muted no, source peak -9 dBFS
  Sound expected    yes
  "I see Garage Speakers, but hear no sound", in this order:
    1. [ok]        Does the receiver play into the input of CamillaDSP and not into another device?
                   Garage Speakers can be visible either way.
    2. [ok]        Is there a level at the input? Unpause, and turn up the volume in the app.
    3. [ok]        Does CamillaDSP run, and does it move audio?
    4. [ok]        Do source, capture_samplerate and DAC agree? A device that is held at another
                   rate does not open.
    5. [ok]        Does the mixer send the music to the outputs with the amplifier?
    6. [ok]        Is the ALSA mixer control of the DAC unmuted and above zero?

Findings:
  [PASS] RATE_NATIVE: line_in: 48000 Hz from the source to the DAC, without a resampler.
  [PASS] XRUN_MARGIN_OK: A chunk may come 42.67 ms late before an xrun.
  [PASS] LATENCY_OK: The pipeline takes 149.33 ms, within the 500 ms for music.
  [PASS] SOURCE_LEVEL_OK: line_in: -20.0 LUFS after a trim of 0.0 dB, 17.0 dB below the limiter
    ceiling.
  [PASS] LIMITER_AND_PLAY_CAP_OK: The limiter ceiling of -3 dBFS is within -12 to -0.1 dBFS, and 180
    min is within the play cap of 240 min.
  [PASS] CHANNEL_MAP_OK: The mapping 1:3, 2:4 reaches every loudspeaker output.
  [PASS] SIGNAL_PATH_OK: The path from the receiver through CamillaDSP to the loudspeakers is
    complete.

Recommended input trim (cut-only, not applied):
  line_in              0.0 dB

Read-only: nothing was changed. Turn the amplifier down before you change a sample rate, a buffer or
a route, and raise it slowly afterwards.

STATUS: PASS
exit status: 0
```

- **`--source` brings its typical values along**: rate, loudness and rate adjust, with no trim. The report says so in a `Note`. An option that you give wins.
- **`--other-source` replaces all other sources of the preset.** Repeat it for each one; `none` removes them.
- **Without `--capture-rate-hz`**, the verifier assumes that the input is opened at the rate of the source.
- **Without `--signal-dbfs`**, the level is `[not given]` and is not judged.

### Options

| Group | Options | Allowed |
|---|---|---|
| Start | `--preset NAME`, `--all`, `--list-presets` | One of them. The last two take no other values |
| Output | `--json`, or `--format text` or `json` | |
| Rates | `--source`, `--other-source` | The six sources above; also `none` for the second |
| | `--source-rate-hz`, `--capture-rate-hz`, `--dac-rate-hz` | 8000 to 384000 Hz |
| | `--resampler` | `AsyncSinc`, with `/Fast`, `/Balanced` or `/Accurate`; `AsyncPoly`; `disabled` |
| | `--rate-adjust`, `--clock` | `yes` or `no`; `auto`, `shared` or `independent` |
| Buffers | `--chunksize`, `--period-size` | 1 to 65536 frames |
| | `--capture-periods`, `--playback-periods` | 1 to 64; below 2 fails |
| | `--target-level` | 1 to 131072 frames |
| | `--usb-hub`, `--use-case` | `yes` or `no`; `music`, `tv` or `karaoke` |
| Loudness | `--source-lufs`, `--reference-lufs` | -70 to 0 LUFS |
| | `--input-trim-db` | **-24.0 to 0.0 dB** |
| | `--limiter-dbfs` | **-12.0 to -0.1 dBFS** |
| | `--play-cap-min` | **1 to 240 min** |
| Routing | `--capture-channels`, `--playback-channels` | 1 to 64 |
| | `--channel-map`, `--speaker-outputs` | `IN:OUT,...` or `none`; `OUT,...`. Counted from 1 |
| | `--sink`, `--dsp-state`, `--muted`, `--signal-dbfs` | See [the table above](#the-same-case-in-the-verifier); -200 to 0 dBFS |

`--dsp-running yes` or `no` is short for `--dsp-state running` or `stopped`. `--help` shows everything.

### Invalid input: exit status 2

A boost is refused, not lowered to 0:

```sh
python3 examples/source-switching/verify_source_chain.py --preset airplay-tv-optical-switching --input-trim-db 6; echo "exit status: $?"
```

```text
error: --input-trim-db: must be a finite number from -24 to 0 dB; a trim can only cut, never boost
exit status: 2
```

So are a limiter at 0 dBFS and a play time above four hours:

```sh
python3 examples/source-switching/verify_source_chain.py --limiter-dbfs 0; echo "exit status: $?"
```

```text
error: --limiter-dbfs: must be a finite number from -12 to -0.1 dBFS
exit status: 2
```

```sh
python3 examples/source-switching/verify_source_chain.py --play-cap-min 300 --json; echo "exit status: $?"
```

```text
error: --play-cap-min: must be a whole number from 1 to 240 min
exit status: 2
```

There is one line on standard error and nothing on standard output, also with `--json`. So a script never reads half a report.

### JSON for scripts

`--json` prints the same result with all inputs and figures. This is the complete output for one preset:

```sh
python3 examples/source-switching/verify_source_chain.py --preset visible-in-spotify-muted-sink --json
```

```json
{
  "schema_version": 1,
  "kind": "source_chain_verification",
  "read_only": true,
  "applied": false,
  "preset": "visible-in-spotify-muted-sink",
  "description": "Garage Speakers is visible in Spotify and plays, but the ALSA mixer control of the DAC is muted.",
  "status": "FAIL",
  "exit_status": 1,
  "overrides": {},
  "inputs": {
    "source": "spotify",
    "source_rate_hz": 44100,
    "capture_rate_hz": null,
    "dac_rate_hz": 48000,
    "resampler": "AsyncSinc/Balanced",
    "rate_adjust": false,
    "clock": "auto",
    "other_sources": [],
    "chunksize": 1024,
    "period_size": 1024,
    "capture_periods": 2,
    "playback_periods": 3,
    "target_level": null,
    "usb_hub": false,
    "use_case": "music",
    "source_lufs": -14.0,
    "reference_lufs": -14.0,
    "input_trim_db": 0.0,
    "limiter_dbfs": -1.0,
    "play_cap_min": 240,
    "capture_channels": 2,
    "playback_channels": 8,
    "channel_map": [
      [
        1,
        1
      ],
      [
        2,
        2
      ]
    ],
    "speaker_outputs": [
      1,
      2
    ],
    "sink": "camilladsp",
    "muted": true,
    "dsp_state": "running",
    "signal_dbfs": -12.0
  },
  "checks": {
    "sample_rate": {
      "title": "Sample rate and resampling",
      "status": "PASS",
      "chains": [
        {
          "source": "spotify",
          "source_rate_hz": 44100,
          "capture_rate_hz": 44100,
          "dac_rate_hz": 48000,
          "conversion": "non_integer",
          "recommended_resampler": {
            "type": "AsyncSinc",
            "profile": "Balanced"
          },
          "clock_domains": 1
        }
      ],
      "camilladsp_devices": {
        "samplerate": 48000,
        "capture_samplerate": 44100,
        "chunksize": 1024,
        "enable_rate_adjust": false,
        "resampler": {
          "type": "AsyncSinc",
          "profile": "Balanced"
        }
      }
    },
    "buffer_latency": {
      "title": "Buffer latency and xrun margin",
      "status": "PASS",
      "use_case": "music",
      "stages": {
        "capture_buffer_ms": 46.439909,
        "camilladsp_ms": 42.666667,
        "resampler_ms": 2.176871,
        "target_level_extra_ms": 0.0,
        "playback_buffer_ms": 64.0
      },
      "total_ms": 155.283447,
      "xrun_margin_ms": 42.666667,
      "playback_buffer_frames": 3072,
      "warn_above_ms": 500.0,
      "fail_above_ms": null,
      "transport_nominal_ms": 200.0
    },
    "loudness_limiter": {
      "title": "Source loudness and limiter headroom",
      "status": "PASS",
      "reference_lufs": -14.0,
      "limiter_dbfs": -1.0,
      "spread_db": 0.0,
      "levels": [
        {
          "source": "spotify",
          "lufs": -14.0,
          "trim_db": 0.0,
          "after_trim_lufs": -14.0,
          "recommended_trim_db": 0.0,
          "after_recommended_trim_lufs": -14.0,
          "limiter_room_db": 13.0
        }
      ],
      "play_cap_min": 240,
      "play_cap_max_min": 240
    },
    "output_routing": {
      "title": "Output routing and \"no sound\"",
      "status": "FAIL",
      "sound_expected": false,
      "triage": [
        {
          "cause": "receiver_not_connected",
          "state": "ok",
          "question": "Does the receiver play into the input of CamillaDSP and not into another device? Garage Speakers can be visible either way.",
          "related_root_cause": "capture_connect_failed",
          "related_summary": "The audio capture could not connect to the receiver when playback started."
        },
        {
          "cause": "source_silent",
          "state": "ok",
          "question": "Is there a level at the input? Unpause, and turn up the volume in the app.",
          "related_root_cause": "silent_signal",
          "related_summary": "Playback runs, but the signal at the outputs is silent."
        },
        {
          "cause": "dsp_not_running",
          "state": "ok",
          "question": "Does CamillaDSP run, and does it move audio?",
          "related_root_cause": "owned_child_exited",
          "related_summary": "An audio process (capture or DSP) stopped unexpectedly and playback was halted."
        },
        {
          "cause": "sample_rate_mismatch",
          "state": "ok",
          "question": "Do source, capture_samplerate and DAC agree? A device that is held at another rate does not open.",
          "related_root_cause": "output_fault",
          "related_summary": "The audio worker halted its output because of a fault."
        },
        {
          "cause": "wrong_channel_map",
          "state": "ok",
          "question": "Does the mixer send the music to the outputs with the amplifier?",
          "related_root_cause": "layout_unconfigured",
          "related_summary": "The active speaker layout does not match the device policy, so playback is refused."
        },
        {
          "cause": "sink_muted",
          "state": "problem",
          "question": "Is the ALSA mixer control of the DAC unmuted and above zero?",
          "related_root_cause": "muted_or_zero_volume",
          "related_summary": "The player is muted or its volume is zero."
        }
      ],
      "camilladsp_mapping": [
        {
          "dest": 0,
          "sources": [
            0
          ]
        },
        {
          "dest": 1,
          "sources": [
            1
          ]
        }
      ]
    }
  },
  "findings": [
    {
      "check": "sample_rate",
      "severity": "PASS",
      "code": "RESAMPLER_OK",
      "source": "spotify",
      "message": "spotify: 44100 to 48000 Hz with AsyncSinc/Balanced (not a whole-number ratio).",
      "remedy": null
    },
    {
      "check": "buffer_latency",
      "severity": "PASS",
      "code": "XRUN_MARGIN_OK",
      "source": null,
      "message": "A chunk may come 42.67 ms late before an xrun.",
      "remedy": null
    },
    {
      "check": "buffer_latency",
      "severity": "PASS",
      "code": "LATENCY_OK",
      "source": null,
      "message": "The pipeline takes 155.28 ms, within the 500 ms for music.",
      "remedy": null
    },
    {
      "check": "loudness_limiter",
      "severity": "PASS",
      "code": "SOURCE_LEVEL_OK",
      "source": "spotify",
      "message": "spotify: -14.0 LUFS after a trim of 0.0 dB, 13.0 dB below the limiter ceiling.",
      "remedy": null
    },
    {
      "check": "loudness_limiter",
      "severity": "PASS",
      "code": "LIMITER_AND_PLAY_CAP_OK",
      "source": null,
      "message": "The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS, and 240 min is within the play cap of 240 min.",
      "remedy": null
    },
    {
      "check": "output_routing",
      "severity": "PASS",
      "code": "CHANNEL_MAP_OK",
      "source": null,
      "message": "The mapping 1:1, 2:2 reaches every loudspeaker output.",
      "remedy": null
    },
    {
      "check": "output_routing",
      "severity": "FAIL",
      "code": "SINK_MUTED",
      "source": null,
      "message": "The ALSA mixer control of the DAC is muted.",
      "remedy": "Turn the amplifier down, then unmute the control in alsamixer."
    }
  ],
  "recommended_trims_db": {
    "spotify": 0.0
  },
  "notes": {
    "illustrative": "The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.",
    "changes": [],
    "safety": "Read-only: nothing was changed. Turn the amplifier down before you change a sample rate, a buffer or a route, and raise it slowly afterwards."
  }
}
```

`camilladsp_devices` and `camilladsp_mapping` are written the way CamillaDSP counts, so channels start at 0. They repeat what you **stated**, mistakes included, and are
no recommendation. `related_root_cause` is the name of the same fault in the
[diagnostics of Garage Audio](troubleshooting-and-diagnostics.md).

In a pipe, `$?` belongs to the last command, so read `exit_status`. This picks a few fields:

```sh
python3 examples/source-switching/verify_source_chain.py --preset bluetooth-hot-dj-input-trim --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
picked = {name: result[name] for name in ("status", "exit_status", "applied", "recommended_trims_db")}
picked["problems"] = [item["code"] for item in result["findings"] if item["severity"] != "PASS"]
print(json.dumps(picked, indent=2))'
```

```json
{
  "status": "WARN",
  "exit_status": 0,
  "applied": false,
  "recommended_trims_db": {
    "bluetooth": -6.0
  },
  "problems": [
    "HOT_SOURCE_LIMITING"
  ]
}
```

## Verifier Limits

A `PASS` means that the numbers you typed fit together in a simple model. It does not mean that sound comes out.

- **It judges stated values and measures nothing.** It does not look at your CamillaDSP, ALSA, network or DAC. If you type `--muted no` and the DAC is muted, it
  passes.
- **The presets and the typical values of the sources are illustrative.** Loudness differs between tracks, programmes, countries and app settings.
- **The delay of the resampler is an estimate**: half the filter length. The other stages come from formulas with full buffers. Real delay differs.
- **The transport is not counted.** Delays of Bluetooth, AirPlay and Spotify Connect are nominal, are only mentioned for `tv` and `karaoke`, and the picture delay of the
  TV, the DAC and the distance to your ears are missing.
- **The xrun margin says nothing about your computer.** Processor load, long FIR filters, power saving, other USB devices and drivers decide too. 5 and 10 ms are rules of
  thumb, and so is the 50 ms limit for karaoke.
- **Clocks are assumed from the kind of source.** It measures no drift. A loopback or a sound server can behave differently from what it assumes for a streamer.
- **The loudness headroom is a rule of thumb.** 10 dB between loudness and ceiling fit much music, but not very dynamic films or classical music. LUFS is an average, and
  the script does not judge the peaks that you state.
- **It adds no other gain.** EQ, crossover, loudness, app volume and summed inputs change the level. It does not know them, except for a warning about summed inputs.
- **It does not judge how loud it gets**, for ears, neighbors, amplifier or drivers.
- **It checks no bit depth, no sample format and no encoded audio**, such as Dolby Digital over optical.
- **It does not switch.** Nothing here watches sources, loads configurations or sets trims.

It is no substitute for listening at low volume, for a loudness meter, or for a [measurement](measure-improve-verify.md).

## A checklist for tonight

1. Write down the rate, the loudness and the connection of every source.
2. Choose way A or B, one DAC rate, and the quietest source as the reference.
3. Run the verifier once for each source as `--source`. Repair every `FAIL`, and understand every `WARN`.
4. Amplifier down. Enter the rates, buffers, trims and the limiter. Check the configuration with the [DSP linter](../dsp-linter.md).
5. Play each source quietly. Then switch between all of them, in both directions.
6. Set the amplifier with the quietest source, and switch to the loudest one with a hand on the knob.
7. Let the TV play for an hour and listen for clicks.
8. Set the timer that stops playback after at most 4 hours.

## Run the tests

```sh
python3 -m unittest discover -s examples/source-switching -p 'test_*.py'
```

They test the script, and prove nothing about your garage. The links and anchors of this page are checked with all others:

```sh
python3 -m unittest tests/docs_links.py
```

## Where next

- [Sample rate and clock sync](sample-rate-and-clock-sync-guide.md): choosing a rate, drift, dither and hidden converters
- [Bluetooth, AirPlay and wired latency](bluetooth-airplay-and-latency-guide.md): what each link costs
- [AV lip-sync and codec latency](av-lipsync-and-codec-latency.md): how to line up picture and sound
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): from the DAC to the amplifier
- [Source-aware routing rules](../source-routing.md): limits and trims for each source and time of day, as data
- [Sound troubleshooting](sound-troubleshooting.md): start from what you hear, for the Garage Audio stack
- [Network audio and streaming protocols](network-audio-and-streaming-guide.md): when the receiver is not visible
- [Workshop PA and feedback margin](workshop-pa-feedback-margin-guide.md): before a microphone joins
- [CamillaDSP safety linting](camilladsp-safety-linting-guide.md): the check of a whole configuration
- [Safety invariants](safety-invariants.md): every hard limit, and whether it is live or only advice
