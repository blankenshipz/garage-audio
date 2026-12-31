# Streaming codec headroom guide

A song that never goes above 0 dBFS in its samples can still clip your DAC after Spotify Connect, AirPlay or Bluetooth.
This engine estimates by how much, and gives the cut that prevents it, as the first filter of a CamillaDSP configuration.

The code is `garage_audio/streaming_codec_headroom_engine.py`. It needs Python 3 and nothing else. It is read-only: it
plays nothing, measures nothing and changes no setting. Its numbers are a budget with typical allowances, not a
measurement of your stream.

## Quick start

Run these from the top folder of the repository.

```console
$ python3 -m garage_audio.streaming_codec_headroom_engine --list-presets
spotify_320_loud_rock_44k_to_48k_trimmed
    Spotify Connect at 320 kbps, loud rock master, 44.1 kHz into a 48 kHz DSP
bt_sbc_loud_edm_heavy_isp_and_latency_warn
    Bluetooth SBC from a phone, brickwalled EDM, 44.1 kHz into a 48 kHz DSP
flac_lossless_dynamic_jazz_48k_native_safe
    lossless dynamic jazz at 48 kHz all the way, needs no pad
airplay2_alac_ported_sub_guarded
    AirPlay 2 into a system with a ported subwoofer tuned to 30 Hz
unsafe_allow_isp_clipping
    REFUSED: asks to let inter-sample peaks clip
unsafe_positive_makeup_gain
    REFUSED: asks for makeup gain after the pad
```

```console
$ python3 -m garage_audio.streaming_codec_headroom_engine --preset spotify_320_loud_rock_44k_to_48k_trimmed
Codec             spotify_vorbis_320 (Spotify Connect, Ogg Vorbis, 320 kbps)
HF ceiling        20000 Hz
Latency           35 ms
Sample rate       44100 Hz -> 48000 Hz
Master            -0.1 dBFS sample peak, -8 LUFS
Master overshoot  +1.52 dB
Codec overshoot   +0.80 dB
ASRC overshoot    +0.70 dB
Predicted peak    +2.92 dBTP
Ceiling           -1.00 dBTP
Headroom pad      -3.92 dB
Peak after pad    -1.00 dBTP
Limiter           -1.00 dBFS
Enclosure         not given
Subsonic HPF      20 Hz
Flags
  INTER_SAMPLE_CLIPPING_PREVENTED
  ASRC_RESAMPLING_OVERSHOOT_ACTIVE
  NO_POSITIVE_MAKEUP_GAIN_VERIFIED
```

The pad here is -3.92 dB. Turn the amplifier up by as much if you miss the level; never add it back in the DSP.

## Why a stream clips at 0 dBFS

Samples are points on a curve. The DAC draws the curve between them, and its top can lie between two samples. That is an
inter-sample peak (ISP), and its level is given in dBTP, decibels true peak. A sample meter does not see it.

Three things push the true peak above the sample peak, and the engine adds them up:

```text
predicted true peak = master sample peak + master overshoot + codec overshoot + ASRC overshoot
```

- **The master.** Loud masters are limited until their samples sit flat at the ceiling, and the curve swings over it. The
  engine uses 0.4 dB up to -16 LUFS, 0.14 dB more for each LU above that, and 1.8 dB from -6 LUFS.
- **The codec.** Vorbis, AAC, SBC and aptX store an approximation of the waveform. The error can add to a peak, and more
  so at a low bitrate. Lossless FLAC and ALAC add nothing.
- **The resampler.** Most streams are 44.1 kHz and many DSPs run at 48 kHz. The steep filter of the sample rate conversion
  (ASRC) rings at sharp edges, the Gibbs effect. The engine allows 0.7 dB if the rates differ and nothing if they match.

The resampler also calculates new samples at other points of the curve, so a hidden peak becomes a real sample above
0 dBFS. It then clips in the first fixed-point stage or in the DAC.

## Why the pad comes first

CamillaDSP calculates in floating point, where a value above 0 dBFS is still intact. A cut-only `Gain` at the start of the
pipeline brings the whole signal under the ceiling, with no distortion, before a filter can add to it. The limiter at the
end is only a safety net. Without the pad it would work on every loud peak, and you would hear it.

**What the pad cannot do:** repair peaks that were clipped before CamillaDSP. If the player or resampler in front of it
writes 16, 24 or 32 bit integers, everything above 0 dBFS is already cut off there. Lower the output of the player by the
same amount instead, or let it write floating point. Do not do both.

```console
$ python3 -m garage_audio.streaming_codec_headroom_engine --preset spotify_320_loud_rock_44k_to_48k_trimmed --emit-yaml
# Streaming codec headroom: cut-only pad first, limiter last. Calculated, not measured, and not applied.
# The devices are neutral pipes: put your own capture and playback devices in their place.
# The input must already have the samplerate below. Start with the volume down.
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Stdin
    channels: 2
    format: S32_LE
  playback:
    type: Stdout
    channels: 2
    format: S32_LE
filters:
  headroom_pad:
    type: Gain
    parameters:
      gain: -3.92
      scale: dB
      inverted: false
      mute: false
  subsonic_highpass:
    type: Biquad
    parameters:
      type: Highpass
      freq: 20.0
      q: 0.7
  true_peak_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [headroom_pad, subsonic_highpass, true_peak_limiter]
```

