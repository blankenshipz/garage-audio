# Bluetooth, AirPlay and Wired: Latency and Codec Guide

The TV over the workbench shows a hammer hitting a nail, and you hear it half a second later. The playlist from the same phone sounds fine. The
guitar through the same speakers is unplayable. All three have the same cause: **every link and every buffer costs time, and each job forgives a
different amount of it.** This guide helps you choose between Bluetooth, AirPlay and a wire, and shows what CamillaDSP adds on top.

> **All delays here are nominal planning figures, not measurements.** Real devices differ, Bluetooth ones by 100 ms and more. The presets are
> illustrative examples and not your garage. [Measure](#measure-it) before you buy, rebuild or blame anything.

| You want to | Go to |
|---|---|
| Choose a link now | [Pick the transport by the job](#pick-the-transport-by-the-job) |
| Know why Bluetooth ruins the TV | [The garage TV over Bluetooth SBC](#the-garage-tv-over-bluetooth-sbc) |
| Understand the 2 seconds of AirPlay | [AirPlay: 2 seconds or a quarter of one](#airplay-2-seconds-or-a-quarter-of-one) |
| See what chunks and FIR taps cost | [What CamillaDSP adds](#what-camilladsp-adds) |
| Compare SBC, AAC, aptX, LDAC, ALAC and PCM | [Codecs: quality, bitrate and radio](#codecs-quality-bitrate-and-radio) |
| Check your own chain | [Use the auditor](#use-the-auditor) |
| Know how far to trust the result | [What the auditor does not check](#what-the-auditor-does-not-check) |

| File | What it is |
|---|---|
| [`audit_latency_chain.py`](../../examples/latency-codec/audit_latency_chain.py) | The auditor used here. Read-only, standard library only, no network; it plays and applies nothing |
| [`test_latency_chain.py`](../../examples/latency-codec/test_latency_chain.py) | Its tests |
| [Latency and codec advisor](../latency-codec-advisor.md) | The reference for `garage_audio.latency_codec_advisor`, which does all the judging |
| [AV lip-sync and codec latency guide](av-lipsync-and-codec-latency.md) | Related guide with another script, `check_av_chain.py`. Go there for lip-sync, gaming and live monitoring in depth |

## Safety first

- **Turn the volume down before you change a buffer, a sample rate or a filter.** An underrun or a wrong rate can click or play loudly.
- **Change one thing at a time**, and listen for dropouts at low volume before the next change.
- **A live microphone near speakers can feed back**, and that gets very loud very quickly. Start with its level all the way down, keep it behind
  the speakers, and prefer headphones. Low latency does not prevent feedback.
- **Turn headphones down before you put them on**, and again after changing the source or the codec. Do not turn the cue up to beat shop noise;
  see [the headphone guide](headphone-and-workbench-monitoring.md#safety-first).
- **Do not wear headphones that hide a running machine or a person calling you.**

The auditor itself changes nothing. The settings you change because of it do.

## Pick the transport by the job

| Job | First choice | Can work | Avoid |
|---|---|---|---|
| Music while you work | Whatever is reliable: AirPlay, Spotify Connect, LDAC at 330 kbps, a wire | Buffered AirPlay or Snapcast, if slow controls do not bother you | LDAC at 990 kbps in a busy radio band |
| Sports, TV, films | Optical S/PDIF or another wire from the TV | aptX Low Latency, if **both** ends support it | Bluetooth SBC and AAC, AirPlay beside an HDMI picture |
| Games | A wire, the TV in game mode, no long FIR filter | aptX Low Latency | Every other wireless link |
| Guitar, keys, microphone | A wired interface with direct monitoring | Wired through CamillaDSP, with very small buffers and IIR filters only | All Bluetooth and AirPlay, linear-phase FIR |
| DJ cueing | The headphone output of the mixer or controller | The same small wired chain | Bluetooth headphones |

The reason is how much delay the advisor accepts for each `--use-case`:

| `--use-case` | PASS up to | WARN up to | What gives the delay away |
|---|---|---|---|
| `music` | 500 ms | 2500 ms | Only play, pause and skip |
| `tv_video` | 45 ms | 125 ms | Lips, bat and ball, the hammer |
| `live_monitor` | 10 ms | 20 ms | Your own hands |

And this is what each link uses up before ALSA, CamillaDSP, the DAC and the air get their turn:

| `--transport` | What it is | Nominal delay |
|---|---|---|
| `wired_pcm` | Optical S/PDIF, USB, HDMI audio, analog line | 0 ms |
| `bt_aptx_ll` | Bluetooth aptX Low Latency | 40 ms |
| `bt_aac` | Bluetooth AAC | 200 ms |
| `bt_ldac` | Bluetooth LDAC, at any bitrate | 200 ms |
| `spotify_connect` | Spotify Connect | 200 ms |
| `bt_sbc` | Bluetooth SBC | 220 ms |
| `airplay2` | AirPlay 2, realtime | 250 ms |
| `snapcast` | Snapcast with its default buffer | 1000 ms |
| `airplay2_buffered` | AirPlay 2, buffered; also stands in for AirPlay 1 | 2000 ms |

Put the two tables together, and most of the choice is made: **only a wire fits `live_monitor`, and only a wire or aptX Low Latency can fit
`tv_video`.** For music nearly everything fits, so choose by reliability and convenience.

### Four garages

- **Saturday match while you change the oil.** You look up now and then, and hear the crowd before or after the goal. Run an optical cable from
  the TV. There is nothing to pair, and no radio to be disturbed.
- **Paint day with a long playlist.** Nobody watches lips. AirPlay or LDAC at 330 kbps is fine, and pausing a little late does no harm.
- **Console corner.** Your thumb is the reference, and delay of the picture counts too. Game mode first, then a wire, then small buffers.
- **Band practice or a DJ set.** Keep the player's own sound out of every radio link. The crowd can wait 20 ms; the performer cannot.

## The garage TV over Bluetooth SBC

Why does it go wrong when phones do it every day?

1. **The link is late.** The sender encodes blocks of sound, the radio repeats lost packets, and the receiver keeps a buffer so that you do not
   hear those repeats. The advisor plans 220 ms for SBC, which is already above the 125 ms at which `tv_video` fails.
2. **The TV does not wait.** A phone that plays video itself can hold its picture back for the headphones. A TV that sends sound to some receiver
   in front of CamillaDSP cannot know what comes after it.
3. **The DSP comes on top.** Neither the TV nor the Bluetooth receiver knows about your ALSA and CamillaDSP buffers.
4. **It can move.** The delay may change after a reconnect, with another codec, or when a receiver refills its buffer after a dropout. Two clocks
   that are not synchronized let it creep too, or end in clicks. That is why the lips can fit on Monday and miss on Tuesday. The auditor sees only
   the fixed part; for clocks see [the sample rate and clock guide](sample-rate-and-clock-sync-guide.md#two-clocks-periodic-clicks-and-pops).

Here is that TV with a music-sized DSP buffer:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset sbc-tv-huge-chunks; echo "exit status $?"
```

```text
Latency Chain Audit: sbc-tv-huge-chunks
Garage TV with the sound over Bluetooth SBC and a large CamillaDSP buffer (illustrative example values)

Inputs
  --transport                 bt_sbc
  --codec                     bt_sbc
  --use-case                  tv_video
  --sample-rate               44100
  --alsa-period-frames        1024
  --alsa-periods              4
  --chunksize                 4096
  --fir-taps                  0
  --dac-group-delay-ms        0.7
  --listener-distance-m       3.5
  --extra-buffer-ms           0
  --rf-environment            moderate
  --display-video-latency-ms  70
  --tolerance-ms              15

Latency: FAIL
  Transport                  220.000 ms
  ALSA buffer                 92.880 ms
  CamillaDSP chunks          185.760 ms
  FIR filter                   0.000 ms
  DAC group delay              0.700 ms
  Air to the ear              10.204 ms
  Extra buffer                 0.000 ms
  -------------------------------------
  Total                      509.544 ms
  Limits                tv_video: PASS up to 45 ms, WARN up to 125 ms, else FAIL
  [FAIL] total_latency: The chain takes 509.55 ms, more than the maximum of 125 ms for tv_video.

Codec: PASS
  Codec                 bt_sbc, lossy, quality tier basic
  Bitrate               328 kbps (nominal)
  Source rate           44100 Hz, not resampled
  Radio risk            low
  [PASS] rf_stability: bt_sbc should hold in a moderate radio band.
  [PASS] resampling: The source and the pipeline both run at 44100 Hz.

Lip-sync: FAIL
  Picture delay         70 ms
  Audio chain           509.543537 ms
  Offset                439.543537 ms, the audio is late
  Recommended delay     0 ms in the DSP
  Offset after that     439.543537 ms
  ITU-R BT.1359         unacceptable (without the recommended delay)
  [FAIL] lip_sync: The audio is 439.543537 ms late, more than the tolerance of 15 ms and than the 125 ms at which ITU-R BT.1359 calls it detectable.

Cross-checks: PASS, the audit and the single functions of the advisor agree

Notes
  - These are planning figures from nominal and stated values, not measurements. Real devices differ, Bluetooth ones by 100 ms and more.

Recommendations
  - The bt_sbc transport takes 220.00 ms. Switch off Bluetooth and use a wired input, or aptX Low Latency if both ends support it.
  - A DSP delay cannot advance audio. Reduce the buffering: replace Bluetooth with a wired input or aptX Low Latency, or lower the AirPlay or Snapcast buffer. Use fewer FIR taps, or an output with less latency.
  - The CamillaDSP takes 185.76 ms. Lower the CamillaDSP chunk size in steps, and watch the load and for underruns.
  - The ALSA buffer takes 92.88 ms. Lower the ALSA period size or the number of periods in steps, and watch for underruns.
  - The picture is late too. Give 509.543537 ms as audio_chain_ms to the lip-sync plan, together with the picture delay of the TV, to see what is left.
  - Prefer aptX or LDAC if both ends support it, or a wired input.
  - Or use the A/V sync setting of the TV or player, if it can delay the picture by 439.543537 ms. A setting that delays the audio makes it worse: set that one to 0.

Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
Overall: FAIL
exit status 1
```

Read it from the top. The link takes 220 ms, but **the chunks and the ALSA buffer together take even more, 278.640 ms**. A better Bluetooth codec
alone would not save this chain. A DSP delay would not either: it holds sound back, and this sound is already late.

### The same TV with a wire

Swap the link, use 48 kHz and make the chunks smaller. Options replace single values of a preset and are marked `(given)`:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset sbc-tv-huge-chunks --transport wired_pcm --codec pcm_48k_24 --sample-rate 48000 --chunksize 256; echo "exit status $?"
```

```text
Latency Chain Audit: sbc-tv-huge-chunks
Garage TV with the sound over Bluetooth SBC and a large CamillaDSP buffer (illustrative example values)

Inputs
  --transport                 wired_pcm  (given)
  --codec                     pcm_48k_24  (given)
  --use-case                  tv_video
  --sample-rate               48000  (given)
  --alsa-period-frames        1024
  --alsa-periods              4
  --chunksize                 256  (given)
  --fir-taps                  0
  --dac-group-delay-ms        0.7
  --listener-distance-m       3.5
  --extra-buffer-ms           0
  --rf-environment            moderate
  --display-video-latency-ms  70
  --tolerance-ms              15

Latency: WARN
  Transport                    0.000 ms
  ALSA buffer                 85.333 ms
  CamillaDSP chunks           10.667 ms
  FIR filter                   0.000 ms
  DAC group delay              0.700 ms
  Air to the ear              10.204 ms
  Extra buffer                 0.000 ms
  -------------------------------------
  Total                      106.904 ms
  Limits                tv_video: PASS up to 45 ms, WARN up to 125 ms, else FAIL
  [WARN] total_latency: The chain takes 106.91 ms; at most 45 ms is recommended for tv_video.

Codec: PASS
  Codec                 pcm_48k_24, lossless, quality tier lossless
  Bitrate               2304 kbps (nominal)
  Source rate           48000 Hz, not resampled
  Radio risk            none
  [PASS] rf_stability: pcm_48k_24 does not use Bluetooth.
  [PASS] resampling: The source and the pipeline both run at 48000 Hz.

Lip-sync: WARN
  Picture delay         70 ms
  Audio chain           106.904082 ms
  Offset                36.904082 ms, the audio is late
  Recommended delay     0 ms in the DSP
  Offset after that     36.904082 ms
  ITU-R BT.1359         undetectable (without the recommended delay)
  [WARN] lip_sync: The audio is 36.904082 ms late, more than the tolerance of 15 ms.

Cross-checks: PASS, the audit and the single functions of the advisor agree

Notes
  - These are planning figures from nominal and stated values, not measurements. Real devices differ, Bluetooth ones by 100 ms and more.

Recommendations
  - The ALSA buffer takes 85.34 ms. Lower the ALSA period size or the number of periods in steps, and watch for underruns.
  - A DSP delay cannot advance audio. Reduce the buffering: replace Bluetooth with a wired input or aptX Low Latency, or lower the AirPlay or Snapcast buffer. Use fewer FIR taps, or an output with less latency.
  - The picture is late too. Give 106.904082 ms as audio_chain_ms to the lip-sync plan, together with the picture delay of the TV, to see what is left.
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.
  - Or use the A/V sync setting of the TV or player, if it can delay the picture by 36.904082 ms. A setting that delays the audio makes it worse: set that one to 0.

Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
Overall: WARN
exit status 0
```

The sound is now about 37 ms late instead of 440 ms. That is within the 125 ms of ITU-R BT.1359, so many people would stop here. The largest
stage left is the ALSA buffer, so cut its period from 1024 to 256 frames:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset sbc-tv-huge-chunks --transport wired_pcm --codec pcm_48k_24 --sample-rate 48000 --chunksize 256 --alsa-period-frames 256 | grep -E '^(Latency|Codec|Lip-sync|Overall)|ALSA buffer|Total|Offset  |Recommended'
```

```text
Latency Chain Audit: sbc-tv-huge-chunks
Latency: PASS
  ALSA buffer                 21.333 ms
  Total                       42.904 ms
Codec: PASS
Lip-sync: PASS
  Offset                -27.095918 ms, the audio is early
  Recommended delay     27.095918 ms in the DSP
Overall: PASS
```

**Now the sound is early, and that is what you want**: a DSP delay of 27.095918 ms lines it up. Whether your computer plays such small buffers
without underruns is for you to test. The auditor does not know.

## AirPlay: 2 seconds or a quarter of one

| Path | What happens | In the auditor |
|---|---|---|
| **AirPlay 1** | The sender and the receiver agree on a buffer of about 2 s | **No entry of its own.** Use `airplay2_buffered` (2000 ms) as a stand-in |
| **AirPlay 2, buffered** | Music is sent ahead and stored, which rides out bad Wi-Fi | `airplay2_buffered`, 2000 ms |
| **AirPlay 2, realtime** | A shorter buffer, for sound that is made as it is sent | `airplay2`, 250 ms |
| **Optical S/PDIF, USB** | Samples arrive one after the other, and there is no network buffer | `wired_pcm`, 0 ms |

A big buffer is not a mistake. **It buys reliability with time.** If the Wi-Fi in your garage drops out for a moment, a receiver with 2 s in
store plays on. For a playlist that is a good deal, and the price is that pause and skip feel slow.

For a wire, 0 ms means that the *transport* adds no buffer of its own. ALSA, CamillaDSP and the DAC still take their time, and the auditor
counts them as separate stages.

Music by both AirPlay presets. They are not quite the same chain: the realtime one also has a FIR filter of 2049 taps.

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset airplay-2s-buffer-music | grep -E 'Transport  |Total|total_latency|Overall'
```

```text
  Transport                 2000.000 ms
  Total                     2128.462 ms
  [WARN] total_latency: The chain takes 2128.47 ms; at most 500 ms is recommended for music.
Overall: WARN
```

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset airplay2-bench-music | grep -E 'Transport  |Total|total_latency|Overall'
```

```text
  Transport                  250.000 ms
  Total                      401.682 ms
  [PASS] total_latency: The chain takes 401.69 ms, within the 500 ms for music.
Overall: PASS
```

- **`WARN` does not mean broken.** 2 s is above the 500 ms recommended for music and below the 2500 ms maximum.
- **Do not send only the sound of a film over AirPlay** while the picture arrives by HDMI. If one app sends both, it may delay the picture to
  match. Look first, and leave it alone if it fits.
- **Which mode you get is up to the sender and the receiver**, not to this script.
- **Two speakers on two transports echo.** Keep all rooms on one system; see [the zone sync guide](zone-sync-and-garage-climate-guide.md).

## What CamillaDSP adds

The formulas are those of the advisor, in ms:

```text
alsa_buffer      = 1000 * period frames * periods / sample rate        a full buffer
camilladsp       = 1000 * 2 * chunk size / sample rate
fir              = 1000 * (taps - 1) / (2 * sample rate)               linear phase; 0 below 2 taps
acoustic_flight  = 1000 * distance / 343 m/s
total            = transport + all of these + dac_group_delay + extra_buffer
```

### Chunks

CamillaDSP works on whole blocks of sound, and the advisor counts two of them. `--chunksize` is the number of frames in one. **Twice the chunk
is twice the delay**; at 48 kHz:

| `--chunksize` | `camilladsp` stage | Good for |
|---|---|---|
| 64 | 2.667 ms | Live playing, if the computer keeps up |
| 128 | 5.333 ms | TV, games |
| 256 | 10.667 ms | TV |
| 1024 | 42.667 ms | Music |
| 4096 | 170.667 ms | Music only |

Smaller chunks leave the computer less time for each block. Too small means underruns, which you hear as clicks. Go down in steps.

The [compiled profile](../../garage_audio/profile.py) of this repo uses 1024. **Enter your real value, not that of a preset.**

### Linear-phase FIR taps

A linear-phase FIR filter delays all frequencies alike, by half of its length. **A faster computer does not make this shorter**, because it is
part of the filter and not of the calculation. At 48 kHz:

| `--fir-taps` | `fir` stage | Effect |
|---|---|---|
| 0 | 0 ms | IIR filters only |
| 1025 | 10.667 ms | Alone more than the 10 ms recommended for live playing |
| 4097 | 42.667 ms | Nearly all of the 45 ms recommended for `tv_video` |
| 8191 | 85.312 ms | More than four times the maximum for live playing |

What it means for the workshop:

- **Music:** use long filters if you like. Nobody hears the delay.
- **A slow picture gives you taps for free.** The preset `projector-usb-cinema-fir` has 4097 taps and 88.486 ms in total, next to a projector with
  110 ms. The sound is still early. It warns only because the latency limits do not know about the picture.
- **Live and DJ:** use IIR filters. They shift the phase, but do not hold everything back by a fixed time, and count as 0 taps.
- **Minimum-phase FIR:** it delays less than this formula. Do not enter its taps as `--fir-taps`; if you know its delay, use `--extra-buffer-ms`.

### DJ cueing with and without FIR

A wired chain with small buffers and IIR filters only:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset dj-cue-iir-low-chunk; echo "exit status $?"
```

```text
Latency Chain Audit: dj-cue-iir-low-chunk
DJ cueing or a live instrument on a near speaker, wired, with small chunks and IIR filters only (illustrative example values)

Inputs
  --transport                 wired_pcm
  --codec                     pcm_48k_24
  --use-case                  live_monitor
  --sample-rate               48000
  --alsa-period-frames        32
  --alsa-periods              3
  --chunksize                 64
  --fir-taps                  0
  --dac-group-delay-ms        0.6
  --listener-distance-m       0.6
  --extra-buffer-ms           0
  --rf-environment            moderate

Latency: PASS
  Transport                    0.000 ms
  ALSA buffer                  2.000 ms
  CamillaDSP chunks            2.667 ms
  FIR filter                   0.000 ms
  DAC group delay              0.600 ms
  Air to the ear               1.749 ms
  Extra buffer                 0.000 ms
  -------------------------------------
  Total                        7.016 ms
  Limits                live_monitor: PASS up to 10 ms, WARN up to 20 ms, else FAIL
  [PASS] total_latency: The chain takes 7.02 ms, within the 10 ms for live_monitor.

Codec: PASS
  Codec                 pcm_48k_24, lossless, quality tier lossless
  Bitrate               2304 kbps (nominal)
  Source rate           48000 Hz, not resampled
  Radio risk            none
  [PASS] rf_stability: pcm_48k_24 does not use Bluetooth.
  [PASS] resampling: The source and the pipeline both run at 48000 Hz.

Lip-sync: SKIPPED
  Not checked: no picture delay. Give --display-video-latency-ms to check it.

Cross-checks: PASS, the audit and the single functions of the advisor agree

Notes
  - These are planning figures from nominal and stated values, not measurements. Real devices differ, Bluetooth ones by 100 ms and more.

Recommendations
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.

Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
Overall: PASS
exit status 0
```

The same chain with one linear-phase filter of 8191 taps:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset dj-cue-linear-phase-fir; echo "exit status $?"
```

```text
Latency Chain Audit: dj-cue-linear-phase-fir
The DJ cueing or live instrument chain with a linear-phase FIR convolution (illustrative example values)

Inputs
  --transport                 wired_pcm
  --codec                     pcm_48k_24
  --use-case                  live_monitor
  --sample-rate               48000
  --alsa-period-frames        32
  --alsa-periods              3
  --chunksize                 64
  --fir-taps                  8191
  --dac-group-delay-ms        0.6
  --listener-distance-m       0.6
  --extra-buffer-ms           0
  --rf-environment            moderate

Latency: FAIL
  Transport                    0.000 ms
  ALSA buffer                  2.000 ms
  CamillaDSP chunks            2.667 ms
  FIR filter                  85.312 ms
  DAC group delay              0.600 ms
  Air to the ear               1.749 ms
  Extra buffer                 0.000 ms
  -------------------------------------
  Total                       92.328 ms
  Limits                live_monitor: PASS up to 10 ms, WARN up to 20 ms, else FAIL
  [FAIL] total_latency: The chain takes 92.33 ms, more than the maximum of 20 ms for live_monitor.

Codec: PASS
  Codec                 pcm_48k_24, lossless, quality tier lossless
  Bitrate               2304 kbps (nominal)
  Source rate           48000 Hz, not resampled
  Radio risk            none
  [PASS] rf_stability: pcm_48k_24 does not use Bluetooth.
  [PASS] resampling: The source and the pipeline both run at 48000 Hz.

Lip-sync: SKIPPED
  Not checked: no picture delay. Give --display-video-latency-ms to check it.

Cross-checks: PASS, the audit and the single functions of the advisor agree

Notes
  - These are planning figures from nominal and stated values, not measurements. Real devices differ, Bluetooth ones by 100 ms and more.

Recommendations
  - The FIR filter takes 85.32 ms. Use fewer FIR taps, a minimum-phase FIR filter, or IIR filters.
  - If the chain cannot be made quick enough, monitor in hardware instead, with the direct monitoring of the interface or a mixer.
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.

Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
Overall: FAIL
exit status 1
```

Everything else is equal. **One filter turned 7 ms into 92 ms.** Keep two CamillaDSP configurations, one with FIR for listening and one without
for playing. Or let the performer listen before the DSP, by the direct monitoring of the interface or the cue output of the mixer.

The Wi-Fi advice in both reports is not about your cable. The advisor gives it for every codec that is not a Bluetooth one.

## Codecs: quality, bitrate and radio

**The transport decides how late the sound is, and the codec decides how good it is.** More kilobits do not make sound arrive sooner: LDAC has
200 ms at 330 and at 990 kbps.

| `--codec` | Bitrate | Lossless | Source rate | Quality tier | In the garage |
|---|---|---|---|---|---|
| `pcm_48k_24` | 2304 kbps | Yes | 48000 Hz | `lossless` | TV and USB. The simple answer |
| `flac_44k_16` | about 900 kbps | Yes | 44100 Hz | `lossless` | Files, Snapcast. Nothing is lost, only packed smaller |
| `alac_airplay` | about 900 kbps | Yes | 44100 Hz | `lossless` | AirPlay |
| `bt_ldac_990` | 990 kbps | No | 96000 Hz | `high` | Only close by, in a quiet radio band |
| `bt_aptx_hd` | 576 kbps | No | 48000 Hz | `high` | Good for music. Not a low-latency codec |
| `spotify_320_ogg` | 320 kbps | No | 44100 Hz | `high` | Spotify Connect |
| `aac_256` | 256 kbps | No | 44100 Hz | `high` | Files and streams, not the Bluetooth link |
| `bt_aptx_ll` | 352 kbps | No | 48000 Hz | `standard` | The only Bluetooth choice for a picture. Rare; both ends need it |
| `bt_ldac_330` | 330 kbps | No | 48000 Hz | `standard` | The calm LDAC mode |
| `bt_aac` | 256 kbps | No | 44100 Hz | `standard` | Common on phones and tablets |
| `bt_sbc` | 328 kbps | No | 44100 Hz | `basic` | Works with everything |

- **Bitrates are nominal, and they do not rank codecs.** SBC at 328 kbps has a lower tier than AAC at 256 kbps.
- **Lossy sound usually gets encoded twice over Bluetooth**: once by the streaming service, and again for the link.
- **A lossy codec alone never warns.** With a compressor running, you will hardly hear the difference. You will hear a dropout.
- **A different sample rate does warn.** That is about resampling, which is harmless if it is done once and well. See
  [the sample rate guide](sample-rate-and-clock-sync-guide.md#resample-once-and-well).

### When the radio band is busy

Bluetooth shares 2.4 GHz with Wi-Fi, and a metal garage full of gadgets is a hard place for it. You tell the auditor how busy the band is with
`--rf-environment`, and it judges the Bluetooth codecs like this:

| `--rf-environment` | `bt_ldac_990` | All other Bluetooth codecs | Codecs without Bluetooth |
|---|---|---|---|
| `clean` | PASS, risk `low` | PASS, risk `low` | PASS, risk `none` |
| `moderate` (default) | WARN, risk `medium` | PASS, risk `low` | PASS, risk `none` |
| `congested` | FAIL, risk `high` | WARN, risk `medium` | PASS, risk `none` |

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset ldac990-congested-garage | grep -E '^(Latency|Codec|Overall)|Bitrate|Radio risk|rf_stability|  - Use the 660'
```

```text
Latency Chain Audit: ldac990-congested-garage
Latency: PASS
Codec: FAIL
  Bitrate               990 kbps (nominal)
  Radio risk            high
  [FAIL] rf_stability: LDAC at 990 kbps does not hold in a congested radio band: it drops to a lower rate or drops out.
  - Use the 660 or 330 kbps mode of LDAC, aptX, or a wired input. Move the two ends closer together, in line of sight and away from 2.4 GHz Wi-Fi and USB 3 devices.
Overall: FAIL
```

The best codec on paper is the first to fall over. **In a garage, a steady 330 kbps beats 990 kbps with holes.** Before you give up on it:

1. Bring the two ends closer together, in line of sight. A body, a car or a metal cabinet in between counts.
2. Keep the receiver away from Wi-Fi access points and USB 3 devices. A short USB extension cable helps to move a dongle.
3. Choose a lower LDAC rate. The advisor recommends 660 or 330 kbps, though only 330 and 990 can be entered.
4. Use a wire.

Risk `none` means "not Bluetooth" and not "cannot fail". AirPlay and Spotify Connect need good Wi-Fi, which
[the network guide](network-audio-and-wifi-tuning.md) covers.

## Use the auditor

You need Python 3.13 or newer and a checkout of this repo. Run the commands from its root.

```sh
python3 examples/latency-codec/audit_latency_chain.py --list-presets; echo "exit status $?"
```

```text
tv-spdif-usb-dac            PASS  Garage TV with optical S/PDIF into a wired USB chain, small chunks and a short FIR filter (default)
projector-usb-cinema-fir    WARN  Slow projector in cinema mode, wired USB DAC and a long linear-phase FIR filter
aptx-ll-projector           WARN  Projector with the sound over Bluetooth aptX Low Latency, small chunks and no FIR filter
aptx-measured-gaming        WARN  Gaming on a quick TV over aptX HD (not Low Latency); 75 ms stand for a measured link delay
aac-tablet-video            FAIL  Video on a tablet that does not delay its picture, with the sound over Bluetooth AAC
sbc-tv-huge-chunks          FAIL  Garage TV with the sound over Bluetooth SBC and a large CamillaDSP buffer
airplay2-bench-music        PASS  Music at the workbench over realtime AirPlay 2, with the pipeline at 44.1 kHz
airplay-2s-buffer-music     WARN  Music with a buffer of 2 s, as AirPlay 1 and buffered AirPlay 2 have: fine to hear, slow to control
ldac330-bench-music         PASS  Music from a phone over Bluetooth LDAC at 330 kbps in a moderate radio band
ldac990-congested-garage    FAIL  Music from a phone over Bluetooth LDAC at 990 kbps in a congested radio band
dj-cue-iir-low-chunk        PASS  DJ cueing or a live instrument on a near speaker, wired, with small chunks and IIR filters only
guitar-iir-relaxed-buffers  WARN  Guitar through a wired interface with IIR filters only and somewhat larger buffers
dj-cue-linear-phase-fir     FAIL  The DJ cueing or live instrument chain with a linear-phase FIR convolution
Illustrative example values. These are planning figures from nominal and stated values, not measurements. Real devices differ, Bluetooth ones by 100 ms and more.
exit status 0
```

### All presets and their verdicts

| Preset | Transport | Codec | Use case | Total | Latency | Codec check | Lip-sync | Overall |
|---|---|---|---|---|---|---|---|---|
| `tv-spdif-usb-dac` (default) | `wired_pcm` | `pcm_48k_24` | `tv_video` | 34.655 ms | PASS | PASS | PASS | **PASS** |
| `projector-usb-cinema-fir` | `wired_pcm` | `pcm_48k_24` | `tv_video` | 88.486 ms | WARN | PASS | PASS | **WARN** |
| `aptx-ll-projector` | `bt_aptx_ll` | `bt_aptx_ll` | `tv_video` | 66.904 ms | WARN | PASS | PASS | **WARN** |
| `aptx-measured-gaming` | `wired_pcm` | `bt_aptx_hd` | `tv_video` | 94.864 ms | WARN | PASS | WARN | **WARN** |
| `aac-tablet-video` | `bt_aac` | `bt_aac` | `tv_video` | 228.293 ms | FAIL | PASS | FAIL | **FAIL** |
| `sbc-tv-huge-chunks` | `bt_sbc` | `bt_sbc` | `tv_video` | 509.544 ms | FAIL | PASS | FAIL | **FAIL** |
| `airplay2-bench-music` | `airplay2` | `alac_airplay` | `music` | 401.682 ms | PASS | PASS | SKIPPED | **PASS** |
| `airplay-2s-buffer-music` | `airplay2_buffered` | `alac_airplay` | `music` | 2128.462 ms | WARN | PASS | SKIPPED | **WARN** |
| `ldac330-bench-music` | `bt_ldac` | `bt_ldac_330` | `music` | 317.571 ms | PASS | PASS | SKIPPED | **PASS** |
| `ldac990-congested-garage` | `bt_ldac` | `bt_ldac_990` | `music` | 317.571 ms | PASS | FAIL | SKIPPED | **FAIL** |
| `dj-cue-iir-low-chunk` | `wired_pcm` | `pcm_48k_24` | `live_monitor` | 7.016 ms | PASS | PASS | SKIPPED | **PASS** |
| `guitar-iir-relaxed-buffers` | `wired_pcm` | `pcm_48k_24` | `live_monitor` | 14.182 ms | WARN | PASS | SKIPPED | **WARN** |
| `dj-cue-linear-phase-fir` | `wired_pcm` | `pcm_48k_24` | `live_monitor` | 92.328 ms | FAIL | PASS | SKIPPED | **FAIL** |

The worst section decides. `SKIPPED` means that there is no picture to compare with, and does not count.

### A chain that works

This is the default preset, so you get the same without `--preset`:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset tv-spdif-usb-dac; echo "exit status $?"
```

```text
Latency Chain Audit: tv-spdif-usb-dac
Garage TV with optical S/PDIF into a wired USB chain, small chunks and a short FIR filter (illustrative example values)

Inputs
  --transport                 wired_pcm
  --codec                     pcm_48k_24
  --use-case                  tv_video
  --sample-rate               48000
  --alsa-period-frames        128
  --alsa-periods              4
  --chunksize                 128
  --fir-taps                  1025
  --dac-group-delay-ms        0.7
  --listener-distance-m       2.5
  --extra-buffer-ms           0
  --rf-environment            moderate
  --display-video-latency-ms  50
  --tolerance-ms              15

Latency: PASS
  Transport                    0.000 ms
  ALSA buffer                 10.667 ms
  CamillaDSP chunks            5.333 ms
  FIR filter                  10.667 ms
  DAC group delay              0.700 ms
  Air to the ear               7.289 ms
  Extra buffer                 0.000 ms
  -------------------------------------
  Total                       34.655 ms
  Limits                tv_video: PASS up to 45 ms, WARN up to 125 ms, else FAIL
  [PASS] total_latency: The chain takes 34.66 ms, within the 45 ms for tv_video.

Codec: PASS
  Codec                 pcm_48k_24, lossless, quality tier lossless
  Bitrate               2304 kbps (nominal)
  Source rate           48000 Hz, not resampled
  Radio risk            none
  [PASS] rf_stability: pcm_48k_24 does not use Bluetooth.
  [PASS] resampling: The source and the pipeline both run at 48000 Hz.

Lip-sync: PASS
  Picture delay         50 ms
  Audio chain           34.655296 ms
  Offset                -15.344704 ms, the audio is early
  Recommended delay     15.344704 ms in the DSP
  Offset after that     0 ms
  ITU-R BT.1359         undetectable (without the recommended delay)
  [PASS] lip_sync: The audio is 15.344704 ms early, which a DSP delay can correct.

Cross-checks: PASS, the audit and the single functions of the advisor agree

Notes
  - These are planning figures from nominal and stated values, not measurements. Real devices differ, Bluetooth ones by 100 ms and more.

Recommendations
  - The picture is late too. Give 34.655296 ms as audio_chain_ms to the lip-sync plan, together with the picture delay of the TV, to see what is left.
  - If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.
  - Set a delay of 15.344704 ms on all speaker channels, for example in CamillaDSP, and take it out again for other sources. Then check the lip-sync by eye and ear.

Safety note: Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.
Overall: PASS
exit status 0
```

**The `PASS` of the lip-sync counts on you to set the recommended delay.** Take it out again for music and games. Set the optical output of the TV
to PCM: CamillaDSP cannot filter a Dolby or DTS bitstream.

### Your own chain

1. Start with the preset that is closest to your chain.
2. Replace its values with those from your CamillaDSP and ALSA configuration.
3. Give `--transport` and `--codec` **together**. Neither changes the other.
4. For a TV, give its picture delay with `--display-video-latency-ms`.
5. Fix the largest stage first, and run it again.

| Option | Meaning | Allowed |
|---|---|---|
| `--preset NAME` | The chain to start from | See above; default `tv-spdif-usb-dac` |
| `--list-presets` | List the presets. Goes only with `--json` | |
| `--json` | Print one JSON object | |
| `--transport` | How the sound arrives | [The transports](#pick-the-transport-by-the-job) |
| `--codec` | Codec of the source or the link | [The codecs](#codecs-quality-bitrate-and-radio) |
| `--use-case` | Which latency limits apply | `music`, `tv_video`, `live_monitor` |
| `--sample-rate` | Rate of the pipeline in Hz | 8000 to 384000 |
| `--alsa-period-frames` | Frames in one ALSA period | 1 to 65536 |
| `--alsa-periods` | Periods in the ALSA buffer | 1 to 64 |
| `--chunksize` | CamillaDSP chunk size in frames | 1 to 65536 |
| `--fir-taps` | Taps of a linear-phase FIR filter | 0 to 1048576 |
| `--dac-group-delay-ms` | Delay of the DAC filter | 0 to 100 |
| `--listener-distance-m` | From the speaker to your ear | 0 to 1000 |
| `--extra-buffer-ms` | Any other delay, such as a measured link | 0 to 60000 |
| `--rf-environment` | How busy the radio band is | `clean`, `moderate`, `congested` |
| `--display-video-latency-ms` | Picture delay; turns the lip-sync check on | 0 to 5000 |
| `--tolerance-ms` | Lip-sync tolerance, 15 by default; needs a picture delay | 0.001 to 500 |
| `-h`, `--help` | Show the help | |

**For music, start with a music preset.** `--use-case music` changes the latency limits only. On a TV preset the picture delay stays, no option
removes it, and the lip-sync check can still fail your playlist.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN`, and also `--list-presets` and `--help`. **A warning does not stop a script**, so read the report |
| 1 | `FAIL` |
| 2 | Invalid input. One line that starts with `error:` on stderr, and no report |

```sh
python3 examples/latency-codec/audit_latency_chain.py --chunksize 0; echo "exit status $?"
```

```text
exit status 2
error: --chunksize: must be a whole number from 1 to 65536
```

There is no AirPlay 1 to choose:

```sh
python3 examples/latency-codec/audit_latency_chain.py --transport airplay1; echo "exit status $?"
```

```text
exit status 2
error: argument --transport: invalid choice: 'airplay1' (choose from wired_pcm, spotify_connect, airplay2, airplay2_buffered, snapcast, bt_aptx_ll, bt_aac, bt_sbc, bt_ldac)
```

A tolerance without a picture makes no sense:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset dj-cue-iir-low-chunk --tolerance-ms 10; echo "exit status $?"
```

```text
exit status 2
error: --tolerance-ms: needs a picture delay; give --display-video-latency-ms too
```

### JSON

For your own scripts, take the values from `--json` and not from the text:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset ldac330-bench-music --json | python3 -c "import json, sys; r = json.load(sys.stdin); print(r['overall_status'], r['exit_code'], r['sections']['latency']['total_ms'], r['section_status'])"
```

```text
PASS 0 317.570748 {'latency': 'PASS', 'codec': 'PASS', 'lip_sync': 'SKIPPED'}
```

## Measure it

The auditor tells you where to look. A measurement tells you what is true.

**Look up what is really in use.** Do not trust the logo on the box:

- The codec: many phones show it in the Bluetooth or developer settings, and some receivers show it by a light or a voice prompt.
- The chunk size and the sample rate: in the running CamillaDSP configuration.
- The ALSA buffer: while it plays, in `/proc/asound/card*/pcm*p/sub*/hw_params`. `buffer_size` is the period size times the periods.

**Film the TV with a phone**, from your seat:

1. Play a sync test clip with a flash and a beep, in the picture mode you really use, at a low volume.
2. Film the screen in slow motion. At 240 frames per second, one frame is about 4.2 ms.
3. In a video editor, count the frames from the flash to the start of the beep. Repeat it a few times, and again after a reconnect.

Phones do not always record sound and picture exactly together, so do not chase single milliseconds.

**Measure a link by the difference.** Measure once with a wire and once with the link, and leave everything else alone. Constant errors of the phone cancel
out, and the difference is the delay of the link. Enter it as `--extra-buffer-ms` with `--transport wired_pcm`, so that no nominal value is added.
The preset `aptx-measured-gaming` shows how. Its 75 ms are an example, so put your own number there:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset aptx-measured-gaming | grep -E 'Transport  |Extra buffer  |Total|Offset  |Overall|  - The codec'
```

```text
  Transport                    0.000 ms
  Extra buffer                75.000 ms
  Total                       94.864 ms
  Offset                72.864237 ms, the audio is late
  - The codec bt_aptx_hd is a Bluetooth one, but the transport wired_pcm counts no delay for a link. That is right only if --extra-buffer-ms holds the measured delay of the link.
Overall: WARN
```

The note is right to ask. If you leave out the measured delay, the auditor counts a Bluetooth link as 0 ms.

## What the auditor does not check

**It adds up the numbers you give it.** It opens no device, listens to nothing and does not look at your configuration.

It cannot know:

- **The real buffers** of your phone, receiver, TV or DAC. The transports are typical nominal values, and Bluetooth devices differ by 100 ms and more.
- **The codec your Bluetooth link settled on.** You say `bt_ldac_990`; the phone may have chosen SBC.
- **The radio band at this moment.** `--rf-environment` is your opinion, and the verdict is a rule and not a measurement.
- **The true delay of the picture.** It changes with the TV, the picture mode, the input and the frame rate.
- **Clock drift.** Sound that fits now and is off after an hour does not show up.
- **Whether your computer can keep up** with small chunks, and how the chain really sounds.

It has gaps in what you can enter:

- **No AirPlay 1.** `airplay2_buffered` stands in for its 2 s buffer.
- **No transport for aptX without Low Latency.** For aptX HD, use `wired_pcm` and the measured delay in `--extra-buffer-ms`. Plain aptX is not
  in the list of codecs either.
- **All wires are one.** `wired_pcm` is 0 ms for optical, USB, HDMI and analog. Delay in a converter, an HDMI extractor or active speakers belongs
  in `--extra-buffer-ms`.
- **All FIR filters count as linear phase.**

And some verdicts need a second look:

- **Bluetooth AAC and SBC always fail for `tv_video`.** Their nominal 200 and 220 ms are above the maximum of 125 ms by themselves. No buffer setting
  can change that, and neither can a picture that waits. The same goes for every
  other transport above 125 ms. Here the lip-sync fits and the chain still fails:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset aac-tablet-video --display-video-latency-ms 215 | grep -E '^(Latency|Codec|Lip-sync|Overall)|Total|Picture delay|Offset  '
```

```text
Latency Chain Audit: aac-tablet-video
Latency: FAIL
  Total                      228.293 ms
Codec: PASS
Lip-sync: PASS
  Picture delay         215 ms
  Offset                13.293132 ms, the audio is late
Overall: FAIL
```

- **The latency limits of `tv_video` ignore the picture.** They are based on ITU-R BT.1359, but they judge the audio chain alone. With a slow picture,
  look at the lip-sync section first.
- **Early sound always passes the lip-sync check**, however early it is, because a delay can correct it. Read the ITU-R BT.1359 line too. It is only
  reported, and can say `unacceptable` next to a `PASS`:

```sh
python3 examples/latency-codec/audit_latency_chain.py --display-video-latency-ms 1000 | grep -E '^Lip-sync|Offset  |Recommended|BT.1359  |lip_sync|Overall'
```

```text
Lip-sync: PASS
  Offset                -965.344704 ms, the audio is early
  Recommended delay     965.344704 ms in the DSP
  ITU-R BT.1359         unacceptable (without the recommended delay)
  [PASS] lip_sync: The audio is 965.344704 ms early, which a DSP delay can correct.
Overall: PASS
```

- **A wide `--tolerance-ms` hides late sound.** Leave it at 15, unless you know why not.
- **Very long chains cannot be planned.** The lip-sync plan takes up to 10000 ms, and the latency budget takes more. That gives a `FAIL` and not an
  input error:

```sh
python3 examples/latency-codec/audit_latency_chain.py --extra-buffer-ms 20000 | grep -E 'Total|^Lip-sync|Not planned|Overall'
```

```text
  Total                    20034.655 ms
Lip-sync: FAIL
  Not planned: the audio chain takes 20034.655296 ms, and the advisor plans up to 10000 ms.
Overall: FAIL
```

- **A transport and a codec that do not fit together are not refused.** The advisor judges each one alone. Only the script adds a note, which does
  not change the verdict:

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset airplay2-bench-music --codec bt_sbc | grep -E '^(Latency|Codec|Overall)|does not carry'
```

```text
Latency Chain Audit: airplay2-bench-music
Latency: PASS
Codec: PASS
  - The transport airplay2 does not carry the codec bt_sbc. Give both --transport and --codec.
Overall: PASS
```

- **Wi-Fi advice appears for wired PCM too.** Ignore it if there is no Wi-Fi in your chain.
- **The cross-checks compare the advisor with itself.** They show that the script reports it correctly, not that the numbers fit your garage.

The advisor lists its own [limitations](../latency-codec-advisor.md#limitations).

## Run the tests

```sh
python3 -m unittest examples/latency-codec/test_latency_chain.py
```

## Where next

- [AV lip-sync, live monitoring and codec latency](av-lipsync-and-codec-latency.md): where to set the delay, game night, playing live
- [Sample rate, resampling and clock sync](sample-rate-and-clock-sync-guide.md): clicks, drift and 44.1 against 48 kHz
- [Network audio and Wi-Fi tuning](network-audio-and-wifi-tuning.md): for AirPlay, Spotify Connect and Snapcast that drop out
- [Headphone and workbench monitoring](headphone-and-workbench-monitoring.md): safe levels for cueing
- [Latency and codec advisor](../latency-codec-advisor.md): every field, formula and limit
