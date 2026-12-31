# Bluetooth, AirPlay and Wi-Fi codec check

You want the game on the garage TV with the sound on the garage speakers. Or you want music from your phone without losing quality. This
check answers three questions before you buy a dongle or blame the speakers:

- **Is the path lossless?** From the source file to the DAC, or does something encode, resample or cut it on the way?
- **Will the lips fit the words?** It adds up the delay and judges it against the picture.
- **Will it drop out?** It scores the risk for the radio link in your garage.

The code is in `garage_audio/bluetooth_wireless_codec_engine.py` (standard library only). It is read-only: it plays nothing, opens no
device and does not use the network. It writes nothing. Every report says `"applied": false` and `"live_sound_changed": false`.

**It is no measurement.** All bitrates and latencies are nominal values. Real devices differ, Bluetooth ones by 100 ms and more.

## Which tool to use

| You want to | Use |
|---|---|
| Choose a codec or transport, check a lossless path, see the dropout risk, or run it from a shell | This check |
| Add up a chain with DAC delay and air distance, or get a DSP delay for a known TV picture delay, from Python | The [latency and codec advisor](latency-codec-advisor.md) |

The two share the nominal bitrates and latencies of the codecs that both know, and the CamillaDSP, FIR and ALSA formulas. Their totals can
still differ. This check does not add the DAC filter delay or the flight time through the air. It takes the picture as one signed
`video_offset_ms`.

## Quick start

Run it in a checkout of this repository:

```bash
python3 -m garage_audio.bluetooth_wireless_codec_engine analyze --preset sbc_garage_tv
python3 -m garage_audio.bluetooth_wireless_codec_engine analyze --codec LDAC_990 --use-case music --distance-m 10
python3 -m garage_audio.bluetooth_wireless_codec_engine compare --preset sbc_garage_tv
python3 -m garage_audio.bluetooth_wireless_codec_engine recommend --use-case music
```

| Command | What it does | Options |
|---|---|---|
| `analyze` | Judges one path | `--preset`, `--all`, `--input`, any field, `--json` |
| `compare` | All codecs under the same conditions | `--preset`, `--input`, any field, `--json` |
| `recommend` | Ranks the codecs | `--preset`, `--input`, any field, `--json` |
| `presets` | Lists the presets | `--json` |
| `thresholds` | Prints the verdict bounds and safety limits | `--json` |

`compare` and `recommend` replace the codec, its link and `codec_latency_ms`. A wired or Wi-Fi link that you give is used for the codecs
that are not Bluetooth.

**Exit status:** 0 pass or warn, 1 fail, 2 invalid input or arguments. The status of a report is its worst finding. For `compare` and
`analyze --all` it is the worst row or report. For `recommend` it is the status of the codec on top. A reader that leaves early, such as
`head`, does not change the exit status.

## Walkthrough: sports on the garage TV

The TV sends AAC sound over Bluetooth SBC to the garage.

```console
$ python3 -m garage_audio.bluetooth_wireless_codec_engine analyze --preset sbc_garage_tv
Wireless codec check: FAIL (sbc_garage_tv)
  Codec        SBC over bluetooth, tv
  Source       aac 48000 Hz 16 bit
  Path         not lossless, 328 kbps nominal, 16 bit, 98 dB range
  Latency      codec 220.0 + chunk 21.3 + FIR 0.0 + ALSA 16.0 + video 0.0 ms
  Offset       257.3 ms (late)
  Dropouts     low, heuristic score 8 of 100
Checks:
  [FAIL] lip_sync: audio is 257.3 ms late (above 125 ms)
  [WARN] lossy_reencode: a lossy source is encoded again by SBC, which is lossy too
  [PASS] rf_dropout: low risk of dropouts on bluetooth (heuristic score 8 of 100)
Recommendations:
  - Audio is late. A delay cannot fix that. Use a faster transport such as a wired input, or shorter buffers and FIR filters.
  - If the TV can delay its picture, set that and enter it as a negative video_offset_ms.
Read-only: nothing was changed or played. Nominal values, not a measurement.
```

