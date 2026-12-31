# Network audio, Wi-Fi RF and jitter-buffer tuning

How to get rid of dropouts in a detached or metal-sided garage that plays music from Music Assistant, AirPlay, Spotify Connect or
Snapcast: why they happen, when to use a wire, which signal to aim for, and how large the playback buffer should be. A small script
checks all of it at once.

> **Status:** the presets of the script are **illustrative assumptions**, and its results are planning figures, not measurements. A
> `PASS` says that the stated values are plausible, not that the music will never stop. The index in
> [docs/README.md](../README.md) does not list this page yet.

| File | What it is |
|---|---|
| [`diagnose_network_audio.py`](../../examples/network-audio/diagnose_network_audio.py) | The script. Standard library only, uses no network, writes no file |
| [`test_network_audio_example.py`](../../examples/network-audio/test_network_audio_example.py) | Its tests |
| [Network audio advisor](../network-audio-advisor.md) | `garage_audio.network_audio_advisor`: every formula, threshold and limitation |

## The short version

1. **Use a wire if you can.** Ethernet first, MoCA if there is already coax. Wire the server too.
2. If the garage needs Wi-Fi, put an access point **inside** it and feed that access point by a wire or a point-to-point bridge.
3. Measure at the speaker, with the garage door **closed** and the shop equipment **running**.
4. Aim for an RSSI of -65 dBm or better, an SNR of 25 dB or better and a packet loss below 0.5 %.
5. Tune the buffer **last**. It hides jitter, but it does not repair a bad link.

Turn the volume down before you change a network or a buffer that is playing. The music can come back suddenly.

## Why network audio drops out in a garage

A player holds a small reserve of sound, the jitter buffer. If the next packets arrive after the reserve has run out, you hear a gap.
A web page would only load a little later. In a garage, several causes come together:

| Cause | What happens | Typical sign |
|---|---|---|
| Metal door, metal siding, foil radiant barrier | They reflect and block radio waves | Fine with the door open, dropouts with it closed |
| Distance | The signal gets weaker, and 5 and 6 GHz lose more than 2.4 GHz | Dropouts only at the far end |
| 2.4 GHz congestion | Few channels, shared with neighbours, Bluetooth and many small devices | Dropouts in the evening, although the signal looks strong |
| Shop EMI | Welders, motor drives, chargers and LED drivers raise the noise | Dropouts when a tool or a light is switched on |
| Half-duplex, shared airtime | Only one device on a channel sends at a time | More zones, or a large download, make it worse |

### What walls and doors cost

These are the advisor's planning values, the loss in dB of **one** obstacle. They are not the rating of any product:

| Obstacle | 2.4 GHz | 5 GHz | 6 GHz |
|---|---|---|---|
| `drywall` | 3 | 4 | 5 |
| `wood_door` | 3 | 4 | 5 |
| `insulated_exterior_wall` | 6 | 8 | 9 |
| `brick` | 8 | 12 | 14 |
| `concrete_cmu` | 12 | 18 | 20 |
| `metal_garage_door` | 20 | 26 | 28 |
| `foil_radiant_barrier` | 25 | 30 | 32 |

Every 10 dB is a factor of ten in power, so 20 dB leaves one hundredth of the signal.

**Metal siding has no entry of its own.** Using `metal_garage_door` for it is a judgement of this guide. The real path is often a leak
through a window or a gap, or a reflection, and the advisor calculates neither. Measure before you trust the estimate.

What that means 20 m from the access point, with the advisor's default transmit power, antennas and noise floor:

| In the way | 2.4 GHz: RSSI / SNR | Result | 5 GHz: RSSI / SNR | Result |
|---|---|---|---|---|
| Nothing | -41.07 dBm / 50.93 dB | `pass` | -47.45 dBm / 44.55 dB | `pass` |
| Insulated exterior wall | -47.07 dBm / 44.93 dB | `pass` | -55.45 dBm / 36.55 dB | `pass` |
| Metal garage door | -61.07 dBm / 30.93 dB | `pass` | -73.45 dBm / 18.55 dB | `warn` |
| Foil radiant barrier | -66.07 dBm / 25.93 dB | `warn` | -77.45 dBm / 14.55 dB | `fail` |
| Exterior wall and metal door | -67.07 dBm / 24.93 dB | `warn` | -81.45 dBm / 10.55 dB | `fail` |

