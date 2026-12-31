# Network audio advisor

Music that stutters in the garage often has a network cause: a link that is too slow for all zones, a metal door in the way of
the Wi-Fi, or a playback buffer that is too small. The network audio advisor estimates all three from values that you give it. It
also checks a finished result. The code is in `garage_audio/network_audio_advisor.py` (standard library only) and is used
[from Python](#examples). There is no command.

It is read-only: it does not use the network, reads no sensor, opens no file or device, writes nothing and applies nothing. Every
result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

**It is no measurement.** A `pass` says that the stated values are plausible, not that playback will be free of dropouts. Read the
[limitations](#limitations) first. For the timing between rooms, see [Zone sync](zone-sync.md). To write an advisor of your own,
see [Contribute an advisor](guides/contributing-advisors.md).

Turn the volume down before you change a network or a buffer that is playing.

## Functions

| Function | What it does |
|---|---|
| `plan_stream_bandwidth(payload)` | Checks whether a link carries the streams of all zones |
| `evaluate_wifi_link(payload)` | Estimates the signal and the signal-to-noise ratio at a Wi-Fi speaker |
| `evaluate_jitter_buffer(payload)` | Checks a playback buffer against the delay, the jitter and the loss of the network |
| `audit_network_audio_plan(inputs, result)` | Checks a result of the other three against its inputs. Never raises |
| `error_payload(error)` | Turns a refusal into `{"code", "message"}` |

## Formulas

### Bandwidth

```text
PCM kbps    = sample rate * bit depth * channels / 1000
encoded     = the codec's share of PCM, or its fixed rate * channels / 2
on the wire = encoded * 1.08                    RTP or TCP, IP and link headers
all zones   = on the wire * zone count / 1000   in Mbps
usable      = practical throughput * airtime factor
utilization = all zones / usable * 100
```

| `codec` | Encoded rate |
|---|---|
| `pcm` | The PCM rate. If the sender pads 24-bit samples to 32 bits, state a `bit_depth` of 32 |
| `flac` | 0.70 of PCM |
| `alac` | 0.72 of PCM |
| `airplay2` | Counted as ALAC, 0.72 of PCM |
| `spotify_ogg_320` | 320 kbps for stereo |
| `opus_256`, `aac_256` | 256 kbps for stereo |

The shares for FLAC and ALAC are for loud and dense music. Each zone is taken to get its own copy of the stream (unicast).

The practical throughput is the one you measured, or else a cautious value from this table:

| `link_type` | Practical in Mbps | Usable in Mbps |
|---|---|---|
| `ethernet_1000` | 900 | 900 |
| `ethernet_100` | 94 | 94 |
| `wifi_6` | 400 | 200 |
| `wifi_5` | 250 | 125 |
| `wifi_4` | 60 | 30 |
| `moca` | 400 | 400 |

Wi-Fi is half-duplex and shared: a stream from a server on Wi-Fi is sent twice, and neighbours take airtime too. Its airtime factor
is therefore 0.5, **also for a throughput that you measured**. For a wire it is 1.

### Wi-Fi link

`d` is the distance in m and `f` the band in GHz:

```text
free-space loss = 20 log10(d) + 20 log10(1000 f) - 27.55        from 1 m
free-space loss = 20 log10(4 pi d / wavelength)                 below 1 m
RSSI            = transmit power + both antenna gains - free-space loss - loss of all obstacles
SNR             = RSSI - noise floor
```

With `shop_emi_risk` the noise floor is raised by 10 dB, a planning allowance for welders, motor drives, chargers and LED drivers.

#### Obstacle losses

The loss of one obstacle in dB:

| Type | 2.4 GHz | 5 GHz | 6 GHz |
|---|---|---|---|
| `drywall` | 3 | 4 | 5 |
| `wood_door` | 3 | 4 | 5 |
| `insulated_exterior_wall` | 6 | 8 | 9 |
| `brick` | 8 | 12 | 14 |
| `concrete_cmu` | 12 | 18 | 20 |
| `metal_garage_door` | 20 | 26 | 28 |
| `foil_radiant_barrier` | 25 | 30 | 32 |

They are planning values, not the rating of any product. Thickness, moisture and reinforcement change them a lot.

### Jitter buffer

```text
network need = 4 * p99 jitter + 2 * round trip + loss allowance
minimum      = the larger of the floor and the network need
headroom     = configured buffer / minimum
frames       = ms * sample rate / 1000
```

The floor is 60 ms for synchronized rooms and 30 ms for a single one. The loss allowance is 40 ms from a loss of 0.5 %, to leave time
for sending again, and otherwise 0.

## Bandwidth input

| Field | Values |
|---|---|
| `codec` | One from the [codec table](#bandwidth), required |
| `sample_rate_hz` | A whole number, 44100 to 192000, default 48000 |
| `bit_depth` | 16, 24 or 32, default 24 |
| `channels` | A whole number, 1 to 8, default 2 |
| `zone_count` | A whole number, 1 to 64, required |
| `link_type` | One from the [link table](#bandwidth), required. The slowest link that all these streams share |
| `measured_throughput_mbps` | 0.001 to 100000 Mbps. Takes the place of the table value |

Sample rate and bit depth do not change `spotify_ogg_320`, `opus_256` and `aac_256`.

## Bandwidth result

| Field | Meaning |
|---|---|
| `pcm_kbps` | The uncompressed rate of the stated format |
| `encoded_kbps_per_stream`, `wire_kbps_per_stream` | One stream before and after the headers |
| `framing_factor` | 1.08 |
| `aggregate_mbps` | All zones on the wire |
| `practical_throughput_mbps`, `throughput_source` | The throughput used, and `measured` or `lookup`, from the table |
| `half_duplex`, `airtime_factor` | `true` and 0.5 for Wi-Fi, `false` and 1 for a wire |
| `usable_throughput_mbps` | Throughput times airtime factor |
| `utilization_pct`, `headroom_mbps` | The share that is used, and what is left. Headroom is negative if the link is too slow |
| `max_pass_utilization_pct`, `max_warn_utilization_pct` | 30 and 50 |

## Wi-Fi input

| Field | Values |
|---|---|
| `band_ghz` | 2.4, 5 or 6, required |
| `distance_m` | 0.001 to 1000 m, required |
| `tx_power_dbm` | Transmit power, -30 to 40 dBm, default 20 |
| `tx_gain_dbi` | Antenna gain of the sender, -20 to 40 dBi, default 3 |
| `rx_gain_dbi` | Antenna gain of the receiver, -20 to 40 dBi, default 2 |
| `obstacles` | Types from the [obstacle table](#obstacle-losses), default none |
| `noise_floor_dbm` | -120 to -20 dBm, default -92 |
| `bluetooth_coexistence` | `true` if Bluetooth is active nearby, default `false` |
| `shop_emi_risk` | `true` if shop equipment runs while you listen, default `false` |

`obstacles` can be written in three ways, which mean the same here:

- a list of types: `["drywall", "drywall", "brick"]`
- a list of objects: `[{"type": "drywall", "count": 2}, {"type": "brick"}]`, with a `count` of 1 if it is not given
- one object: `{"drywall": 2, "brick": 1}`

The same `type` given twice is added up. The total for each type is a whole number from 1 to 64.

## Wi-Fi result

| Field | Meaning |
|---|---|
| `eirp_dbm` | Transmit power plus the gain of the sending antenna |
| `fspl_db` | Free-space loss |
| `obstacle_loss_db` | All obstacles together |
| `obstacle_breakdown` | For each `type` the `count`, `loss_each_db` and `loss_db` |
| `rssi_dbm`, `snr_db` | Signal, and signal-to-noise ratio |
| `emi_noise_penalty_db`, `effective_noise_floor_dbm` | 10 or 0, and the noise floor with it |
| `minimum_rssi_dbm`, `target_rssi_dbm` | -75 and -65 |
| `minimum_snr_db`, `target_snr_db` | 18 and 25 |

## Buffer input

| Field | Values |
|---|---|
| `rtt_ms` | Round trip, 0 to 10000 ms, required |
| `jitter_p99_ms` | The jitter that 99 % of the packets stay below, 0 to 10000 ms, required |
| `packet_loss_pct` | 0 to 100 %, required |
| `configured_buffer_ms` | 0.001 to 100000 ms, required |
| `multi_room_sync` | `true` if several rooms play in sync, default `true` |
| `sample_rate_hz` | A whole number, 44100 to 192000, default 48000. Only used for the frames |

## Buffer result

| Field | Meaning |
|---|---|
| `buffer_floor_ms`, `loss_allowance_ms`, `network_need_ms` | As in the formulas |
| `min_safe_buffer_ms` | The minimum |
| `recommended_buffer_ms` | 1.35 times the minimum, rounded up to a whole ms |
| `headroom_ratio`, `target_headroom_ratio` | The configured buffer divided by the minimum, and 1.35 |
| `configured_buffer_frames`, `min_safe_buffer_frames` | Samples per channel. They can be fractions |

## Status rules

| Function | Check | Fails | Warns |
|---|---|---|---|
| Bandwidth | `utilization` | Above 50 % | Above 30 % and up to 50 % |
| Wi-Fi | `rssi` | Below -75 dBm | From -75 to below -65 dBm |
| Wi-Fi | `snr` | Below 18 dB | From 18 to below 25 dB |
| Wi-Fi | `bluetooth_coexistence` | | Active Bluetooth at 2.4 GHz. It does not matter at 5 and 6 GHz |
| Buffer | `packet_loss` | 2 % or more, however large the buffer is | From 0.5 % to below 2 % |
| Buffer | `buffer_size` | Below the minimum | From 1 to below 1.35 times the minimum |

**Exactly at a limit:** 30 % passes and 50 % warns. An RSSI of -65 dBm, an SNR of 25 dB and a headroom of 1.35 pass; -75 dBm, 18 dB
and a headroom of 1 warn. A loss of 0.5 % warns, and one of 2 % fails.

Calculated values are judged as reported, rounded to 6 decimals. The messages have 2 decimals and are never rounded to the better
side.

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `stream_bandwidth`, `wifi_link`, `jitter_buffer` or `audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | `ok` is `false` only if the status is `fail`. The others are `pass` and `warn` |
| `checks` | Each with `name`, `status` and `message` |
| `warnings`, `violations` | The messages that warn or fail |
| `recommendations` | What to do |
| `safety_note` | What the result does not cover |
| `inputs` | The values used, with the defaults. Not in an audit |

## Examples

Run them from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output.

### Zones on an old Wi-Fi network

```python
from garage_audio.network_audio_advisor import plan_stream_bandwidth

for codec, zones in (('flac', 4), ('pcm', 4), ('pcm', 8), ('opus_256', 8)):
    report = plan_stream_bandwidth({'codec': codec, 'zone_count': zones, 'link_type': 'wifi_4'})
    print(codec, zones, report['status'], report['wire_kbps_per_stream'], report['aggregate_mbps'], report['utilization_pct'])
```

```text
flac 4 pass 1741.824 6.967296 23.22432
pcm 4 warn 2488.32 9.95328 33.1776
pcm 8 fail 2488.32 19.90656 66.3552
opus_256 8 pass 276.48 2.21184 7.3728
```

### A measured throughput

```python
from garage_audio.network_audio_advisor import plan_stream_bandwidth

report = plan_stream_bandwidth({'codec': 'flac', 'sample_rate_hz': 96000, 'zone_count': 6, 'link_type': 'wifi_5',
                                'measured_throughput_mbps': 80})
print(report['status'], report['throughput_source'], report['usable_throughput_mbps'], report['headroom_mbps'])
for text in report['violations'] + report['warnings']:
    print('*', text)
```

```text
fail measured 40.0 19.098112
* 6 x flac needs 20.91 Mbps, which is 52.26 % of the 40 Mbps that wifi_5 can use, above the maximum of 50 %.
```

### Wi-Fi through a metal garage door

```python
from garage_audio.network_audio_advisor import evaluate_wifi_link

for band, obstacles in ((5, []), (5, ['metal_garage_door']), (5, {'metal_garage_door': 1, 'concrete_cmu': 1})):
    report = evaluate_wifi_link({'band_ghz': band, 'distance_m': 10, 'obstacles': obstacles})
    print(report['status'], report['fspl_db'], report['obstacle_loss_db'], report['rssi_dbm'], report['snr_db'])
    for text in report['violations'] + report['warnings']:
        print('*', text)
```

```text
pass 66.4294 0.0 -41.4294 50.5706
warn 66.4294 26.0 -67.4294 24.5706
* The signal (RSSI) is -67.43 dBm; at least -65 dBm is recommended for lossless and multi-room playback.
* The signal-to-noise ratio is 24.57 dB; at least 25 dB is recommended for lossless and multi-room playback.
fail 66.4294 44.0 -85.4294 6.5706
* The signal (RSSI) is -85.43 dBm, below the minimum of -75 dBm.
* The signal-to-noise ratio is 6.57 dB, below the minimum of 18 dB.
```

### A buffer for synchronized rooms

```python
from garage_audio.network_audio_advisor import evaluate_jitter_buffer

network = {'rtt_ms': 5, 'jitter_p99_ms': 20, 'packet_loss_pct': 0.1}
for buffer in (80, 100, 150):
    report = evaluate_jitter_buffer({**network, 'configured_buffer_ms': buffer})
    print(report['status'], report['min_safe_buffer_ms'], report['headroom_ratio'], report['configured_buffer_frames'],
          report['recommended_buffer_ms'])
```

```text
fail 90.0 0.888889 3840.0 122
warn 90.0 1.111111 4800.0 122
pass 90.0 1.666667 7200.0 122
```

## Audit

`audit_network_audio_plan(inputs, result)` checks a result that comes from somewhere else, for example from a file or an agent.
`inputs` is `{"function": ..., "payload": ...}`: the name in `function` says which of the other three functions made the result,
and `payload` is what was given to it. `result` is the whole result. The advisor works everything out again and compares.

| Check | Fails if |
|---|---|
| `structure` | The result is not readable, has an unknown field, or does not belong to its inputs |
| `read_only` | `applied` or `live_sound_changed` is missing, or is anything but `false`, anywhere. 0 is not `false` |
| `figures` | A rate, throughput, loss, level, ratio or buffer differs |
| `verdict` | A status, check, message or piece of advice differs |

**`ok` means that the result is genuine, not that the network is good.** An honest report of a link that fails is `ok` with
`Stated risk` warnings. The state of the plan is in `recomputed_ok` and `recomputed_status`, and `audited_function` says which
function was used. They are `null` if they could not be worked out. `errors` has the same content as `violations`.

```python
import json
from garage_audio.network_audio_advisor import audit_network_audio_plan, evaluate_jitter_buffer

payload = {'rtt_ms': 5, 'jitter_p99_ms': 20, 'packet_loss_pct': 3, 'configured_buffer_ms': 500}
inputs = {'function': 'evaluate_jitter_buffer', 'payload': payload}
result = json.loads(json.dumps(evaluate_jitter_buffer(payload)))
audit = audit_network_audio_plan(inputs, result)
print(audit['ok'], audit['status'], audit['recomputed_ok'], audit['recomputed_status'], len(audit['errors']))

result['ok'], result['status'] = True, 'pass'
audit = audit_network_audio_plan(inputs, result)
print(audit['ok'], audit['status'], audit['recomputed_ok'], audit['recomputed_status'])
for text in audit['errors']:
    print('*', text)
```

```text
True warn False fail 0
False fail False fail
* ok: does not match what the inputs give.
* status: does not match what the inputs give.
```

The audit never raises. What it cannot read is an error, and the checks that it could not make are `skipped`. Figures must agree
exactly, but 60 is the same as 60.0. It lists at most five differences for each check, and the number of the others. NaN or an
infinity anywhere in `inputs` or `result` fails.

## Errors

A network that is understood but bad is a result with `ok` false. Input that cannot be understood raises
`NetworkAudioAdvisorError`, a `ValueError` with a `message` and a `code`:

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above, or an unknown type in an `obstacles` object |
| `missing_field` | A required field is missing |
| `too_large` | More than 1000 values, 12 levels, 10000 characters in a text, 64 bits in an integer, or 1 MiB |

`true` and `"4"` are not numbers, 0 and 1 are not `false` and `true`, and a count has to be 4, not 4.0. `None` counts as not
given. A result that is audited may have up to 5000 values.

## Limitations

- **The values are taken as stated.** Measure the throughput, the signal, the jitter and the loss at the place of the speaker, with
  the garage door closed and the usual equipment running. A measurement is better than any table here.
- Reflections, fading, interference from neighbours, antenna patterns and roaming are left out. A real signal can be many dB away
  from the estimate. Within a few centimetres of an antenna the formula is not realistic.
- Only one direction is judged. A speaker often sends with less power than the access point, so the way back can be the weaker one.
- The transmit power is not checked against the limits of your country.
- Other traffic on the link, multicast, mesh hops, and the CPU of the server and the speakers are left out.
- Loss often comes in bursts, which an average hides. Clock drift between rooms is not judged; a larger buffer does not cure it.
- A larger buffer delays the sound. That matters for video and for live monitoring.