The kick is heard a quarter of a second after you see it. Use aptX Low Latency at both ends, smaller buffers, and let the TV delay its
picture by 40 ms. A picture delay is entered as a negative number, because it takes that much off the audio lag.

```console
$ python3 -m garage_audio.bluetooth_wireless_codec_engine analyze --codec aptX_LL --source-format aac --chunk-frames 256 --period-frames 128 --video-offset-ms -40
Wireless codec check: WARN
  Codec        aptX_LL over bluetooth, tv
  Source       aac 48000 Hz 16 bit
  Path         not lossless, 352 kbps nominal, 16 bit, 98 dB range
  Latency      codec 40.0 + chunk 10.7 + FIR 0.0 + ALSA 8.0 + video -40.0 ms
  Offset       18.7 ms (late)
  Dropouts     low, heuristic score 8 of 100
Checks:
  [PASS] lip_sync: audio is 18.7 ms late (at most 45 ms)
  [WARN] lossy_reencode: a lossy source is encoded again by aptX_LL, which is lossy too
  [PASS] rf_dropout: low risk of dropouts on bluetooth (heuristic score 8 of 100)
Read-only: nothing was changed or played. Nominal values, not a measurement.
```

The lips fit now. The warning that is left is about quality: the sound is still encoded twice. A cable avoids that.

Smaller buffers can cause dropouts and clicks. Turn the volume down first, change one setting at a time, and listen.

## Walkthrough: streaming music

Music has no picture, so the delay is reported and does not fail it. Spotify Connect sends its own Ogg Vorbis stream.

```console
$ python3 -m garage_audio.bluetooth_wireless_codec_engine analyze --preset spotify_connect_320
Wireless codec check: PASS (spotify_connect_320)
  Codec        Spotify_Connect_320 over wifi_5g, music
  Source       ogg_vorbis 44100 Hz 16 bit
  Path         not lossless, 320 kbps nominal, 16 bit, 98 dB range
  Latency      codec 200.0 + chunk 23.2 + FIR 0.0 + ALSA 17.4 + video 0.0 ms
  Offset       240.6 ms (late)
  Dropouts     low, heuristic score 6 of 100
Checks:
  [PASS] lip_sync_not_judged: audio is 240.6 ms late; reported only, because there is no picture for music
  [PASS] lossy_source: Spotify_Connect_320 passes the lossy stream on; the path is not lossless
  [PASS] rf_dropout: low risk of dropouts on wifi_5g (heuristic score 6 of 100)
Read-only: nothing was changed or played. Nominal values, not a measurement.
```

It passes, and it is still not lossless. For FLAC files, ask which transport keeps them intact:

```console
$ python3 -m garage_audio.bluetooth_wireless_codec_engine recommend --preset ma_wired_flac
Codec ranking for music: PASS
  codec                status  kbps lossless offset ms dropout
  Music_Assistant_PCM  PASS    1411 yes          540.6       0
  AirPlay_1            PASS     900 yes         2040.6       0
  AirPlay_2            PASS     900 yes          290.6       0
  Snapcast_FLAC        PASS     900 yes         1040.6       0
  Spotify_Connect_320  WARN     320 no           240.6       0
  aptX_Adaptive        WARN     420 no           120.6       6
  LDAC_330             WARN     330 no           240.6       6
  AAC                  WARN     256 no           240.6       7
  aptX                 WARN     352 no           190.6       8
  aptX_LL              WARN     352 no            80.6       8
  SBC                  WARN     328 no           260.6       8
  LDAC_660             WARN     660 no           240.6       9
  aptX_HD              WARN     576 no           240.6       9
  LDAC_990             WARN     990 no           240.6      11
Music_Assistant_PCM fits these conditions best. Check the delay and the sound on your own devices.
Read-only: nothing was changed or played. Nominal values, not a measurement.
```

The order is: status, then a lossless path, then less delay where delay is judged, then less dropout risk, then more bitrate.

## Codecs

Nominal values. **Every Bluetooth codec here is lossy, including LDAC 990 and aptX HD.** Spotify Connect at 320 kbps is lossy too.