The engine writes a configuration only if the [DSP linter](dsp-linter.md) passes it with no violation and no warning. The
devices are neutral pipes, so put in your own. The sample rate is that of the DSP: the input must be converted before it
gets here, or by a `resampler` that you add to `devices`.

## Spotify Connect, AirPlay and Bluetooth

- **Spotify Connect:** choose 320 kbps. It costs 1 dB less headroom than 96 kbps and keeps the top octave.
- **AirPlay:** ALAC is lossless, so only the master and the resampler count. AirPlay 1 has a buffer of about 2 seconds.
- **Bluetooth:** SBC needs the largest pad. All three Bluetooth codecs here are late enough to see in a video; the
  [latency and codec advisor](latency-codec-advisor.md) helps with that.

```console
$ python3 -m garage_audio.streaming_codec_headroom_engine --preset bt_sbc_loud_edm_heavy_isp_and_latency_warn
Codec             bt_sbc (Bluetooth SBC, 328 kbps)
HF ceiling        16000 Hz
Latency           160 ms
Sample rate       44100 Hz -> 48000 Hz
Master            -0.1 dBFS sample peak, -6 LUFS
Master overshoot  +1.80 dB
Codec overshoot   +2.00 dB
ASRC overshoot    +0.70 dB
Predicted peak    +4.40 dBTP
Ceiling           -1.00 dBTP
Headroom pad      -5.40 dB
Peak after pad    -1.00 dBTP
Limiter           -1.00 dBFS
Enclosure         not given
Subsonic HPF      20 Hz
Flags
  INTER_SAMPLE_CLIPPING_PREVENTED
  ASRC_RESAMPLING_OVERSHOOT_ACTIVE
  LOW_BITRATE_CODEC_HEADROOM_WARN
  BLUETOOTH_A_V_LIPSYNC_WARN
  NO_POSITIVE_MAKEUP_GAIN_VERIFIED
```

A dynamic lossless master at the rate of the DSP needs no pad, and none is written:

```console
$ python3 -m garage_audio.streaming_codec_headroom_engine --preset flac_lossless_dynamic_jazz_48k_native_safe
Codec             flac_lossless (Lossless PCM/FLAC, 900 kbps)
HF ceiling        20000 Hz
Latency           15 ms
Sample rate       48000 Hz -> 48000 Hz
Master            -3 dBFS sample peak, -18 LUFS
Master overshoot  +0.40 dB
Codec overshoot   +0.00 dB
ASRC overshoot    +0.00 dB
Predicted peak    -2.60 dBTP
Ceiling           -1.00 dBTP
Headroom pad      none needed
Peak after pad    -2.60 dBTP
Limiter           -1.00 dBFS
Enclosure         not given
Subsonic HPF      20 Hz
Flags
  TRUE_PEAK_HEADROOM_SAFE
  NO_POSITIVE_MAKEUP_GAIN_VERIFIED
```

## Ported subwoofers

Below its tuning a ported driver has no air spring to hold it. With `--enclosure-type ported` you must give the tuning,
and the high-pass must be at least 18 Hz or 0.75 of the tuning, whichever is higher. Without `--sub-hpf-hz` you get exactly
that. The high-pass is on both channels.

```console
$ python3 -m garage_audio.streaming_codec_headroom_engine --preset airplay2_alac_ported_sub_guarded
Codec             airplay2_alac (AirPlay 2, lossless ALAC, 850 kbps)
HF ceiling        20000 Hz
Latency           50 ms
Sample rate       44100 Hz -> 48000 Hz
Master            -0.3 dBFS sample peak, -10 LUFS
Master overshoot  +1.24 dB
Codec overshoot   +0.00 dB
ASRC overshoot    +0.70 dB
Predicted peak    +1.64 dBTP
Ceiling           -1.00 dBTP
Headroom pad      -2.64 dB
Peak after pad    -1.00 dBTP
Limiter           -1.00 dBFS
Enclosure         ported, tuned to 30 Hz
Subsonic HPF      25 Hz
Flags
  INTER_SAMPLE_CLIPPING_PREVENTED
  ASRC_RESAMPLING_OVERSHOOT_ACTIVE
  NO_POSITIVE_MAKEUP_GAIN_VERIFIED
```

## Your own values

Give the codec, the source rate, the sample peak and the loudness. Options also replace single values of a preset.

