# Network streaming buffer guide

Why does the music in the garage stutter, and why is the speaker sometimes not in the list at all? These are two different
faults. This engine tells them apart: it takes the signal strength, loss, jitter and buffer that you type in, and answers
with a verdict, the reasons and the exact settings to change.

The code is `garage_audio/network_streaming_buffer_engine.py`. It needs Python 3.9 or later and nothing else. It is read-only:
it sends nothing, measures nothing, writes no file, plays nothing and applies no setting.

## Quick start

Run these from the top folder of the repository:

```console
$ python3 -m garage_audio.network_streaming_buffer_engine --list-presets
ROCK_SOLID             wired_ethernet_snapcast_4zone_solid      Four Snapcast PCM zones on gigabit Ethernet.
DROPOUT_CRITICAL       weak_detached_garage_wifi_flac_dropouts  Hi-res FLAC to a detached garage at the edge of the 5 GHz range.
MARGINAL_STUTTER_RISK  cross_vlan_spotify_connect_mdns_missing  A Spotify speaker on another VLAN without an mDNS reflector.
MARGINAL_STUTTER_RISK  congested_2_4ghz_airplay_buffer_tight    AirPlay 2 to two zones on a busy 2.4 GHz channel with a short buffer.
REFUSED                unsafe_packet_loss_150pct                Refused: a packet loss of 150 % is impossible.
REFUSED                unsafe_zero_buffer_ms                    Refused: a receiver cannot play without a buffer.
```

```console
$ python3 -m garage_audio.network_streaming_buffer_engine --preset weak_detached_garage_wifi_flac_dropouts
Stream: DROPOUT_CRITICAL (weak_detached_garage_wifi_flac_dropouts)
  Link       wifi_5ghz at -79 dBm, loss 2.4 %, jitter 35 ms, round trip 18 ms
  Bandwidth  2.8 of 110 Mbps for 1 zone(s) of dlna_flac, 97.5 % free
  Buffer     500 ms, recommended 674 ms, margin -174 ms
  CamillaDSP chunksize 4096, queuelimit 8
Flags: WIFI_RSSI_MARGIN_CRITICAL, PACKET_LOSS_STUTTER_RISK, BUFFER_UNDER_PROVISIONED, HIRES_OVER_WEAK_WIFI_MISMATCH
What to do:
  1. Run Ethernet to the garage, or put an access point with a wired uplink inside it. The signal is -79 dBm; aim for -65 dBm or better at the speaker.
  2. Raise the receiver buffer from 500 ms to 700 ms or more (+200 ms; the calculated minimum is 674 ms). On a DLNA renderer this is its cache or prebuffer setting.
  3. Step the bitrate down for now, FLAC/PCM -> 320 kbps: transcode FLAC to 320 kbps on the server. The total falls from 2.8 to 0.32 Mbps.
  4. Set chunksize: 4096 and queuelimit: 8 in CamillaDSP. One chunk is then 85.3 ms at 48000 Hz. This smooths short stalls of the local feed and adds delay; it does not replace the receiver buffer.
Read-only: nothing was sent, played, written or applied. Check a configuration with camilladsp --check and start at a low volume.
```

Options replace the values of a preset, so your own case is a preset plus what is different. Without `--preset` the start is
`wired_ethernet_snapcast_4zone_solid`.

```console
$ python3 -m garage_audio.network_streaming_buffer_engine --preset congested_2_4ghz_airplay_buffer_tight --receiver-buffer-ms 350
Stream: ROCK_SOLID (congested_2_4ghz_airplay_buffer_tight)
  Link       wifi_2_4ghz at -66 dBm, loss 0.4 %, jitter 45 ms, round trip 20 ms
  Bandwidth  2 of 36 Mbps for 2 zone(s) of airplay2, 94.4 % free
  Buffer     350 ms, recommended 320 ms, margin +30 ms
  CamillaDSP chunksize 2048, queuelimit 4
Flags: none
What to do:
  1. Set chunksize: 2048 and queuelimit: 4 in CamillaDSP. One chunk is then 42.7 ms at 48000 Hz. This smooths short stalls of the local feed and adds delay; it does not replace the receiver buffer.
Read-only: nothing was sent, played, written or applied. Check a configuration with camilladsp --check and start at a low volume.
```

| Option | Meaning |
|---|---|
| `--preset NAME` | Start from this preset |
| `--list-presets` | List the presets and their verdicts |
| `--json` | Print one JSON object, also for a refusal |
| `--emit-yaml` | Print a CamillaDSP configuration; with `--json` it is in `camilladsp_yaml` |
| `--link-type`, `--protocol` | See the tables below |
| `--rssi-dbm`, `--packet-loss-pct`, `--jitter-ms`, `--rtt-ms` | The link, as you measured it |
| `--bitrate-kbps`, `--zones`, `--receiver-buffer-ms` | The stream |
| `--cross-vlan`, `--mdns-reflector-enabled` | The network; both also have a `--no-` form |
| `--dsp-gain-db`, `--limiter-dbfs` | Only for the YAML |