| Codec | Transport | kbps | Lossless | Max bits | Sample rates (Hz) | Latency |
|---|---|---|---|---|---|---|
| `SBC` | bluetooth | 328 | no | 16 | 44100, 48000 | 220 ms |
| `AAC` | bluetooth | 256 | no | 16 | 44100, 48000 | 200 ms |
| `aptX` | bluetooth | 352 | no | 16 | 44100, 48000 | 150 ms |
| `aptX_HD` | bluetooth | 576 | no | 24 | 44100, 48000 | 200 ms |
| `aptX_LL` | bluetooth | 352 | no | 16 | 44100, 48000 | 40 ms |
| `aptX_Adaptive` | bluetooth | 420 | no | 24 | 48000, 96000 | 80 ms |
| `LDAC_330` | bluetooth | 330 | no | 24 | 44100, 48000, 88200, 96000 | 200 ms |
| `LDAC_660` | bluetooth | 660 | no | 24 | 44100, 48000, 88200, 96000 | 200 ms |
| `LDAC_990` | bluetooth | 990 | no | 24 | 44100, 48000, 88200, 96000 | 200 ms |
| `AirPlay_1` | airplay | 900 | yes | 16 | 44100 | 2000 ms |
| `AirPlay_2` | airplay | 900 | yes | 16 | 44100 | 250 ms |
| `Spotify_Connect_320` | spotify | 320 | no | 16 | 44100 | 200 ms |
| `Snapcast_FLAC` | lan | 900 | yes | 24 | 44100, 48000, 88200, 96000 | 1000 ms |
| `Music_Assistant_PCM` | lan | 2304 | yes | 24 | 44100, 48000, 88200, 96000, 176400, 192000 | 500 ms |

- **AirPlay 1** is ALAC, 16 bit at 44.1 kHz.
- **AirPlay 2** is modelled in realtime mode. The buffered mode is about 2 seconds late and often uses lossy AAC. It is not modelled.
- **aptX Adaptive** changes its bitrate and delay. It is modelled at 420 kbps and 80 ms. aptX Lossless is not modelled.
- **Music Assistant PCM** is sent to a network player with its own buffer. Its bitrate follows the sample rate and depth of the path.
- **Spotify** sends Ogg Vorbis at 44.1 kHz.

### Lossless path

A path is lossless only if all of this is true: the source is lossless (`flac`, `alac`, `wav`, `pcm`), the codec is lossless, nothing is
resampled, and no bits are cut. A lossless transport that carries a lossy source is not a lossless path.

A lossless path does not mean that the DAC gets the samples of the file. DSP processing such as FIR filters, EQ, a limiter or volume
changes samples. This check does not judge that.

| Finding | Severity | Meaning |
|---|---|---|
| `lossy_reencode` | WARN | A lossy source is encoded again by a lossy codec |
| `lossy_encode` | WARN | A lossless source goes into a lossy codec |
| `lossy_source` | PASS | The source is lossy and is carried on as it is |
| `resampled` | WARN | The codec or CamillaDSP runs at another sample rate than the source |
| `bit_depth_reduced` | WARN | The codec or the DAC takes fewer bits than the source has |

Spotify Connect with an `ogg_vorbis` source is passed on and not encoded again. An `aac` source over AAC Bluetooth counts as encoded again,
because a phone usually does that.

## Lip-sync and latency

With the default buffers (48 kHz, chunk 512, ALSA 256 x 3, no FIR, no video offset):

| Codec | Total | TV verdict |
|---|---|---|
| `SBC` | 257.3 ms | FAIL |
| `AAC` | 237.3 ms | FAIL |
| `aptX` | 187.3 ms | FAIL |
| `aptX_HD` | 237.3 ms | FAIL |
| `aptX_LL` | 77.3 ms | WARN |
| `aptX_Adaptive` | 117.3 ms | WARN |
| `LDAC_330` | 237.3 ms | FAIL |
| `LDAC_660` | 237.3 ms | FAIL |
| `LDAC_990` | 237.3 ms | FAIL |
| `AirPlay_1` | 2037.3 ms | FAIL |
| `AirPlay_2` | 287.3 ms | FAIL |
| `Spotify_Connect_320` | 237.3 ms | FAIL |
| `Snapcast_FLAC` | 1037.3 ms | FAIL |
| `Music_Assistant_PCM` | 537.3 ms | FAIL |