So 5 GHz is the better band **inside** the garage, but seldom the way **into** it. 2.4 GHz gets further and is the more crowded band. An
access point inside the metal shell avoids the choice.

### Why shared airtime matters

On Wi-Fi, all devices on a channel take turns. If the server is on the same Wi-Fi, each stream is sent twice: to the access point and on
to the speaker. A wireless repeater or mesh node can add another turn. This is why **wiring the server helps even if every speaker stays
on Wi-Fi**. The advisor halves the Wi-Fi throughput for all this.

## Ethernet, MoCA or a wireless bridge

All three can feed an access point or a switch in the garage. A general comparison:

| | Ethernet | MoCA over coax | 5 GHz point-to-point bridge |
|---|---|---|---|
| **Reliability** | Best | Very good on sound coax with suitable splitters | Good with a clear line of sight; it is still radio |
| **Latency and jitter** | Lowest and steadiest | A little higher than Ethernet, usually steady | Varies more: interference, retries, weather and moving obstacles |
| **Shared medium** | No, with a switch | Yes, between the MoCA adapters | Yes, half-duplex |
| **Cost and effort** | Cheap parts, but a trench or conduit is work | Adapters at both ends, little work **if the coax exists** | Two outdoor radios, mounting and aiming, no trench |
| **Fits when** | You can run a cable, or a trench is open anyway | Coax already runs to the garage | No cable is possible, and the radios can see each other |
| **Poor fit when** | There is no safe way for the cable | You would have to lay the coax first: lay Ethernet or fiber instead | Trees, vehicles or buildings are in the way |