## Why it stutters

A receiver plays from a buffer. Every late or lost packet takes time out of it, and when it is empty you hear a gap. In a
garage the usual reasons are:

- **A weak signal.** Brick, foil insulation and a metal door leave little of it. The speed is rarely the problem: even
  hi-res FLAC needs only a few Mbps. The problem is that packets are sent again and again, so they arrive late.
- **A busy channel.** 2.4 GHz is shared with neighbours and Bluetooth. The signal can look fine while the jitter is high.
- **A mesh with two hops.** Every packet is sent twice, which halves the throughput and adds jitter.
- **A buffer that is too short.** Snapcast and AirPlay keep rooms together with a fixed buffer. Every room needs it to be
  long enough for the worst link.

## Why the speaker disappears

Spotify Connect, AirPlay and Snapcast find speakers with mDNS. This is multicast that stays inside its own network, and a
router does not pass it on. With the phone on one VLAN and the speaker on another, the list is empty although the network is
fast. An mDNS reflector repeats these messages between the VLANs. The firewall must also let the player connect to the
speaker, because the reflector carries only the discovery.

DLNA is different: it uses SSDP on UDP port 1900, and an mDNS reflector does not help it. The flag is the same, and the
advice says so.

```console
$ python3 -m garage_audio.network_streaming_buffer_engine --preset cross_vlan_spotify_connect_mdns_missing
Stream: MARGINAL_STUTTER_RISK (cross_vlan_spotify_connect_mdns_missing)
  Link       wifi_5ghz at -58 dBm, loss 0.1 %, jitter 6 ms, round trip 5 ms
  Bandwidth  0.32 of 320 Mbps for 1 zone(s) of spotify_connect, 99.9 % free
  Buffer     1000 ms, recommended 200 ms, margin +800 ms
  CamillaDSP chunksize 1024, queuelimit 4
Flags: MULTICAST_MDNS_DISCOVERY_RISK
What to do:
  1. Turn on an mDNS reflector between the two VLANs (on the router, or Avahi with enable-reflector=yes on a host that is in both), and allow UDP port 5353 to it. Also allow the player to open connections to the speaker, since the reflector only carries the discovery.
Read-only: nothing was sent, played, written or applied. Check a configuration with camilladsp --check and start at a low volume.
```

A missing reflector does not make a running stream stutter. The verdict is still not `ROCK_SOLID`, because a speaker that
cannot be found is not reliable.

## The formulas

```text
total_mbps                = bitrate_kbps * zones / 1000
effective_throughput_mbps = nominal throughput * RSSI quality
RSSI quality              = (rssi_dbm + 90) / 40, from 0 to 1; always 1 on a wire
headroom_mbps             = effective_throughput_mbps - total_mbps
headroom_ratio            = headroom_mbps / effective_throughput_mbps
loss_penalty_ms           = 200 per 1 % of packet loss, at most 2000
recommended_buffer_ms     = max(200, 4 * jitter_ms + 3 * rtt_ms + loss_penalty_ms)
buffer_margin_ms          = receiver_buffer_ms - recommended_buffer_ms
```

| `link_type` | Nominal throughput | RSSI |
|---|---|---|
| `ethernet_1g` | 940 Mbps | optional, not used |
| `wifi_5ghz` | 400 Mbps | required |
| `wifi_2_4ghz` | 60 Mbps | required |
| `mesh_backhaul_2hop` | 200 Mbps, half of 5 GHz | required |
| `powerline_bridge` | 80 Mbps | optional, not used |

These are planning estimates of what really gets through, not measurements of your network. The protocols are
`spotify_connect`, `airplay2`, `snapcast_pcm` and `dlna_flac`.

## Flags and verdicts

| Flag | Raised when |
|---|---|
| `WIFI_RSSI_MARGIN_CRITICAL` | RSSI below -75 dBm on Wi-Fi or mesh |
| `PACKET_LOSS_STUTTER_RISK` | Packet loss of 0.5 % or more |
| `BUFFER_UNDER_PROVISIONED` | Receiver buffer below the recommended one |
| `HIRES_OVER_WEAK_WIFI_MISMATCH` | 1411 kbps or more over Wi-Fi or mesh, with RSSI below -70 dBm or loss of 0.5 % or more |
| `MULTICAST_MDNS_DISCOVERY_RISK` | Player and speaker on different VLANs without a reflector |

The first verdict that applies counts. `verdict_reasons` in the JSON names every reason.