The verdict uses the size of the offset, early or late, before any rounding:

| Offset | Verdict |
|---|---|
| Up to and including 45 ms | PASS |
| Above 45 ms, up to and including 125 ms | WARN |
| Above 125 ms | FAIL |

`tv`, `video` and `gaming` are judged. `music` reports the delay and does not fail it.

**What ITU-R BT.1359 really says:** viewers start to notice at **45 ms if the sound is early and 125 ms if it is late**. This tool applies
both bands to either direction. That is its own choice and not the recommendation. For late sound it is stricter: it warns from 45 ms and
fails above 125 ms. For early sound it warns between 45 and 125 ms, although viewers notice that. So fix a warning for early sound.

If the sound is early, the report says so and names the delay to add to the whole chain. That is not the subwoofer delay.

## Dropout risk

This score is a **heuristic**. It was not measured and it is not a probability. Use it to compare setups.

```text
points = min(60, 2.5 * distance_m)
         + 25 if a metal door is between
         + 0, 15 or 30 for wifi_overlap none, partial or heavy     (2.4 GHz only)
         + 20 if a microwave is on                                  (2.4 GHz only)
         + 10 if a garage door opener is on                         (2.4 GHz only)
score  = min(100, points * sensitivity of the codec)
```

Sensitivity: `LDAC_990` 1.5, `Music_Assistant_PCM` 1.2, `aptX_HD` and `LDAC_660` 1.15, `SBC`, `aptX`, `aptX_LL` and AirPlay 1.0, `AAC`
and `Snapcast_FLAC` 0.9, `aptX_Adaptive`, `LDAC_330` and Spotify 0.8.

- Bluetooth and `wifi_2g4` count everything. `wifi_5g` counts distance and the door only. `wired` scores 0.
- From 40 the risk is moderate and the report warns. From 70 it is high. It never fails a report on its own.

## Fields

Give a field as an option (`--fir-taps 4096`) or in a JSON object for `--input`. Options replace the input file, and the input file
replaces the preset.

```json
{"codec": "LDAC_990", "use_case": "music", "source_rate_hz": 96000, "source_bit_depth": 24, "sample_rate_hz": 96000,
 "distance_m": 10, "wifi_overlap": "partial"}
```