```console
$ python3 -m garage_audio.streaming_codec_headroom_engine --codec aac_256 --source-sample-rate-hz 44100 --master-sample-peak-dbfs -1 --master-lufs -9 --json
{
  "schema_version": 1,
  "ok": true,
  "codec": "aac_256",
  "codec_description": "AAC-LC",
  "codec_bitrate_kbps": 256,
  "codec_hf_ceiling_hz": 19500,
  "transport_latency_ms": 45.0,
  "source_sample_rate_hz": 44100,
  "dsp_sample_rate_hz": 48000,
  "master_sample_peak_dbfs": -1.0,
  "master_lufs": -9.0,
  "master_isp_db": 1.38,
  "codec_isp_db": 0.9,
  "asrc_isp_db": 0.7,
  "predicted_true_peak_dbtp": 1.98,
  "target_true_peak_ceiling_dbtp": -1.0,
  "headroom_trim_db": -2.98,
  "post_trim_true_peak_dbtp": -1.0,
  "limiter_db": -1.0,
  "enclosure_type": null,
  "fb_hz": null,
  "sub_hpf_hz": 20.0,
  "flags": [
    "INTER_SAMPLE_CLIPPING_PREVENTED",
    "ASRC_RESAMPLING_OVERSHOOT_ACTIVE",
    "NO_POSITIVE_MAKEUP_GAIN_VERIFIED"
  ]
}
```

`--json` with `--emit-yaml` adds the configuration to the JSON as `camilladsp_yaml`.

## Codec table

| Codec | Transport | Bitrate (kbps) | Overshoot (dB) | HF ceiling (Hz) | Latency (ms) |
|---|---|---|---|---|---|
| `flac_lossless` | Lossless PCM/FLAC | about 900 | 0.0 | 20000+ | 15 |
| `airplay_alac` | AirPlay 1, lossless ALAC 44.1 kHz | about 850 | 0.0 | 20000 | 2000 |
| `airplay2_alac` | AirPlay 2, lossless ALAC | about 850 | 0.0 | 20000 | 50 |
| `spotify_vorbis_320` | Spotify Connect, Ogg Vorbis | 320 | +0.8 | 20000 | 35 |
| `spotify_vorbis_160` | Spotify Connect, Ogg Vorbis | 160 | +1.3 | 18000 | 35 |
| `spotify_vorbis_96` | Spotify Connect, Ogg Vorbis | 96 | +1.8 | 15500 | 35 |
| `aac_256` | AAC-LC | 256 | +0.9 | 19500 | 45 |
| `aac_128` | AAC-LC | 128 | +1.6 | 16500 | 55 |
| `bt_sbc` | Bluetooth SBC | 328 | +2.0 | 16000 | 160 |
| `bt_aptx` | Bluetooth aptX | 352 | +1.1 | 19000 | 70 |
| `bt_ldac_990` | Bluetooth LDAC | 990 | +0.5 | 20000 | 110 |

The bitrates of lossless codecs depend on the music. The latencies are nominal; yours depends on the devices.

## Flags

| Flag | Meaning |
|---|---|
| `TRUE_PEAK_HEADROOM_SAFE` | The predicted peak is under the ceiling. No pad. |
| `INTER_SAMPLE_CLIPPING_PREVENTED` | The pad is needed, and brings the peak to the ceiling. |
| `ASRC_RESAMPLING_OVERSHOOT_ACTIVE` | Source and DSP have different rates. |
| `LOW_BITRATE_CODEC_HEADROOM_WARN` | Vorbis 96, AAC 128 or SBC: use a better codec if you can. |
| `BLUETOOTH_A_V_LIPSYNC_WARN` | The transport takes more than 60 ms. AirPlay 1 gets this flag too. |
| `NO_POSITIVE_MAKEUP_GAIN_VERIFIED` | On every result: the pad is 0 dB or a cut. |

## Safety bounds

Anything outside of these is refused with exit status 2 and a reason on stderr. Nothing is calculated or written for it.

| Input | Allowed |
|---|---|
| `codec` | one of the table above |
| `source_sample_rate_hz`, `dsp_sample_rate_hz` | 44100, 48000, 88200, 96000, 176400, 192000 |
| `master_sample_peak_dbfs` | -40 to 0 dBFS |
| `master_lufs` | -40 to -3 LUFS |
| `target_true_peak_ceiling_dbtp` | -12 to -0.1 dBTP, not above `limiter_db`; default -1 |
| `limiter_db` | -12 to -0.1 dBFS; default -1 |
| `fb_hz` | 5 to 200 Hz, required for ported and refused otherwise |
| `sub_hpf_hz` | 10 to 200 Hz; ported at least max(18, 0.75 x `fb_hz`); default 20 Hz if not ported |
| `allow_isp_clipping`, `positive_makeup_gain` | never |

The trim is rounded down to 0.01 dB, so rounding cannot put the peak above the ceiling.

```console
$ python3 -m garage_audio.streaming_codec_headroom_engine --preset unsafe_positive_makeup_gain
error: positive_makeup_gain: refused, the headroom pad only cuts
```

## Tests

```sh
python3 scripts/run-synthetic-tests streaming_codec_headroom_engine.py
```

See also the [amplifier headroom guide](amp-headroom-engine.md), for the watts behind the DAC.