| Verdict | When |
|---|---|
| `DROPOUT_CRITICAL` | RSSI below -80 dBm on Wi-Fi or mesh; or loss of 2 % or more; or no headroom; or a buffer that is too small together with `WIFI_RSSI_MARGIN_CRITICAL` or `PACKET_LOSS_STUTTER_RISK` |
| `MARGINAL_STUTTER_RISK` | Any flag, or a headroom ratio below 0.5 |
| `ROCK_SOLID` | Everything else |

## Tune the buffers

1. **Fix the link first.** Ethernet, or an access point in the garage with a wired uplink, removes the cause.
2. **Then raise the receiver buffer** to the value in the advice, which is the recommended one rounded up to the next 50 ms.
   On Snapcast it is `buffer` in the `[stream]` section of `snapserver.conf`. Many closed speakers have no such setting.
   A longer buffer makes play and pause feel slower, and video goes out of sync.
3. **Step the bitrate down** to 320 kbps until the link is better.
4. **CamillaDSP comes last.** It is behind the receiver, so it cannot bring back a packet that came too late. A larger
   `chunksize` only smooths short stalls of the local feed, and adds delay.

| Link | Condition | `chunksize` | `queuelimit` |
|---|---|---|---|
| calm | Everything else | 1024 | 4 |
| elevated | Loss of 0.5 % or more, or jitter of 10 ms or more | 2048 | 4 |
| severe | Loss of 2 % or more, or jitter of 50 ms or more | 4096 | 8 |

## Emit the configuration

```console
$ python3 -m garage_audio.network_streaming_buffer_engine --preset wired_ethernet_snapcast_4zone_solid --emit-yaml
# ROCK_SOLID (wired_ethernet_snapcast_4zone_solid). Read-only: nothing was sent, played, written or applied. Check a configuration with camilladsp --check and start at a low volume.
# Set both devices and the samplerate of your source.
devices:
  samplerate: 48000
  chunksize: 1024
  queuelimit: 4
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  stream_trim:
    type: Gain
    parameters:
      gain: -3.0
      scale: dB
      inverted: false
  safety_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [stream_trim, safety_limiter]
```

The text is read back and must pass the [DSP linter](dsp-linter.md) without a violation or a warning before it is printed. Set both
devices and the sample rate of your source, run `camilladsp --check`, and start at a low volume. This is a plain stereo
chain: active speakers need their crossover and tweeter protection as well.

## Exit codes and safety bounds

| Exit code | Meaning |
|---|---|
| 0 | A diagnosis, whatever its verdict |
| 2 | Refused values or wrong arguments. One line on stderr, or with `--json` an object with `error.code` on stdout |

```console
$ python3 -m garage_audio.network_streaming_buffer_engine --preset unsafe_packet_loss_150pct --json
{
  "schema_version": 1,
  "kind": "network_streaming_buffer",
  "ok": false,
  "refused": true,
  "read_only": true,
  "error": {
    "code": "packet_loss_out_of_range",
    "field": "packet_loss_pct",
    "message": "packet_loss_pct: must be from 0 to 100"
  }
}
```

| Refused | `error.code` |
|---|---|
| Unknown link type, protocol or preset | `unknown_link_type`, `unknown_protocol`, `unknown_preset` |
| RSSI above 0 or below -120 dBm | `rssi_out_of_range` |
| No RSSI on Wi-Fi or mesh | `missing_rssi` |
| Packet loss below 0 or above 100 % | `packet_loss_out_of_range` |
| Jitter or round trip below 0 or above 60000 ms | `jitter_out_of_range`, `rtt_out_of_range` |
| Bitrate of 0 or less, or above 1000000 kbps | `bitrate_out_of_range` |
| Zones not a whole number from 1 to 16 | `zones_out_of_range` |
| Receiver buffer of 0 or less, or above 600000 ms | `receiver_buffer_out_of_range` |
| CamillaDSP gain above 0 dB or below -60 dB | `unsafe_gain` |
| Limiter outside -12 to -0.1 dBFS | `unsafe_limiter` |
| NaN, infinity, or a value of another type | `invalid_number`, `invalid_boolean` |
| Unknown or missing field, or wrong arguments | `unknown_field`, `missing_field`, `invalid_input`, `invalid_arguments` |

The presets `unsafe_packet_loss_150pct` and `unsafe_zero_buffer_ms` show two of these refusals.

## What it cannot know

Interference, bursts of loss, roaming, other traffic, clock drift and the buffers inside a closed speaker are not in the
model. Measure at the place of the speaker, while the compressor or the welder is running, and use the worst values.

## See also

- [Network audio advisor](network-audio-advisor.md): bandwidth and signal strength from distance and walls. It uses a stricter
  RSSI limit and other buffer factors, so its results can differ.
- [Latency and codec advisor](latency-codec-advisor.md): what a longer buffer does to video and to playing along.