**Ethernet.** Between two buildings, **fiber is the safer choice**: it conducts no lightning surge and does not join the grounds of both
buildings. For copper, use cable rated for outdoor or direct burial, with surge protection, and stay within 100 m. Keep it out of the
conduit of the mains wiring, and ask an electrician about the rules for bonding. See also
[star grounding and hum](power-and-rack-safety.md#star-grounding-and-hum).

**MoCA.** Check that it can share the coax with your cable or satellite service. Often it needs a filter at the point of entry. Replace
splitters that are not rated for the frequencies of MoCA, and remove those that nobody needs.

**Point-to-point bridge.** Mount both radios **outside** the metal, facing each other, and run a short cable through the wall to an access
point or switch inside. Some 5 GHz channels are shared with radar: a radio must leave them when it detects radar, which can interrupt the
music. Follow the rules of your country for outdoor channels and transmit power. Use surge protection, and never work on a roof or mast near
a power line or in a storm.

The advisor has **no link type for a bridge**. Take the Wi-Fi type that is closest, and always state the throughput you measured over
the whole path with `--measured-throughput-mbps`.

A bridge or a wire replaces only the way to the garage. If the last metres to the speaker are Wi-Fi, check those as well. The slowest
shared link counts.

## Signal targets: RSSI and SNR

**RSSI** is the strength of the signal. It is negative, and closer to 0 is stronger. **SNR** is its distance from the noise. You need both.

| | Fails | Warns | Passes |
|---|---|---|---|
| RSSI | Below -75 dBm | From -75 to below -65 dBm | -65 dBm or better |
| SNR | Below 18 dB | From 18 to below 25 dB | 25 dB or better |
| Bluetooth | | Active at 2.4 GHz | Not active, or the speaker uses 5 or 6 GHz |

`SNR = RSSI - noise floor`. The default noise floor is -92 dBm, and **shop equipment (`shop_emi_risk`) raises it by 10 dB**. That moves the
target:

| | Noise floor | RSSI needed for an SNR of 18 dB | For 25 dB |
|---|---|---|---|
| Quiet garage | -92 dBm | -74 dBm | -67 dBm |
| Shop equipment running | -82 dBm | -64 dBm | -57 dBm |

In a working shop, a signal of -65 dBm is therefore **not** enough. The 10 dB are a planning allowance; real interference comes in bursts and
differs from tool to tool.

**Estimated or measured?** The advisor only *estimates* the RSSI, from band, distance and obstacles. If you have a reading, give it to the
script with `--rssi-dbm`. The script judges it with the same thresholds, as a **separate** check. The estimate stays, and the worse of the
two decides. If they are far apart, trust the measurement and look for what the estimate does not know.

## Bandwidth: rarely the problem on a wire

| Codec | Encoded rate | On the wire, 44.1 kHz / 16 bit | On the wire, 48 kHz / 24 bit |
|---|---|---|---|
| `pcm` | Sample rate * bit depth * channels | 1524.10 kbps | 2488.32 kbps |
| `flac` | 0.70 of PCM | 1066.87 kbps | 1741.82 kbps |
| `alac`, `airplay2` | 0.72 of PCM | 1097.35 kbps | 1791.59 kbps |
| `spotify_ogg_320` | 320 kbps | 345.60 kbps | 345.60 kbps |
| `opus_256`, `aac_256` | 256 kbps | 276.48 kbps | 276.48 kbps |

These are stereo streams, including a factor of **1.08** for the headers (framing). The shares for FLAC and ALAC are for loud, dense music.

- **Every zone gets its own copy** (unicast). Four zones need four times the rate.
- **Choose the codec of the link into the garage**, not that of the music service. If a server receives Spotify and sends FLAC on to the
  speaker, `flac` is the right choice. If the speaker itself is the Spotify Connect device, it is `spotify_ogg_320`.
- **Wi-Fi counts half.** The airtime factor is 0.5 for Wi-Fi, also for a throughput that you measured, and 1 for a wire.

Without a measurement, the script uses **the advisor's cautious planning values** (`PRACTICAL_THROUGHPUT_MBPS`). They are not product data:

| `--link-type` | Practical in Mbps | Usable after the airtime factor |
|---|---|---|
| `ethernet_1000` | 900 | 900 |
| `ethernet_100` | 94 | 94 |
| `moca` | 400 | 400 |
| `wifi_6` | 400 | 200 |
| `wifi_5` | 250 | 125 |
| `wifi_4` | 60 | 30 |

`utilization = all zones / usable throughput`: **up to 30 % passes, up to 50 % warns, and above that fails**. For example, four PCM zones at
48 kHz and 24 bit use 33.18 % of `wifi_4` and get a warning, and four FLAC zones use 23.22 % and pass. That assumes a good link nearby.
Behind a metal door the real throughput can be a small part of it, so measure it.

## Tuning the jitter buffer

A larger buffer survives longer gaps, but the sound comes out later. The advisor calculates the smallest safe one:

```text
network need = 4 * p99 jitter + 2 * RTT + (40 ms if the loss is 0.5 % or more)
minimum      = the larger of the floor and the network need
               floor: 60 ms for synchronized rooms, 30 ms for a single room
headroom     = configured buffer / minimum
recommended  = 1.35 * minimum, rounded up to a whole ms
```

- **Headroom:** below 1 fails, below 1.35 warns.
- **Packet loss:** 2 % or more fails **however large the buffer is**, and 0.5 % or more warns.

Examples for synchronized rooms:

| p99 jitter | RTT | Loss | Minimum | Recommended |
|---|---|---|---|---|
| 1 ms | 1 ms | 0 % | 60 ms, the floor | 81 ms |
| 20 ms | 5 ms | 0.1 % | 90 ms | 122 ms |
| 15 ms | 8 ms | 0.8 % | 116 ms | 157 ms |
| 35 ms | 12 ms | 0.4 % | 164 ms | 222 ms |

Jitter counts four times, so **halving the jitter helps more than anything you can do to the buffer**.

| You use the garage for | What to choose |
|---|---|
| Music only | A generous buffer. The cost is that play, pause and volume react later |
| Music in several rooms | The same buffer in every synchronized room, sized for the **worst** link |
| Video | The smallest buffer that is safe. Delay the picture if the player can. The [zone sync planner](../zone-sync.md#sync-modes) warns above 150 ms for lip sync |
| Live monitoring, playing an instrument | No network audio. Use a direct, wired path |

- **The recommended value is a lower limit**, not a command to shrink a buffer that works.
- Snapcast has one `buffer` setting on the server, in ms. AirPlay and Spotify Connect devices often do not let you change theirs. Then only
  the network is left to improve.
- The transport is not the only delay. DSP, DAC and distance add to it: see
  [how the latency is added up](../zone-sync.md#how-the-latency-is-added-up).
- Rooms that slowly **drift apart** have a clock problem. A larger buffer does not cure it: see
  [echo or drift](troubleshooting.md#echo-or-drift-between-garage-and-patio).

## How to measure

Measure at the place of the speaker, at its height, with the door closed and the usual equipment running. Repeat it at the time of day
when the music drops out. `192.0.2.10` stands for a laptop or small computer in the garage, on the same link as the speaker.

### RSSI at the speaker

- **Linux laptop:** `iw dev <interface> link` shows `signal` in dBm.
- **macOS:** hold Option and click the Wi-Fi icon. It shows RSSI and noise.
- **Access point:** many list the signal of each client. That is the speaker as the *access point* hears it, the way back. It is often the
  weaker one, so check it too.

A phone or laptop has other antennas than the speaker, so allow for some dB of difference. Note the lowest value over a minute. If your
device shows the noise floor as well, give it to the script with `--noise-floor-dbm`, and leave out `--shop-emi` if the equipment was running,
or it is counted twice.

### Throughput with iperf3

Stop the music first. In the garage:

```sh
iperf3 -s
```

On the audio server, so that the data flows the same way as the music:

```sh
iperf3 -c 192.0.2.10 -t 30
iperf3 -c 192.0.2.10 -t 30 -R
iperf3 -c 192.0.2.10 -u -b 5M -t 60
```

The first is towards the garage: use the receiver's rate for `--measured-throughput-mbps`. The second is the way back. The third sends
UDP at a steady 5 Mbps and reports loss and jitter; set the rate close to that of all your zones. Its jitter is a smoothed average, **not** the p99
that the advisor wants. Stop the iperf3 server afterwards.

### RTT, jitter and loss with ping

On the audio server, 600 packets in two minutes (Linux options):

```sh
ping -i 0.2 -c 600 192.0.2.10 > /tmp/ping.txt
tail -n 2 /tmp/ping.txt
grep -o 'time=[0-9.]*' /tmp/ping.txt | cut -d= -f2 | LC_ALL=C sort -n |
  awk '{v[NR]=$1} END {k=int(NR*0.99); if (k<NR*0.99) k++; print "p99 jitter", v[k]-v[1], "ms"}'
```

- **RTT and loss** are in the last two lines of `ping`: use the average for `--rtt-ms` and the loss for `--packet-loss-pct`.
- **p99 jitter** is taken here as the delay that 99 % of the replies stay below, minus the fastest one. This is a convention of this guide.
  It includes both directions, so it is a cautious value for `--jitter-ms`.
- Ping is only a stand-in for the music. Some devices answer it slowly, or sleep between packets. Wi-Fi also repeats lost packets by itself,
  so a bad link can show up as jitter rather than as loss.
- Ping the access point or router too. If that is already bad, look at the server's side first.

## Troubleshooting checklist

Change **one thing at a time**, and write down the readings before and after.

1. **Describe the dropout.** One speaker or all? One source or all? Always, or only with the door closed, the welder on or in the evening?
2. **All speakers at once, wired ones too?** Suspect the server, the source or the internet connection, not the garage Wi-Fi. If the
   speaker is not visible at all, see [device missing from Spotify](troubleshooting.md#device-missing-from-spotify).
3. **Try a wire for an hour.** Lay a temporary Ethernet cable to the speaker or to a computer beside it. If the dropouts stop, the radio
   link is the cause. If they stay, look at the server and the player.
4. **Compare door open and door closed.** A large difference in RSSI means that the metal is the problem. No setting cures that: go to step 9.
5. **Measure** RSSI, throughput, RTT, jitter and loss as above, and run the script with your values.
6. **Fix the signal.** Move the access point into the garage, away from metal shelves, the door and the electrical panel. Keep the antenna of
   the speaker clear of metal too.
7. **Fix the airtime.** Wire the server. Use 5 GHz if the access point is inside the garage. At 2.4 GHz, use 20 MHz channels, pick
   the quietest of 1, 6 and 11, and turn off Bluetooth that nobody needs.
8. **Find the EMI.** Switch off chargers, LED lights, motor drives and the welder, then switch them on one at a time while a ping
   runs. Move the access point and its cables away from the culprit, or change the band.
9. **Replace the link** if RSSI, SNR or loss still fail: Ethernet, MoCA, or a bridge with an access point inside.
10. **Reduce the load** if only the utilization is too high: fewer zones, FLAC instead of PCM, or Opus where it is good enough.
11. **Set the buffer last**, to the recommended value or more, the same in every synchronized room.
12. **Verify.** Play for several hours with the door closed and the shop running. Then run the script again and keep the output as a baseline.

## Run the diagnosis

Run every command from the root of the checkout. In the outputs, `...` marks lines left out.

| Status | Exit | Meaning |
|---|---|---|
| `PASS` | 0 | No problem in the stated values |
| `WARN` | 0 | It can work, but read every warning |
| `FAIL` | 1 | Expect dropouts. This is a result, not a crash |
| Refused | 2 | Invalid arguments |

The overall status is the worst of all sections. `--list-presets` lists the presets and `--help` all options. **Every value that you do not
replace is an assumption of the preset.**

### Preset: wired gigabit

Four zones of uncompressed audio. This is what a healthy network looks like. Exit status 0:

```sh
python3 -B examples/network-audio/diagnose_network_audio.py --preset wired-gigabit
```

```text
OVERALL STATUS: PASS
...
Stream bandwidth: PASS
...
  All zones                  9.95 Mbps
  Practical throughput       900 Mbps (planning table of the advisor)
  Usable throughput          900 Mbps (airtime factor 1)
  Utilization                1.11 % (pass up to 30, warn up to 50)
...
Jitter buffer: PASS
...
  Configured buffer          150 ms (7200 frames at 48000 Hz)
  Minimum safe buffer        60 ms
  Recommended buffer         81 ms or more
```

### Preset: detached garage on weak Wi-Fi

Two speakers on the 2.4 GHz Wi-Fi of the house, 30 m away and behind the closed metal door. Exit status 1:

```sh
python3 -B examples/network-audio/diagnose_network_audio.py --preset detached-garage-weak-wifi
```

```text
OVERALL STATUS: FAIL

Wi-Fi RF link (estimate): FAIL
  Band and distance          2.4 GHz, 30 m
...
  Obstacle loss              32 dB
...
  Estimated RSSI             -76.60 dBm (minimum -75, target -65)
...
Violations:
  - The signal (RSSI) is -76.60 dBm, below the minimum of -75 dBm.
  - The signal-to-noise ratio is 15.40 dB, below the minimum of 18 dB.
  - The packet loss is 3 %; at 2 % or more no buffer makes playback reliable.
  - The buffer of 150 ms is below the safe minimum of 204 ms.
```

**A larger buffer alone does not save this link.** With `--buffer-ms 1000` the last violation goes away, but the other three stay, and
the exit status is still 1.

### The same garage after the repair

MoCA to the garage, and an access point inside it for the phone. The delays are assumptions again. Exit status 0:

```sh
python3 -B examples/network-audio/diagnose_network_audio.py --preset detached-garage-weak-wifi \
  --link-type moca --rtt-ms 4 --jitter-ms 5 --packet-loss-pct 0 --band-ghz 5 --distance-m 6 --obstacles none
```

```text
OVERALL STATUS: PASS
...
  Utilization                0.53 % (pass up to 30, warn up to 50)
...
  Minimum safe buffer        60 ms
  Recommended buffer         81 ms or more
  Headroom ratio             2.50 (target 1.35)
```

`--link-type` alone is not enough: the Wi-Fi section counts in the overall status even if the streams use a wire, so describe the new
access point too.

### Preset: congested 2.4 GHz shop

A strong signal, and still trouble. Exit status 0, because warnings do not fail:

```sh
python3 -B examples/network-audio/diagnose_network_audio.py --preset congested-24ghz-shop
```

```text
OVERALL STATUS: WARN
...
  Estimated RSSI             -36.12 dBm (minimum -75, target -65)
  Effective noise floor      -82 dBm (including 10 dB for shop EMI)
  Estimated SNR              45.88 dB (minimum 18, target 25)
...
Warnings:
  - Bluetooth shares the 2.4 GHz band and can cause dropouts.
  - 2 x flac needs 3.49 Mbps, which is 34.84 % of the 10 Mbps that wifi_4 can use; at most 30 % is
    recommended.
  - The packet loss is 0.8 %; less than 0.5 % is recommended.
  - The buffer of 150 ms is 1.29 times the safe minimum of 116 ms; at least 1.35 times is
    recommended.
```

### Your own readings

The same shop, with a measured signal and a measured jitter. Exit status 1:

```sh
python3 -B examples/network-audio/diagnose_network_audio.py --preset congested-24ghz-shop --rssi-dbm -71 --jitter-ms 25
```

```text
OVERALL STATUS: FAIL
...
Measured RSSI (override): FAIL
  Measured RSSI              -71 dBm (minimum -75, target -65)
  SNR from it                11 dB (minimum 18, target 25)
  Measured minus estimated   -34.88 dB
...
Violations:
  - The buffer of 150 ms is below the safe minimum of 156 ms.
  - The signal-to-noise ratio from the measured signal is 11 dB, below the minimum of 18 dB.
```

-71 dBm alone would only be a warning. It fails because of the noise of the shop. The large gap to the estimate says that something is in
the way that the preset does not know about.

### JSON for scripts

Exit status 0, with the overall status `warn`:

```sh
python3 -B examples/network-audio/diagnose_network_audio.py --preset wired-gigabit --rssi-dbm -68 --format json
```

```text
  "overall_status": "warn",
...
  "measured_rssi_check": {
...
    "status": "warn",
    "measured_rssi_dbm": -68.0,
    "effective_noise_floor_dbm": -92.0,
    "measured_snr_db": 24.0,
    "estimated_rssi_dbm": -40.992425,
    "measured_minus_estimated_db": -27.007575,
```

A script must read `overall_status`: exit status 0 covers both `pass` and `warn`. Without `--rssi-dbm`, `measured_rssi_check` is `null`.

### Invalid arguments

A forgotten minus sign is refused, with one line on standard error and exit status 2:

```sh
python3 -B examples/network-audio/diagnose_network_audio.py --rssi-dbm 65
```

```text
error: argument --rssi-dbm: '65' is not from -120 to 0 dBm
```

## What the advisor does not know

- **Clock drift** between rooms is not modelled. A `PASS` says nothing about whether rooms stay in step.
- **Reflections, fading and antenna patterns** are left out. In a metal building, moving a speaker a little can change the signal a lot.
- **Interference from neighbours**, channel width and congestion are no inputs. They show up only in the throughput, loss and jitter that you
  measure.
- **Mesh hops, roaming, multicast, other traffic** and the CPU load of the server and the speakers are left out.
- **Only one direction** is judged. The weaker transmitter of a speaker on the way back can be the real limit.
- **Loss comes in bursts**, and an average hides them.
- **Transmit limits** of your country are not checked.

The full list is under [limitations of the advisor](../network-audio-advisor.md#limitations). A measurement at the speaker is better than all of it.

## Run the tests

```sh
python3 -m unittest examples/network-audio/test_network_audio_example.py -v
```

They compare what the script prints with what the advisor returns for the same values. They use no network.

## Where next

- [Network audio advisor](../network-audio-advisor.md): use the three checks from Python, also with your own antenna gains
- [Zone sync planner](../zone-sync.md): delays between rooms, and calibration from measurements
- [Troubleshooting](troubleshooting.md): faults of the player, the containers and the address
- [Everyday operations](everyday-operations.md#give-the-audio-system-a-fixed-address): a fixed address for the audio system
- [Power, grounding, climate and rack safety](power-and-rack-safety.md): circuits, hum and surges
