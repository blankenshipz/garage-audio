# AV Lip-Sync, Live Monitoring & Codec Latency Guide

How to get the lips and the voice together on a garage TV or projector, why Bluetooth ruins a game but not a playlist, and what it takes to
play a guitar or a controller through CamillaDSP without hearing yourself late. A small script adds up your chain and says what to change.

> **These are planning figures, not measurements.** The transport delays are typical nominal values, and real devices differ from them,
> Bluetooth ones by 100 ms and more. The presets are examples and not your chain. [Measure](#measure-it) before you trust a result.

| You want to | Go to |
|---|---|
| Know what to do in one minute | [The short version](#the-short-version) |
| See where the milliseconds go | [How the delay adds up](#how-the-delay-adds-up) |
| Compare Bluetooth, AirPlay, Spotify and wired | [Transports and codecs](#transports-and-codecs) |
| Fix a TV or a projector | [Lip-sync](#lip-sync) |
| Play games | [Game night](#game-night) |
| Hear yourself play | [Live monitoring](#live-monitoring-instruments-and-dj-practice) |
| Stream music | [Streaming music](#streaming-music) |
| Use it from your own code | [From Python](#from-python) |

| File | What it is |
|---|---|
| [`check_av_chain.py`](../../examples/latency-codec/check_av_chain.py) | The script. Standard library only, uses no network, writes no file, plays and applies nothing |
| [`test_av_chain.py`](../../examples/latency-codec/test_av_chain.py) | Its tests |
| [Latency and codec advisor](../latency-codec-advisor.md) | `garage_audio.latency_codec_advisor`: every formula, limit and field |

## The short version

1. **Use a wire for anything with a picture, and for anything you play yourself.** Keep Bluetooth, AirPlay and Spotify Connect for music.
2. **Early sound is easy to fix, late sound is not.** A DSP delay can hold sound back. Nothing in the DSP can bring it forward.
3. If the sound is late, take buffering out of the audio chain, or delay the picture.
4. **A long linear-phase FIR filter is a delay.** 4097 taps at 48 kHz cost 42.67 ms. Leave it out for games and live monitoring.
5. To hear yourself play, use the direct monitoring of the audio interface first. A computer chain is usually too slow.
6. Measure at your seat, in the picture mode you really use.

## Safety

- **Turn the volume down before you change a buffer, a sample rate or a filter.** An underrun or a wrong rate can click or play loudly.
- **A live microphone near speakers can feed back** and get very loud at once. Start with the level all the way down and prefer headphones.
- **Turn headphones down before you put them on.** See [the headphone guide](headphone-and-workbench-monitoring.md#safety-first).
- **Change one setting at a time**, then listen for dropouts before you change the next one.

## How the delay adds up

Sound passes through seven stages on its way to your ears, and the delays simply add up:

```text
transport        = nominal value, see the table of transports
ALSA buffer      = 1000 * period frames * periods / sample rate
CamillaDSP       = 1000 * 2 * chunk size / sample rate
FIR filter       = 1000 * (taps - 1) / (2 * sample rate)      linear phase; 0 for 0 or 1 taps
DAC              = as given, from the data sheet
air              = 1000 * distance in m / 343
extra buffer     = as given
total            = the sum, in ms
```

- **ALSA buffer:** counted as full. If it runs less full, the real delay is shorter.
- **CamillaDSP:** two chunks, because one is filled while the other is played.
- **FIR filter:** a linear-phase filter delays everything by half its length. A minimum-phase filter delays less, so give 0 taps for one.
  If you know its delay, add it as extra buffer.
- **Extra buffer:** everything without a stage of its own, such as the capture side of an interface, an HDMI audio extractor, or the DSP
  inside active speakers. **The script does not know about these unless you tell it.**

### A worked example

A TV with a wired input, 48 kHz, ALSA with 3 periods of 256 frames, chunks of 256, a FIR filter of 513 taps, a DAC with 1 ms, and
speakers 3 m away:

| Stage | Calculation | Delay |
|---|---|---|
| Transport | `wired_pcm` | 0 ms |
| ALSA buffer | 1000 * 256 * 3 / 48000 | 16.000 ms |
| CamillaDSP | 1000 * 2 * 256 / 48000 | 10.667 ms |
| FIR filter | 1000 * (513 - 1) / (2 * 48000) | 5.333 ms |
| DAC | As given | 1.000 ms |
| Air | 1000 * 3 / 343 | 8.746 ms |
| Extra buffer | None | 0 ms |
| **Total** | | **41.746 ms** |

That is the preset [`garage-tv-wired`](#a-tv-that-only-needs-a-delay).

### What each setting costs

At 48 kHz:

| CamillaDSP chunk | Delay | | Linear-phase FIR | Delay | | Distance | Delay |
|---|---|---|---|---|---|---|---|
| 64 | 2.67 ms | | 513 taps | 5.33 ms | | 0.8 m | 2.33 ms |
| 128 | 5.33 ms | | 1025 taps | 10.67 ms | | 3 m | 8.75 ms |
| 256 | 10.67 ms | | 4097 taps | 42.67 ms | | 5 m | 14.58 ms |
| 512 | 21.33 ms | | 8193 taps | 85.33 ms | | 10 m | 29.15 ms |
| 1024 | 42.67 ms | | 65537 taps | 682.67 ms | | | |

**The same number of frames takes longer at a lower rate.** A chunk of 1024 costs 42.67 ms at 48 kHz and 46.44 ms at 44.1 kHz. A higher rate
makes the buffers shorter in time, but the computer then has less time for each one.

**This repo uses a chunk size of 1024** in its [compiled profile](../../garage_audio/profile.py), which suits music. Enter that value and not
the smaller ones of the presets if you check such a chain.

### How much is too much

| `use_case` | PASS up to | WARN up to | Why |
|---|---|---|---|
| `live_monitor` | 10 ms | 20 ms | You feel the delay between your hand and the sound |
| `tv_video` | 45 ms | 125 ms | You see the lips |
| `music` | 500 ms | 2500 ms | Nothing to compare with. Only play, pause and skip feel slow |

Above the second number it is a `FAIL`. For a TV this budget is stricter than it has to be, because it does not know that the picture is late
too. **For a TV, look at the lip-sync section of the result first.**

## Transports and codecs

The **transport** decides how late the sound is. The **codec** decides how good it is. The script takes them as two options, `--transport`
and `--codec`, so change both together.

### Delay

The nominal delay is for the transport alone. ALSA, CamillaDSP, DAC and air come on top.

| Transport | `--transport` | Nominal delay | Music | Video | Live monitoring |
|---|---|---|---|---|---|
| Wired PCM | `wired_pcm` | 0 ms | Yes | Yes | With very small buffers |
| Bluetooth aptX Low Latency | `bt_aptx_ll` | 40 ms | Yes | Often, if both ends support it | No |
| Bluetooth AAC | `bt_aac` | 200 ms | Yes | No | No |
| Bluetooth LDAC | `bt_ldac` | 200 ms | Yes | No | No |
| Spotify Connect | `spotify_connect` | 200 ms | Yes | No | No |
| Bluetooth SBC | `bt_sbc` | 220 ms | Yes | No | No |
| AirPlay 2, realtime | `airplay2` | 250 ms | Yes | No | No |
| Snapcast, default buffer | `snapcast` | 1000 ms | Yes, slow controls | No | No |
| AirPlay 2, buffered | `airplay2_buffered` | 2000 ms | Yes, slow controls | No | No |

"No" for video means that the picture comes by another way, such as HDMI. An app that sends the sound over AirPlay or Bluetooth itself may
delay its own picture to match. Look first, and leave it alone if it fits.

**aptX HD has no transport entry**, because the advisor has no nominal delay for it. Measure it, and enter the value as shown under
[Measure it](#measure-it).

### Quality

Bitrates are nominal or typical:

| Codec | `--codec` | Bitrate | Lossless | Source rate | Quality tier |
|---|---|---|---|---|---|
| PCM, 24 bit | `pcm_48k_24` | 2304 kbps | Yes | 48000 Hz | `lossless` |
| FLAC, 16 bit, for example over Snapcast | `flac_44k_16` | about 900 kbps | Yes | 44100 Hz | `lossless` |
| ALAC over AirPlay | `alac_airplay` | about 900 kbps | Yes | 44100 Hz | `lossless` |
| Spotify, Ogg Vorbis | `spotify_320_ogg` | 320 kbps | No | 44100 Hz | `high` |
| AAC file or stream | `aac_256` | 256 kbps | No | 44100 Hz | `high` |
| Bluetooth LDAC, best mode | `bt_ldac_990` | 990 kbps | No | 96000 Hz | `high` |
| Bluetooth aptX HD | `bt_aptx_hd` | 576 kbps | No | 48000 Hz | `high` |
| Bluetooth aptX Low Latency | `bt_aptx_ll` | 352 kbps | No | 48000 Hz | `standard` |
| Bluetooth LDAC, lowest mode | `bt_ldac_330` | 330 kbps | No | 48000 Hz | `standard` |
| Bluetooth AAC | `bt_aac` | 256 kbps | No | 44100 Hz | `standard` |
| Bluetooth SBC | `bt_sbc` | 328 kbps | No | 44100 Hz | `basic` |

- **A lossy codec alone does not warn.** Over shop noise you will hardly hear the difference.
- **A different source rate warns**, because the sound has to be resampled. A good resampler does no audible harm, so this is no reason to
  rebuild a chain that works. FIR filters are made for one rate: if you change the rate, you need new ones.
- **More bitrate is not less delay.** LDAC sounds better than SBC and is about as late.

### Radio band

Bluetooth shares the 2.4 GHz band with Wi-Fi and much else. Only the Bluetooth codecs are judged for it, with `--rf-environment`:

| Radio band | `bt_ldac_990` | Other Bluetooth codecs | Everything else |
|---|---|---|---|
| `clean` | `PASS`, risk `low` | `PASS`, risk `low` | `PASS`, risk `none` |
| `moderate` | `WARN`, risk `medium` | `PASS`, risk `low` | `PASS`, risk `none` |
| `congested` | `FAIL`, risk `high` | `WARN`, risk `medium` | `PASS`, risk `none` |

LDAC at 990 kbps needs a clean band. In a busy one it drops to a lower rate or drops out, so 330 or 660 kbps is the calmer choice in a garage.
Risk `none` only means "no Bluetooth". AirPlay, Spotify Connect and Snapcast can still suffer from bad Wi-Fi, which the
[Wi-Fi guide](network-audio-and-wifi-tuning.md) covers.

## Run the script

You need Python 3.13 or newer and a checkout. Run every command from its root. Start with the preset that is closest to your chain, and replace its
values with [the options](#all-options).

```sh
python3 examples/latency-codec/check_av_chain.py --list-presets; echo "exit status $?"
```

```text
garage-tv-wired          PASS  TV in cinema mode with a wired input, a short FIR filter and small buffers
projector-bluetooth-sbc  FAIL  Projector with the sound over Bluetooth SBC
live-instrument-monitor  PASS  Instrument through a wired interface to a near speaker, with very small buffers
airplay-music-party      WARN  Music over realtime AirPlay 2 with a long FIR filter, resampled to 48 kHz
exit status 0
```

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. Read every warning. `--list-presets` also gives 0 |
| 1 | `FAIL`. At least one section does not fit |
| 2 | An option is invalid, missing or does not fit the preset. One `error:` line, no report |

The worst section decides. A section that is `SKIPPED` does not count.

## Lip-sync

A TV or projector needs time to process the picture. The sound needs time to get through the chain. Only the difference matters:

```text
offset = audio chain - picture delay        positive: the sound is late; negative: the sound is early
```

**Early sound feels stranger than late sound**, because in nature sound never arrives before the picture. ITU-R BT.1359 therefore allows less
of it:

| ITU-R BT.1359 | Sound early | Sound late |
|---|---|---|
| Not detectable | Up to 45 ms | Up to 125 ms |
| Acceptable | Up to 90 ms | Up to 185 ms |
| Not acceptable | More than 90 ms | More than 185 ms |

The script reports this class but does not judge by it. It aims for a tighter fit:

| Offset | Result | What to do |
|---|---|---|
| Early, by any amount | `PASS` | Set the recommended DSP delay. **The `PASS` counts on that** |
| Late, within the tolerance (15 ms by default) | `PASS` | Nothing |
| Late beyond the tolerance, up to 125 ms | `WARN` | Take buffering out, or delay the picture |
| Late beyond the tolerance and above 125 ms | `FAIL` | The same. Usually this means: replace the transport |

### A TV that only needs a delay

A TV in cinema mode with 85 ms of picture delay, and the wired chain of the [worked example](#a-worked-example):

```sh
python3 examples/latency-codec/check_av_chain.py --preset garage-tv-wired; echo "exit status $?"
```

```text
A/V Chain Check: garage-tv-wired
TV in cinema mode with a wired input, a short FIR filter and small buffers

Inputs:
  transport:                wired_pcm
  codec:                    pcm_48k_24
  use-case:                 tv_video
  sample-rate:              48000
  alsa-period-frames:       256
  alsa-periods:             3
  chunksize:                256
  fir-taps:                 513
  dac-group-delay-ms:       1
  listener-distance-m:      3
  extra-buffer-ms:          0
  display-video-latency-ms: 85
  tolerance-ms:             15
  rf-environment:           moderate

Latency budget: PASS
  Transport:                     0.000 ms
  ALSA buffer:                  16.000 ms
  CamillaDSP:                   10.667 ms
  FIR filter:                    5.333 ms
  DAC:                           1.000 ms
  Way through the air:           8.746 ms
  Extra buffer:                  0.000 ms
  Total:                        41.746 ms
  Limits:                   tv_video: PASS up to 45 ms, WARN up to 125 ms
  [PASS] total_latency: The chain takes 41.75 ms, within the 45 ms for tv_video.

Codec quality: PASS
  Codec:                    pcm_48k_24, 2304 kbps, lossless, quality lossless
  Source sample rate:       48000 Hz, not resampled
  Radio risk:               none
  [PASS] rf_stability: pcm_48k_24 does not use Bluetooth.
  [PASS] resampling: The source and the pipeline both run at 48000 Hz.

Lip-sync: PASS
  Picture delay:            85 ms
  Audio chain:              41.746356 ms
  Offset:                   -43.253644 ms, the sound is early
  Recommended DSP delay:    43.253644 ms
  Left after that:          0 ms
  ITU-R BT.1359:            undetectable (before the DSP delay)
  [PASS] lip_sync: The audio is 43.253644 ms early, which a DSP delay can correct.

Recommendations:
  - The picture is late too. Give 41.746356 ms as audio_chain_ms to the lip-sync plan, together with the picture delay of the TV, to see what is left.
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.
  - Set a delay of 43.253644 ms on all speaker channels, for example in CamillaDSP, and take it out again for other sources. Then check the lip-sync by eye and ear.

Overall: PASS
Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
exit status 0
```

The picture is slower than the sound, which is the good case: 85 - 41.746 = 43.254 ms of delay, and nothing is left.

### Where to set the delay

**Delay all speaker channels by the same amount, the subwoofer too.** Add it to the delays that are already there. If you replace those, you
lose the alignment of the speakers with each other.

In a CamillaDSP configuration that you maintain yourself, it is one `Delay` filter that runs on every output channel:

```yaml
filters:
  lipsync:
    type: Delay
    parameters:
      delay: 43.25
      unit: ms
```

**The settings of this repo have limits.** The [audio configuration](../audio-configuration.md) takes 0 to 20 ms per speaker, and that range
is meant for speaker alignment. A lip-sync delay of 43 ms does not fit in. You have other places for it:

- **The player or the TV**, if it has an audio delay setting. In mpv, a positive `--audio-delay` delays the sound, in seconds.
- **Larger buffers.** If the sound is early anyway, a larger ALSA buffer or chunk uses up the time and makes dropouts less likely.
- **A longer FIR filter**, if you wanted one. Up to the offset, it costs nothing in lip-sync.

Take the delay out again for games and for music that you play yourself. It belongs to one source and **one picture mode**.

### A projector with Bluetooth sound

The projector hangs from the ceiling, the speakers are at the front, and Bluetooth looks like the easy way around the cable:

```sh
python3 examples/latency-codec/check_av_chain.py --preset projector-bluetooth-sbc; echo "exit status $?"
```

```text
A/V Chain Check: projector-bluetooth-sbc
Projector with the sound over Bluetooth SBC

Inputs:
  transport:                bt_sbc
  codec:                    bt_sbc
  use-case:                 tv_video
  sample-rate:              48000
  alsa-period-frames:       512
  alsa-periods:             3
  chunksize:                512
  fir-taps:                 0
  dac-group-delay-ms:       1
  listener-distance-m:      4
  extra-buffer-ms:          0
  display-video-latency-ms: 60
  tolerance-ms:             15
  rf-environment:           moderate

Latency budget: FAIL
  Transport:                   220.000 ms
  ALSA buffer:                  32.000 ms
  CamillaDSP:                   21.333 ms
  FIR filter:                    0.000 ms
  DAC:                           1.000 ms
  Way through the air:          11.662 ms
  Extra buffer:                  0.000 ms
  Total:                       285.995 ms
  Limits:                   tv_video: PASS up to 45 ms, WARN up to 125 ms
  [FAIL] total_latency: The chain takes 286.00 ms, more than the maximum of 125 ms for tv_video.

Codec quality: WARN
  Codec:                    bt_sbc, 328 kbps, lossy, quality basic
  Source sample rate:       44100 Hz, resampled
  Radio risk:               low
  [PASS] rf_stability: bt_sbc should hold in a moderate radio band.
  [WARN] resampling: The source runs at 44100 Hz and the pipeline at 48000 Hz, so it has to be resampled.

Lip-sync: FAIL
  Picture delay:            60 ms
  Audio chain:              285.995141 ms
  Offset:                   225.995141 ms, the sound is late
  Recommended DSP delay:    0 ms
  Left after that:          225.995141 ms
  ITU-R BT.1359:            unacceptable (before the DSP delay)
  [FAIL] lip_sync: The audio is 225.995141 ms late, more than the tolerance of 15 ms and than the 125 ms at which ITU-R BT.1359 calls it detectable.

Recommendations:
  - The bt_sbc transport takes 220.00 ms. Switch off Bluetooth and use a wired input, or aptX Low Latency if both ends support it.
  - A DSP delay cannot advance audio. Reduce the buffering: replace Bluetooth with a wired input or aptX Low Latency, or lower the AirPlay or Snapcast buffer. Use fewer FIR taps, or an output with less latency.
  - Set the pipeline to 44100 Hz, if the DAC and all filters support that rate, or use a high-quality resampler.
  - The ALSA buffer takes 32.00 ms. Lower the ALSA period size or the number of periods in steps, and watch for underruns.
  - The picture is late too. Give 285.995141 ms as audio_chain_ms to the lip-sync plan, together with the picture delay of the TV, to see what is left.
  - Prefer aptX or LDAC if both ends support it, or a wired input.
  - Or use the A/V sync setting of the TV or player, if it can delay the picture by 225.995141 ms. A setting that delays the audio makes it worse: set that one to 0.

Overall: FAIL
Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
exit status 1
```

The sound is 226 ms late. Bluetooth alone takes 220 ms, so no buffer setting can save this chain, and a DSP delay would only make it worse.

### The same projector with a wire

```sh
python3 examples/latency-codec/check_av_chain.py --preset projector-bluetooth-sbc --transport wired_pcm --codec pcm_48k_24; echo "exit status $?"
```

```text
A/V Chain Check: projector-bluetooth-sbc
Projector with the sound over Bluetooth SBC

Inputs:
  transport:                wired_pcm   (given)
  codec:                    pcm_48k_24   (given)
  use-case:                 tv_video
  sample-rate:              48000
  alsa-period-frames:       512
  alsa-periods:             3
  chunksize:                512
  fir-taps:                 0
  dac-group-delay-ms:       1
  listener-distance-m:      4
  extra-buffer-ms:          0
  display-video-latency-ms: 60
  tolerance-ms:             15
  rf-environment:           moderate

Latency budget: WARN
  Transport:                     0.000 ms
  ALSA buffer:                  32.000 ms
  CamillaDSP:                   21.333 ms
  FIR filter:                    0.000 ms
  DAC:                           1.000 ms
  Way through the air:          11.662 ms
  Extra buffer:                  0.000 ms
  Total:                        65.995 ms
  Limits:                   tv_video: PASS up to 45 ms, WARN up to 125 ms
  [WARN] total_latency: The chain takes 66.00 ms; at most 45 ms is recommended for tv_video.

Codec quality: PASS
  Codec:                    pcm_48k_24, 2304 kbps, lossless, quality lossless
  Source sample rate:       48000 Hz, not resampled
  Radio risk:               none
  [PASS] rf_stability: pcm_48k_24 does not use Bluetooth.
  [PASS] resampling: The source and the pipeline both run at 48000 Hz.

Lip-sync: PASS
  Picture delay:            60 ms
  Audio chain:              65.995141 ms
  Offset:                   5.995141 ms, the sound is late
  Recommended DSP delay:    0 ms
  Left after that:          5.995141 ms
  ITU-R BT.1359:            undetectable (before the DSP delay)
  [PASS] lip_sync: The audio is 5.995141 ms late, within the tolerance of 15 ms.

Recommendations:
  - The ALSA buffer takes 32.00 ms. Lower the ALSA period size or the number of periods in steps, and watch for underruns.
  - The CamillaDSP takes 21.34 ms. Lower the CamillaDSP chunk size in steps, and watch the load and for underruns.
  - The way through the air takes 11.67 ms. Move the speakers closer to the listener.
  - The picture is late too. Give 65.995141 ms as audio_chain_ms to the lip-sync plan, together with the picture delay of the TV, to see what is left.
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.

Overall: WARN
Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
exit status 0
```

**The lip-sync passes: 6 ms late, which nobody sees.** The description still names Bluetooth, because it belongs to the preset. The overall
`WARN` comes only from the latency budget, which does not know about the 60 ms of the projector. You can leave this chain as it is.

If you cannot run a cable to the projector, take the sound from the **player** instead. A stick or laptop near the amplifier can feed the
speakers directly, and only the picture has to travel.

### If the sound is late

In this order:

1. **Replace Bluetooth or AirPlay with a wire.** This is almost always the largest part.
2. **Set every audio delay in the TV and the player to 0.** Many "A/V sync" settings delay the *sound*, which is the wrong direction here.
3. **Shorten or remove the linear-phase FIR filter.** Use IIR filters (normal PEQ) or a minimum-phase FIR filter instead.
4. **Lower the chunk size and the ALSA buffer** in steps. Go back one step when you hear dropouts.
5. **Delay the picture**, if the player can. In mpv, a negative `--audio-delay` does that. A slower picture mode of the TV has the same
   effect, but do not use it for games.

### Before you trust the picture delay

- **It depends on the picture mode**, the resolution and the frame rate. A game mode is much quicker than a cinema mode.
- **The optical or ARC output of a TV may already be delayed** to match the picture. If so, only what comes after the TV makes the sound late.
  Measure the finished chain instead of adding up data sheets.
- **HDMI and eARC:** this project has no such input. You need an audio extractor or a capture device, and its delay goes into
  `--extra-buffer-ms`.

## Game night

A game is harder than a film. You want the TV in game mode, so the picture is quick, and there is no slow picture left to hide the audio chain
behind. With a picture delay of 15 ms, the chain of `garage-tv-wired` is 26.75 ms late and gets a `WARN`.

Smaller buffers and no FIR filter fix that:

```sh
python3 examples/latency-codec/check_av_chain.py --preset garage-tv-wired --display-video-latency-ms 15 --alsa-period-frames 128 --alsa-periods 2 --chunksize 128 --fir-taps 0; echo "exit status $?"
```

```text
A/V Chain Check: garage-tv-wired
TV in cinema mode with a wired input, a short FIR filter and small buffers

Inputs:
  transport:                wired_pcm
  codec:                    pcm_48k_24
  use-case:                 tv_video
  sample-rate:              48000
  alsa-period-frames:       128   (given)
  alsa-periods:             2   (given)
  chunksize:                128   (given)
  fir-taps:                 0   (given)
  dac-group-delay-ms:       1
  listener-distance-m:      3
  extra-buffer-ms:          0
  display-video-latency-ms: 15   (given)
  tolerance-ms:             15
  rf-environment:           moderate

Latency budget: PASS
  Transport:                     0.000 ms
  ALSA buffer:                   5.333 ms
  CamillaDSP:                    5.333 ms
  FIR filter:                    0.000 ms
  DAC:                           1.000 ms
  Way through the air:           8.746 ms
  Extra buffer:                  0.000 ms
  Total:                        20.413 ms
  Limits:                   tv_video: PASS up to 45 ms, WARN up to 125 ms
  [PASS] total_latency: The chain takes 20.42 ms, within the 45 ms for tv_video.

Codec quality: PASS
  Codec:                    pcm_48k_24, 2304 kbps, lossless, quality lossless
  Source sample rate:       48000 Hz, not resampled
  Radio risk:               none
  [PASS] rf_stability: pcm_48k_24 does not use Bluetooth.
  [PASS] resampling: The source and the pipeline both run at 48000 Hz.

Lip-sync: PASS
  Picture delay:            15 ms
  Audio chain:              20.413022 ms
  Offset:                   5.413022 ms, the sound is late
  Recommended DSP delay:    0 ms
  Left after that:          5.413022 ms
  ITU-R BT.1359:            undetectable (before the DSP delay)
  [PASS] lip_sync: The audio is 5.413022 ms late, within the tolerance of 15 ms.

Recommendations:
  - The picture is late too. Give 20.413022 ms as audio_chain_ms to the lip-sync plan, together with the picture delay of the TV, to see what is left.
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.

Overall: PASS
Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
exit status 0
```

- **Do not slow down the picture to match the sound.** You would feel it in the controller.
- **No Bluetooth speakers or headphones**, except aptX Low Latency on both ends. In a rhythm game even that is noticeable: use a wire.
- **Use the calibration of the game**, if it has one. Rhythm games usually do. Do it last, after the chain is final.
- **Test the small buffers for an hour before the guests come.** An underrun in the middle of a match is worse than 10 ms more delay.
- Keep two sets of settings: one for games without a delay, and one for films with it.

## Live monitoring: instruments and DJ practice

Hearing yourself is the hardest case. Up to 10 ms passes, up to 20 ms warns, and above that it fails. For comparison, 3 m of air alone take
8.75 ms.

```sh
python3 examples/latency-codec/check_av_chain.py --preset live-instrument-monitor; echo "exit status $?"
```

```text
A/V Chain Check: live-instrument-monitor
Instrument through a wired interface to a near speaker, with very small buffers

Inputs:
  transport:                wired_pcm
  codec:                    pcm_48k_24
  use-case:                 live_monitor
  sample-rate:              48000
  alsa-period-frames:       64
  alsa-periods:             2
  chunksize:                64
  fir-taps:                 0
  dac-group-delay-ms:       0.5
  listener-distance-m:      0.8
  extra-buffer-ms:          0
  rf-environment:           clean

Latency budget: PASS
  Transport:                     0.000 ms
  ALSA buffer:                   2.667 ms
  CamillaDSP:                    2.667 ms
  FIR filter:                    0.000 ms
  DAC:                           0.500 ms
  Way through the air:           2.332 ms
  Extra buffer:                  0.000 ms
  Total:                         8.166 ms
  Limits:                   live_monitor: PASS up to 10 ms, WARN up to 20 ms
  [PASS] total_latency: The chain takes 8.17 ms, within the 10 ms for live_monitor.

Codec quality: PASS
  Codec:                    pcm_48k_24, 2304 kbps, lossless, quality lossless
  Source sample rate:       48000 Hz, not resampled
  Radio risk:               none
  [PASS] rf_stability: pcm_48k_24 does not use Bluetooth.
  [PASS] resampling: The source and the pipeline both run at 48000 Hz.

Lip-sync: SKIPPED
  [SKIPPED] lip_sync: No picture delay is given. Use --display-video-latency-ms to check it.

Recommendations:
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.

Overall: PASS
Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
exit status 0
```

**The way in is not counted.** The budget starts after the input. For a guitar or a microphone, add the capture side of the interface with
`--extra-buffer-ms`. With an assumed 5 ms, the same chain takes 13.17 ms and warns.

### When it gets too slow

The same chain with ordinary buffers, 3 periods of 256 frames and a chunk size of 512:

```sh
python3 examples/latency-codec/check_av_chain.py --preset live-instrument-monitor --alsa-period-frames 256 --alsa-periods 3 --chunksize 512; echo "exit status $?"
```

```text
A/V Chain Check: live-instrument-monitor
Instrument through a wired interface to a near speaker, with very small buffers

Inputs:
  transport:                wired_pcm
  codec:                    pcm_48k_24
  use-case:                 live_monitor
  sample-rate:              48000
  alsa-period-frames:       256   (given)
  alsa-periods:             3   (given)
  chunksize:                512   (given)
  fir-taps:                 0
  dac-group-delay-ms:       0.5
  listener-distance-m:      0.8
  extra-buffer-ms:          0
  rf-environment:           clean

Latency budget: FAIL
  Transport:                     0.000 ms
  ALSA buffer:                  16.000 ms
  CamillaDSP:                   21.333 ms
  FIR filter:                    0.000 ms
  DAC:                           0.500 ms
  Way through the air:           2.332 ms
  Extra buffer:                  0.000 ms
  Total:                        40.166 ms
  Limits:                   live_monitor: PASS up to 10 ms, WARN up to 20 ms
  [FAIL] total_latency: The chain takes 40.17 ms, more than the maximum of 20 ms for live_monitor.

Codec quality: PASS
  Codec:                    pcm_48k_24, 2304 kbps, lossless, quality lossless
  Source sample rate:       48000 Hz, not resampled
  Radio risk:               none
  [PASS] rf_stability: pcm_48k_24 does not use Bluetooth.
  [PASS] resampling: The source and the pipeline both run at 48000 Hz.

Lip-sync: SKIPPED
  [SKIPPED] lip_sync: No picture delay is given. Use --display-video-latency-ms to check it.

Recommendations:
  - The CamillaDSP takes 21.34 ms. Lower the CamillaDSP chunk size in steps, and watch the load and for underruns.
  - The ALSA buffer takes 16.00 ms. Lower the ALSA period size or the number of periods in steps, and watch for underruns.
  - If the chain cannot be made quick enough, monitor in hardware instead, with the direct monitoring of the interface or a mixer.
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.

Overall: FAIL
Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
exit status 1
```

40 ms is fine for a film and hopeless for a guitar.

### What to do

1. **Use hardware direct monitoring.** Many audio interfaces pass the input straight to the headphones, past the computer. A small mixer does the
   same. Then the delay of the chain does not matter while you play, and you can keep the large, safe buffers.
2. **If you direct-monitor, mute your own channel in the computer.** Otherwise you hear yourself twice, which sounds hollow or like an echo.
3. **If you must go through CamillaDSP, keep everything small:** periods of 64, two of them, and chunks of 64. Such small buffers underrun
   easily, so close everything else on that computer and test it for a long time.
4. **No linear-phase FIR filter.** 1025 taps already take 10.67 ms, which is the whole budget. IIR filters are fine.
5. **Headphones or a near speaker.** Each metre costs 2.92 ms. For headphones, give `--listener-distance-m 0`.
6. **Never Bluetooth.** Even aptX Low Latency takes 40 ms, twice the maximum.

**For DJ practice,** the delay between your hand and the cue is what counts. Plug the headphones into the controller or mixer, and put a booth speaker
near you on its own analogue output. The main speakers can then be later. **Do not beatmatch by ear against speakers that run through a long
chain** while the cue in your headphones does not: the two are apart by the whole delay.

**Playing along with a stream** works at any transport delay, as long as you hear yourself directly. The backing track may be 2 seconds late,
because you follow what you hear.

## Streaming music

AirPlay, Spotify Connect and Snapcast buffer on purpose. The reserve bridges gaps in the Wi-Fi, and in Snapcast it also keeps the rooms together.
**For music that is the right trade:** you have nothing to compare the sound with, so 400 ms are only a slower reaction to "play".

The same buffer makes them useless in the other two cases. A film shows the lips a quarter of a second or more before the voice, and your own
guitar comes back as an echo.

```sh
python3 examples/latency-codec/check_av_chain.py --preset airplay-music-party; echo "exit status $?"
```

```text
A/V Chain Check: airplay-music-party
Music over realtime AirPlay 2 with a long FIR filter, resampled to 48 kHz

Inputs:
  transport:                airplay2
  codec:                    alac_airplay
  use-case:                 music
  sample-rate:              48000
  alsa-period-frames:       1024
  alsa-periods:             4
  chunksize:                1024
  fir-taps:                 4097
  dac-group-delay-ms:       1
  listener-distance-m:      5
  extra-buffer-ms:          0
  rf-environment:           moderate

Latency budget: PASS
  Transport:                   250.000 ms
  ALSA buffer:                  85.333 ms
  CamillaDSP:                   42.667 ms
  FIR filter:                   42.667 ms
  DAC:                           1.000 ms
  Way through the air:          14.577 ms
  Extra buffer:                  0.000 ms
  Total:                       436.244 ms
  Limits:                   music: PASS up to 500 ms, WARN up to 2500 ms
  [PASS] total_latency: The chain takes 436.25 ms, within the 500 ms for music.

Codec quality: WARN
  Codec:                    alac_airplay, 900 kbps, lossless, quality lossless
  Source sample rate:       44100 Hz, resampled
  Radio risk:               none
  [PASS] rf_stability: alac_airplay does not use Bluetooth.
  [WARN] resampling: The source runs at 44100 Hz and the pipeline at 48000 Hz, so it has to be resampled.

Lip-sync: SKIPPED
  [SKIPPED] lip_sync: No picture delay is given. Use --display-video-latency-ms to check it.

Recommendations:
  - Set the pipeline to 44100 Hz, if the DAC and all filters support that rate, or use a high-quality resampler.
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.

Overall: WARN
Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
exit status 0
```

436 ms pass for music, even with 4097 FIR taps: for music, a long linear-phase filter is no problem. The `WARN` is only about resampling
from 44.1 to 48 kHz.

### Without resampling

`--sample-rate` sets the rate of the whole pipeline:

```sh
python3 examples/latency-codec/check_av_chain.py --preset airplay-music-party --sample-rate 44100; echo "exit status $?"
```

```text
A/V Chain Check: airplay-music-party
Music over realtime AirPlay 2 with a long FIR filter, resampled to 48 kHz

Inputs:
  transport:                airplay2
  codec:                    alac_airplay
  use-case:                 music
  sample-rate:              44100   (given)
  alsa-period-frames:       1024
  alsa-periods:             4
  chunksize:                1024
  fir-taps:                 4097
  dac-group-delay-ms:       1
  listener-distance-m:      5
  extra-buffer-ms:          0
  rf-environment:           moderate

Latency budget: PASS
  Transport:                   250.000 ms
  ALSA buffer:                  92.880 ms
  CamillaDSP:                   46.440 ms
  FIR filter:                   46.440 ms
  DAC:                           1.000 ms
  Way through the air:          14.577 ms
  Extra buffer:                  0.000 ms
  Total:                       451.337 ms
  Limits:                   music: PASS up to 500 ms, WARN up to 2500 ms
  [PASS] total_latency: The chain takes 451.34 ms, within the 500 ms for music.

Codec quality: PASS
  Codec:                    alac_airplay, 900 kbps, lossless, quality lossless
  Source sample rate:       44100 Hz, not resampled
  Radio risk:               none
  [PASS] rf_stability: alac_airplay does not use Bluetooth.
  [PASS] resampling: The source and the pipeline both run at 44100 Hz.

Lip-sync: SKIPPED
  [SKIPPED] lip_sync: No picture delay is given. Use --display-video-latency-ms to check it.

Recommendations:
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.

Overall: PASS
Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
exit status 0
```

Now it passes. The delay grew by 15 ms, because the same buffers last longer at 44.1 kHz. In practice, change the rate only if the DAC supports
it and you have made the FIR filters for it. **This repo runs its pipeline at 48 kHz**, and good resampling is fine.

### Source by source

- **Bluetooth:** good for a guest with a phone. The codec is negotiated, so a phone and a receiver that both advertise LDAC can still end up
  on SBC. Look at what the link really uses.
- **AirPlay 2:** lossless and stable. In buffered mode it reacts about 2 seconds late, which is normal. The stack
  [includes no AirPlay receiver](architecture-and-safety.md), so you need a separate one that feeds the chain.
- **Spotify Connect:** 320 kbps and about a quarter of a second to react. For the setup, see [Spotify](../spotify.md).
- **Snapcast:** do not lower its buffer below what the network needs. Work that out with the
  [jitter buffer check](../network-audio-advisor.md#jitter-buffer) first.
- **Several rooms:** every room needs the same total delay. That is a job for the [zone sync planner](../zone-sync.md). It counts one chunk
  and other transport values, so its totals differ from those here.

## Measure it

Nominal values help you choose. For the last 50 ms you have to measure.

### Look up what you really use

While something plays, ALSA shows its real buffers:

```sh
cat /proc/asound/card*/pcm*p/sub*/hw_params
```

Enter `period_size` as `--alsa-period-frames`, and `buffer_size` divided by `period_size` as `--alsa-periods`. The rate is in the same output.
The chunk size is `chunksize` in the CamillaDSP configuration.

### Film the screen

1. Play a clip with a flash and a click at the same moment. Many "A/V sync test" videos have one. Use the source, the picture mode and the
   input that you really use.
2. Film the screen in slow motion **from your seat**, with sound. Then the way through the air is included. At 240 frames per second, one frame
   is 4.2 ms.
3. Step through the video, and count the frames from the flash to the click. Repeat it five times and take the middle value.
4. **Check the phone too:** film a hand clap from close by. If the clap is not together in the recording, subtract that error.

The result is the offset itself: click after the flash means late sound, click before it means early sound. If the sound is 40 ms early, set 40 ms
of delay, then film it again.

### Enter a measured transport

If you know the real delay of your transport, use `wired_pcm` with the measured value as `--extra-buffer-ms`, so that the nominal value does not
count too. With a Bluetooth codec, the script then prints a note that the two do not belong together. That is expected here. For aptX HD
measured at 150 ms, the options are:

```text
--transport wired_pcm --extra-buffer-ms 150 --codec bt_aptx_hd
```

A measurement of the whole chain already contains the ALSA buffer, CamillaDSP and the air. **Do not add it on top of them.** Compare it with the
total instead.

If the offset changes slowly during a film, the cause is clock drift and not a fixed delay. No delay setting fixes that. The two ends need a common clock
or rate matching.

## JSON for scripts

`--json` gives the same result for programs, with the full reports of the advisor. The exit status is the same.

```sh
python3 examples/latency-codec/check_av_chain.py --preset live-instrument-monitor --json
```

```json
{
  "schema_version": 1,
  "preset": "live-instrument-monitor",
  "description": "Instrument through a wired interface to a near speaker, with very small buffers",
  "applied": false,
  "live_sound_changed": false,
  "overall_status": "PASS",
  "exit_code": 0,
  "overrides": {},
  "audit_status": "PASS",
  "audit_agrees": true,
  "sections": {
    "latency": {
      "status": "PASS",
      "message": "The latency section passes.",
      "inputs": {
        "transport": "wired_pcm",
        "sample_rate_hz": 48000,
        "alsa_period_frames": 64,
        "alsa_periods": 2,
        "dsp_chunksize": 64,
        "fir_taps": 0,
        "dac_group_delay_ms": 0.5,
        "listener_distance_m": 0.8,
        "extra_buffer_ms": 0.0,
        "use_case": "live_monitor"
      },
      "report": {
        "schema_version": 1,
        "kind": "chain_latency",
        "applied": false,
        "live_sound_changed": false,
        "ok": true,
        "status": "pass",
        "verdict": "pass",
        "stages": {
          "transport": 0.0,
          "alsa_buffer": 2.666667,
          "camilladsp": 2.666667,
          "fir": 0.0,
          "dac_group_delay": 0.5,
          "acoustic_flight": 2.332362,
          "extra_buffer": 0.0
        },
        "total_ms": 8.165695,
        "use_case": "live_monitor",
        "thresholds": {
          "pass_ms": 10.0,
          "warn_ms": 20.0
        },
        "inputs": {
          "transport": "wired_pcm",
          "sample_rate_hz": 48000,
          "alsa_period_frames": 64,
          "alsa_periods": 2,
          "dsp_chunksize": 64,
          "fir_taps": 0,
          "dac_group_delay_ms": 0.5,
          "listener_distance_m": 0.8,
          "extra_buffer_ms": 0.0,
          "use_case": "live_monitor"
        },
        "checks": [
          {
            "name": "total_latency",
            "status": "pass",
            "message": "The chain takes 8.17 ms, within the 10 ms for live_monitor."
          }
        ],
        "issues": [],
        "recommendations": [],
        "warnings": [],
        "violations": [],
        "safety_note": "Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync."
      }
    },
    "codec": {
      "status": "PASS",
      "message": "The codec section passes.",
      "inputs": {
        "codec": "pcm_48k_24",
        "pipeline_sample_rate_hz": 48000,
        "rf_environment": "clean"
      },
      "report": {
        "schema_version": 1,
        "kind": "codec_quality",
        "applied": false,
        "live_sound_changed": false,
        "ok": true,
        "status": "pass",
        "verdict": "pass",
        "codec": "pcm_48k_24",
        "bitrate_kbps": 2304,
        "lossless": true,
        "quality_tier": "lossless",
        "source_sample_rate_hz": 48000,
        "resampling_required": false,
        "rf_risk": "none",
        "upgrade_recommendation": "No better codec is needed: this is lossless.",
        "inputs": {
          "codec": "pcm_48k_24",
          "pipeline_sample_rate_hz": 48000,
          "rf_environment": "clean"
        },
        "checks": [
          {
            "name": "rf_stability",
            "status": "pass",
            "message": "pcm_48k_24 does not use Bluetooth."
          },
          {
            "name": "resampling",
            "status": "pass",
            "message": "The source and the pipeline both run at 48000 Hz."
          }
        ],
        "issues": [],
        "recommendations": [
          "If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal."
        ],
        "warnings": [],
        "violations": [],
        "safety_note": "Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync."
      }
    },
    "lip_sync": {
      "status": "SKIPPED",
      "message": "This section is not given.",
      "inputs": null,
      "report": null
    }
  },
  "notes": [],
  "recommendations": [
    "If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal."
  ],
  "safety_note": "Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync."
}
```

Use `overall_status` and `exit_code` for a decision, and `sections.latency.report.stages` to see where the time goes.
`sections.lip_sync.report` is `null` without a picture delay.

## Invalid input

A value out of range is refused, before anything is judged:

```sh
python3 examples/latency-codec/check_av_chain.py --preset garage-tv-wired --chunksize 0; echo "exit status $?"
```

```text
error: --chunksize: must be a whole number from 1 to 65536
exit status 2
```

So is an option that does not fit. This preset has no picture, so a lip-sync tolerance alone means nothing:

```sh
python3 examples/latency-codec/check_av_chain.py --preset live-instrument-monitor --tolerance-ms 10; echo "exit status $?"
```

```text
error: --tolerance-ms: the preset live-instrument-monitor has no picture, so give --display-video-latency-ms too
exit status 2
```

## All options

| Option | Meaning |
|---|---|
| `--preset` | The chain to start from: `garage-tv-wired`, `projector-bluetooth-sbc`, `live-instrument-monitor` or `airplay-music-party` |
| `--list-presets` | Lists the presets with their verdicts. Give this or `--preset` |
| `--format`, `--json` | `table` (default) or `json`. `--json` is the same as `--format json` |
| `--help` | Shows all options |
| **Replace a value of the preset** | |
| `--transport` | How the sound arrives, from the [table of delays](#delay) |
| `--codec` | Codec of the source or link, from the [table of codecs](#quality) |
| `--use-case` | `music`, `tv_video` or `live_monitor`. Sets the latency limits |
| `--sample-rate` | Rate of the whole pipeline, 8000 to 384000 Hz. Used for the buffers and for the resampling check |
| `--alsa-period-frames`, `--alsa-periods` | Frames of one ALSA period, 1 to 65536; number of periods, 1 to 64 |
| `--chunksize` | Chunk size of CamillaDSP, 1 to 65536 |
| `--fir-taps` | Taps of a linear-phase FIR filter, 0 to 1048576. 0 for none |
| `--dac-group-delay-ms` | Delay of the DAC, 0 to 100 ms |
| `--listener-distance-m` | From the speaker to the listener, 0 to 1000 m. 0 for headphones |
| `--extra-buffer-ms` | Any other delay in the chain, 0 to 60000 ms |
| `--display-video-latency-ms` | Picture delay of the TV or projector, 0 to 5000 ms. Turns the lip-sync check on |
| `--tolerance-ms` | Lip-sync tolerance, 0.001 to 500 ms, default 15. Needs a picture delay |
| `--rf-environment` | `clean`, `moderate` or `congested`. Judged for Bluetooth codecs |

The recommended DSP delay is not part of the total. If you add it with `--extra-buffer-ms` to check the corrected lip-sync, it also counts against the
latency limits.

**Keep the default tolerance.** Sound that is late within the tolerance passes, so a wide one hides the problem instead of fixing it.

## From Python

The script is a thin layer over four functions. Each takes one dict and returns one:

| Function | Required fields | Optional fields (default) |
|---|---|---|
| `budget_chain_latency(spec)` | `transport` | `sample_rate_hz` (48000), `alsa_period_frames` (256), `alsa_periods` (3), `dsp_chunksize` (512), `fir_taps` (0), `dac_group_delay_ms` (1), `listener_distance_m` (3), `extra_buffer_ms` (0), `use_case` (`music`) |
| `evaluate_codec_quality(spec)` | `codec` | `pipeline_sample_rate_hz` (48000), `rf_environment` (`moderate`) |
| `plan_av_lip_sync_delay(spec)` | `tv_video_delay_ms`, `audio_chain_ms` | `tolerance_ms` (15) |
| `audit_latency_codec_plan(spec)` | At least one of `latency`, `codec`, `lip_sync`, each a spec for the function above | |

Run the examples from the root of the checkout with `PYTHONPATH=. python3`. The block after each one is its output.

### Budget first, then lip-sync

`total_ms` of the budget is the `audio_chain_ms` of the lip-sync plan:

```python
from garage_audio.latency_codec_advisor import budget_chain_latency, evaluate_codec_quality, plan_av_lip_sync_delay

budget = budget_chain_latency({
    'transport': 'wired_pcm', 'sample_rate_hz': 48000, 'alsa_period_frames': 256, 'alsa_periods': 3,
    'dsp_chunksize': 256, 'fir_taps': 513, 'dac_group_delay_ms': 1.0, 'listener_distance_m': 3.0,
    'extra_buffer_ms': 0.0, 'use_case': 'tv_video'})
print(budget['status'], budget['total_ms'], budget['thresholds'])
print(budget['stages'])

for mode, picture in {'game mode': 15, 'cinema mode': 85}.items():
    plan = plan_av_lip_sync_delay({'tv_video_delay_ms': picture, 'audio_chain_ms': budget['total_ms']})
    print(mode, plan['status'], plan['direction'], plan['offset_ms'], 'delay', plan['recommended_dsp_delay_ms'],
          'left', plan['residual_offset_ms'], plan['bt1359_status'])

for band in ('clean', 'moderate', 'congested'):
    codec = evaluate_codec_quality({'codec': 'bt_ldac_990', 'pipeline_sample_rate_hz': 96000, 'rf_environment': band})
    print(band, codec['status'], codec['rf_risk'], codec['bitrate_kbps'], 'kbps', codec['quality_tier'])
```

```text
pass 41.746356 {'pass_ms': 45.0, 'warn_ms': 125.0}
{'transport': 0.0, 'alsa_buffer': 16.0, 'camilladsp': 10.666667, 'fir': 5.333333, 'dac_group_delay': 1.0, 'acoustic_flight': 8.746356, 'extra_buffer': 0.0}
game mode warn audio_late 26.746356 delay 0.0 left 26.746356 undetectable
cinema mode pass audio_early -43.253644 delay 43.253644 left 0.0 undetectable
clean pass low 990 kbps high
moderate warn medium 990 kbps high
congested fail high 990 kbps high
```

### Audit a whole plan

```python
from garage_audio.latency_codec_advisor import audit_latency_codec_plan

plan = {
    'latency': {'transport': 'bt_sbc', 'use_case': 'tv_video'},
    'codec': {'codec': 'bt_sbc', 'rf_environment': 'congested'},
    'lip_sync': {'tv_video_delay_ms': 60, 'audio_chain_ms': 267.079689},
}
audit = audit_latency_codec_plan(plan)
print(audit['ok'], audit['status'])
for check in audit['checks']:
    print(check['name'], check['status'])
print('First:', audit['recommendations'][0])
```

```text
False fail
structure pass
latency fail
codec warn
lip_sync fail
First: The bt_sbc transport takes 220.00 ms. Switch off Bluetooth and use a wired input, or aptX Low Latency if both ends support it.
```

- **The audit never raises.** The other three raise `LatencyCodecAdvisorError`, a `ValueError` with a stable `code`, for an invalid value or an
  unknown field.
- **The audit does not compare the sections.** It does not notice if `audio_chain_ms` is not the total of `latency`, or if the codec does not
  belong to the transport. Copy the new total over whenever you change the chain. The script does that for you.
- Every report has `"applied": false`: nothing is ever set for you.

The [advisor page](../latency-codec-advisor.md) lists every field of the results and all errors.

## What the script does not know

- The buffers that a device really uses, and the codec that a Bluetooth link settled on.
- The true picture delay of your TV, and whether the TV already delays its audio output.
- The input side of a capture, plugins and the DSP inside active speakers, unless you give them as `--extra-buffer-ms`.
- Whether your computer can keep up with a small buffer. You only find out by playing for a long time.
- Clock drift, and dropouts of the network.

More under the [limitations of the advisor](../latency-codec-advisor.md#limitations).

## Run the tests

```sh
python3 -m unittest examples/latency-codec/test_av_chain.py -v
```

They play nothing and use no network.

## Where next

- [Latency and codec advisor](../latency-codec-advisor.md): all formulas, fields and limits
- [Zone sync planner](../zone-sync.md): the same delay in every room
- [Network audio, Wi-Fi RF and jitter-buffer tuning](network-audio-and-wifi-tuning.md): dropouts, and the smallest safe buffer
- [Headphone monitoring and nearfield workbench](headphone-and-workbench-monitoring.md): safe levels for practice on headphones
- [Audio configuration](../audio-configuration.md): speaker delays and filters of this repo