| Field | Values | Default |
|---|---|---|
| `codec` | See [Codecs](#codecs) | Required |
| `use_case` | `tv`, `video`, `gaming`, `music` | `tv` |
| `source_format` | `flac`, `alac`, `wav`, `pcm`, `mp3`, `aac`, `ogg_vorbis`, `opus` | `flac` |
| `source_rate_hz`, `sample_rate_hz` | 8000 to 384000, whole | 48000 |
| `source_bit_depth` | 8 to 32, whole | 16 |
| `dac_bit_depth` | 8 to 32, whole | 24 |
| `chunk_frames`, `period_frames` | 1 to 65536, whole | 512, 256 |
| `periods` | 1 to 64, whole | 3 |
| `fir_taps` | 0 to 1048576, whole | 0 |
| `codec_latency_ms` | 0 to 10000: your own value instead of the nominal one | Not given |
| `video_offset_ms` | -5000 to 5000 | 0 |
| `link` | `bluetooth` for Bluetooth codecs, else `wired`, `wifi_2g4`, `wifi_5g` | `bluetooth` or `wifi_5g` |
| `distance_m` | 0 to 1000 | 3 |
| `wifi_overlap` | `none`, `partial`, `heavy` | `none` |
| `microwave`, `opener` | `off`, `on` | `off` |
| `metal_door` | `none`, `between` | `none` |

An input file is at most 65536 bytes and 8 levels deep. It must be a UTF-8 JSON object. Unknown fields, unknown codecs, a field given
twice, `true` or `false` as a number, `NaN` and `Infinity` are refused. So are negative latencies.

## Safety bounds

These fields do not change the codec result. They are checked so that a plan cannot carry an unsafe value along. A value outside is
refused, never clamped. See also the [safety invariants](guides/safety-invariants.md).

| Field | Allowed, bounds included | Default |
|---|---|---|
| `eq_gain_db` | 0.0 dB or less | 0 |
| `limiter_dbfs` | -12.0 to -0.1 dBFS | -1 |
| `sweep_dbfs` | -12.0 dBFS or less | -12 |
| `identify_dbfs` | -20.0 dBFS or less | -20 |
| `tweeter_hpf_hz` | 800.0 Hz or more, for bi-amp | Not given |
| `sub_delay_ms` | 0.0 to 20.0 ms | 0 |
| `play_cap_min` | More than 0, up to 240 minutes | 240 |

## Formulas

All times are in ms. Rates are in Hz.

```text
codec        = nominal latency of the codec, or codec_latency_ms
chunk        = 1000 * 2 * chunk_frames / sample_rate_hz
fir          = 1000 * max(0, fir_taps - 1) / (2 * sample_rate_hz)
alsa_buffer  = 1000 * period_frames * periods / sample_rate_hz
total        = codec + chunk + fir + alsa_buffer + video_offset_ms     positive is late sound

codec rate   = the source rate if the codec has it, else the next higher one it has, else its highest
path depth   = min(source_bit_depth, max bits of the codec, dac_bit_depth)
bitrate      = min(nominal, codec rate * path depth * 2 / 1000) kbps; PCM uses the second value alone
dynamic      = 6.02 * path depth + 1.76 dB
```

The CamillaDSP term counts two chunks. The FIR term is the group delay of a linear-phase filter. A minimum-phase filter delays less. The
dynamic range is the theory for that many bits. A lossy codec does not promise it.

## From Python

```python
from garage_audio import bluetooth_wireless_codec_engine as engine

report = engine.analyze({'codec': 'aptX_LL', 'use_case': 'gaming'})
print(report['status'], report['latency']['total_ms'])
print(engine.audit_codec_plan(report)['ok'])     # works the report out again from its inputs
```

A refusal raises `BluetoothWirelessCodecError`, a `ValueError` with a `code`.

## Presets and thresholds

```console
$ python3 -m garage_audio.bluetooth_wireless_codec_engine presets
Presets:
  ma_wired_flac          Music Assistant, FLAC file, wired network player
  spotify_connect_320    Spotify Connect at 320 kbps for music
  airplay2_garage_tv     AirPlay 2 from a TV box to the garage
  sbc_garage_tv          Bluetooth SBC from the garage TV
  ldac990_weak_signal    LDAC 990 across the garage next to Wi-Fi
  aptx_ll_tv_gaming      aptX Low Latency for games on the TV
  airplay_high_fir       AirPlay 2 with a very long FIR filter and a TV picture delay
  snapcast_patio_music   Snapcast FLAC to a second zone
  aac_phone_music        AAC file from a phone over Bluetooth
```

```console
$ python3 -m garage_audio.bluetooth_wireless_codec_engine thresholds
Lip-sync, early or late: PASS up to 45 ms, WARN up to 125 ms, FAIL above
Dropout score (heuristic): WARN from 40, high from 70
Safety limits, inclusive:
  eq_gain_db       at most 0
  limiter_dbfs     -12 to -0.1
  sweep_dbfs       at most -12
  identify_dbfs    at most -20
  tweeter_hpf_hz   at least 800
  sub_delay_ms     0 to 20
  play_cap_min     more than 0, at most 240
```

## Limits

- Latencies and bitrates are nominal. Nothing was measured.
- It cannot know which codec a Bluetooth link really settled on. Check it on the device.
- It does not know the radio band in your garage. The dropout score is a heuristic.
- It does not add the DAC filter delay, the flight time through the air or a capture buffer.
- It does not know the picture delay of your TV. Measure it, or try values and watch.

## Help make it better

Do you have measured latencies, a codec that is missing, or a garage that proves the score wrong?
[Open an issue](https://github.com/blankenshipz/garage-audio/issues) or
[a pull request](https://github.com/blankenshipz/garage-audio/pulls).
