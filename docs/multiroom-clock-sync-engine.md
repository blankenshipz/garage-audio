# Multi-room clock sync engine

Open the garage door, walk out onto the driveway, and the snare hits twice. Nothing is broken: the two zones just play the same music at
different times. This engine adds up where the milliseconds go in each zone, tells you how the difference sounds, and calculates the delay that
brings the zones together. It also says **where that delay belongs**, and when no delay will help because two clocks run apart. The code is in
`garage_audio/multiroom_clock_sync_engine.py` (standard library only) and is used as a [command](#cli-reference) or [from Python](#from-python).

It is read-only: it opens no device, does not use the network, plays nothing, writes nothing and applies nothing. Only `--input` reads a file.

**It is a calculation from the values you type in, not a measurement.** Read the [limits](#limits-of-the-model) too.

## Try it now

No setup, no hardware, nothing to install. From the root of the checkout:

1. **[Try the presets](#garage-and-driveway-pass).** Pick the one that looks like your place.
2. **[Run `compare --all`](#compare-everything-at-once).** Ten typical systems, one line each: what is wrong, and what a delay can fix.
3. **[Align your own zones](#align-your-own-zones).** Copy the JSON file, put in your distances and buffers, and get your delays.

| Your place | Start with | What you learn |
|---|---|---|
| Garage and driveway on one DAC | [Garage and driveway](#garage-and-driveway-pass) | Distance alone rarely needs a fix |
| A Snapcast player on the patio | [Garage and patio](#garage-and-patio-over-snapcast-pass) | A few milliseconds in CamillaDSP are enough |
| Linear-phase filters in one room only | [Garage and kitchen](#garage-and-kitchen-fir-against-iir-warn) | FIR filters cost time, IIR filters hardly any |
| A Bluetooth speaker outside | [Bluetooth patio](#garage-and-a-bluetooth-patio-fail) | Why it echoes, and where the big delay goes |
| Three zones without doors in between | [Open breezeway](#open-breezeway-with-three-zones-pass) | Every pair counts, not only neighbors |
| Two USB DACs | [Clock drift](#two-usb-dacs-that-drift-apart-fail) | In sync at noon, an echo by evening |

Related pages: the [zone sync planner](zone-sync.md) (`garage-audio sync`) works from measured arrival times and prints previews for CamillaDSP and Snapcast. The
[latency and codec advisor](latency-codec-advisor.md) covers lip-sync and codecs, the [clock sync guide](guides/sample-rate-and-clock-sync-guide.md) the
clocks within one chain, and the [network audio guide](guides/network-audio-and-streaming-guide.md) the Wi-Fi.

## What a skew sounds like

Skew is the difference between two arrivals at the ear. All limits are inclusive: exactly 10.0 ms is still `COMB_FILTER_RISK`.

| Skew | Class | Status | What you hear | First comb-filter dip |
|---|---|---|---|---|
| Up to 1.0 ms | `COHERENT` | `PASS` | One source. The image leans towards the earlier zone | 500 Hz or higher |
| Above 1.0 to 10.0 ms | `COMB_FILTER_RISK` | `WARN` | Hollow, phasey sound that changes as you walk | 50 to 500 Hz |
| Above 10.0 to 30.0 ms | `HAAS_PULL` | `WARN` | Still one sound, but it seems to come from the earlier zone only | 17 to 50 Hz |
| Above 30.0 ms | `AUDIBLE_ECHO_FAIL` | `FAIL` | Two hits. Speech gets hard to follow | |

The first dip is at `500 / skew` Hz, with the skew in ms. It is deepest where both zones are equally loud. The limits are rules of thumb: clicks and snares give an echo away
earlier than strings do, and a zone that is much quieter is forgiven more.

**Only zones that are heard together count.** Set `"acoustic_overlap": false` for a bedroom behind closed doors. Its skew is then reported, but not judged.

## Where the milliseconds go

```text
latency = jitter buffer + codec + chunksize * queue_depth / sample_rate * 1000 + filter delay
        + period_size * periods / sample_rate * 1000 + wireless link + distance / c * 1000
c       = 331.3 + 0.606 * T   m/s, with T in C
arrival = latency + dsp_delay_ms + player_delay_ms
```

| Part | Fields | Typical | Note |
|---|---|---|---|
| Network jitter buffer | `network_jitter_ms` | 0 on a wire, 20 ms and more on Wi-Fi | State a buffer that all zones share for every zone or for none; it cancels out |
| Codec | `codec_decode_ms` | 0 to 5 ms | |
| CamillaDSP chunk | `chunksize`, `queue_depth`, `sample_rate_hz` | 1024 frames at 48 kHz: 21.33 ms | Also decides about [underruns](#chunk-underruns) |
| Filters | `filter_delay_ms` | IIR about 1 ms, FIR of 2049 taps 21.33 ms | Linear phase: `(taps - 1) / 2 / sample_rate * 1000` |
| ALSA buffer | `period_size`, `periods` | 256 * 4 frames at 48 kHz: 21.33 ms | |
| Wireless link | `link` or `wireless_latency_ms` | `snapcast_wifi` 6 ms, `airplay2` 35 ms, `bluetooth` 160 ms | Typical values. A measured one is better |
| Air | `distance_m`, `temperature_c` | 2.91 ms for each meter at 20 °C | From the speaker to the ear |

Sound is slower in the cold. Over a long way that matters more than you may think:

| Air | Speed of sound | 3 m | 10 m | 30 m |
|---|---|---|---|---|
| -10 °C | 325.24 m/s | 9.22 ms | 30.75 ms | 92.24 ms |
| 0 °C | 331.30 m/s | 9.06 ms | 30.18 ms | 90.55 ms |
| 20 °C | 343.42 m/s | 8.74 ms | 29.12 ms | 87.36 ms |
| 35 °C | 352.51 m/s | 8.51 ms | 28.37 ms | 85.10 ms |

For a listener 30 m from one zone and close to the other, a delay from a summer day is 7.1 ms off on a winter night.

### Chunk underruns

A small chunk saves latency until the buffer runs empty and clicks. The limits are for a standard kernel without real-time scheduling:

| `chunksize * queue_depth / sample_rate` | Status | At 48 kHz |
|---|---|---|
| 5.0 ms or more | `PASS` | From 240 frames |
| 2.0 ms to below 5.0 ms | `WARN` | 96 to 239 frames |
| Below 2.0 ms | `FAIL` | Up to 95 frames |

**Do not fix a skew by shrinking the chunk.** Delay the early zone instead.

## Where to put the delay

You cannot make the late zone earlier, so the early ones wait: `delay = largest latency - own latency`. It is never negative, and the latest zone gets 0. The size decides the place:

| Delay needed | Put it into | `applied_in` | Why |
|---|---|---|---|
| 0 ms | Nowhere | `none` | This is the latest zone |
| Up to and including 20.0 ms | CamillaDSP, as a `Delay` filter | `camilladsp` | Precise to a sample, next to the other filters |
| Above 20.0 ms | The player or server: Music Assistant or Snapcast | `player_server` | It is a buffering offset, and the player is built to manage it |

- **Never split a delay and never set it twice.** A large one goes as a whole into the player, with 0 in CamillaDSP.
- **Never raise the 20 ms limit.** A larger `dsp_delay_ms` fails, even if the zones are then in sync. So does a negative one, which could not play a sound early anyway and counts as 0 in the arrival.
- **Check the sign in the player.** The latency of a Snapcast client says how late its output is, and the client plays that much *earlier*. To delay a client, its latency has to go
  **down**; see the [zone sync planner](zone-sync.md#previews). In other players, try 100 ms first and listen which way the zone moves.
- **The solved delays replace the configured ones.** Do not add them to what is set already.
- **Turn the volume down** before you change a delay, and measure afterwards.

## Walkthroughs

The outputs on this page are complete and unchanged, except for the [JSON](#json), which is an excerpt.

### Garage and driveway: PASS

Two pairs of speakers on one wired DAC. You stand 3.0 m from one and 3.3 m from the other:

```sh
python3 -m garage_audio.multiroom_clock_sync_engine analyze --preset garage-plus-driveway-wired-coherent; echo "exit $?"
```

```text
garage-plus-driveway-wired-coherent: PASS
  Air 20 C, sound 343.42 m/s
Latency in ms:
  zone              jitter   codec   chunk  filter    alsa   radio     air     total   arrival
  garage              0.00    0.00   21.33    0.00   21.33    0.00    8.74    51.402    51.402
  driveway            0.00    0.00   21.33    0.00   21.33    0.00    9.61    52.276    52.276
Pairs:
  garage / driveway: 0.874 ms COHERENT, drift 0.000 ms
Checks:
  [PASS] SAFETY_OK: DSP delays, EQ, limiter, test levels and play cap are within the safe bounds.
  [PASS] CHUNK_BUFFER_OK: garage: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: driveway: the chunk buffer of 21.333 ms is long enough.
  [PASS] SKEW_COHERENT: garage and driveway: 0.874 ms apart. They sound as one.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a delay, and measure the arrivals afterwards.
exit 0
```

Both zones share every buffer, so only 30 cm of air are left: 0.874 ms. **Leave it as it is.** A delay would fit one spot and spoil the next.

### Garage and patio over Snapcast: PASS

The patio player is on Wi-Fi and one meter further away. `align` calculates what the garage has to wait:

```sh
python3 -m garage_audio.multiroom_clock_sync_engine align --preset garage-plus-patio-snapcast-aligned; echo "exit $?"
```

```text
garage-plus-patio-snapcast-aligned: PASS
  Air 20 C, sound 343.42 m/s
Latency in ms:
  zone              jitter   codec   chunk  filter    alsa   radio     air     total   arrival
  garage             20.00    1.00   21.33    0.00   21.33    0.00    8.74    72.402    81.302
  patio              20.00    1.00   21.33    0.00   21.33    6.00   11.65    81.314    81.314
Delays in ms, instead of the configured ones:
  garage               8.912  camilladsp     residual 0.000
  patio                0.000  none           residual 0.000
Pairs with these delays:
  garage / patio: 0.000 ms COHERENT, drift 0.000 ms
Checks:
  [PASS] SAFETY_OK: DSP delays, EQ, limiter, test levels and play cap are within the safe bounds.
  [PASS] CHUNK_BUFFER_OK: garage: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: patio: the chunk buffer of 21.333 ms is long enough.
  [PASS] DELAY_IN_DSP: garage: 8.912 ms in CamillaDSP.
  [PASS] DELAY_NOT_NEEDED: patio: is the latest zone and needs no delay.
  [PASS] SKEW_COHERENT: garage and patio: 0.000 ms apart. They sound as one.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a delay, and measure the arrivals afterwards.
exit 0
```

The garage needs 8.912 ms, which is below 20 ms, so CamillaDSP does it. The preset already has 8.9 ms set, which is why the arrivals are almost equal. Without that delay the pair would be 8.912 ms apart and
sound hollow.

### Garage and kitchen, FIR against IIR: WARN

The garage has linear-phase FIR filters with 2049 taps, the kitchen plain IIR filters:

```sh
python3 -m garage_audio.multiroom_clock_sync_engine analyze --preset garage-fir-vs-kitchen-iir-skew-warn; echo "exit $?"
```

```text
garage-fir-vs-kitchen-iir-skew-warn: WARN
  Air 20 C, sound 343.42 m/s
Latency in ms:
  zone              jitter   codec   chunk  filter    alsa   radio     air     total   arrival
  garage              0.00    0.00   21.33   21.33   21.33    0.00    8.74    72.735    72.735
  kitchen             0.00    0.00   21.33    1.00   21.33    0.00    8.74    52.402    52.402
Pairs:
  garage / kitchen: 20.333 ms HAAS_PULL, drift 0.000 ms
Checks:
  [PASS] SAFETY_OK: DSP delays, EQ, limiter, test levels and play cap are within the safe bounds.
  [PASS] CHUNK_BUFFER_OK: garage: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: kitchen: the chunk buffer of 21.333 ms is long enough.
  [WARN] SKEW_HAAS_PULL: garage and kitchen: 20.333 ms apart. The sound is pulled towards the earlier zone.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a delay, and measure the arrivals afterwards.
exit 0
```

The FIR filters alone take 21.333 ms. In the doorway, the music seems to come from the kitchen even if the garage is louder. There are two ways out:

- **Delay the kitchen** by 20.333 ms. That is just above 20 ms, so it goes into the player:

```sh
python3 -m garage_audio.multiroom_clock_sync_engine align --preset garage-fir-vs-kitchen-iir-skew-warn; echo "exit $?"
```

```text
garage-fir-vs-kitchen-iir-skew-warn: WARN
  Air 20 C, sound 343.42 m/s
Latency in ms:
  zone              jitter   codec   chunk  filter    alsa   radio     air     total   arrival
  garage              0.00    0.00   21.33   21.33   21.33    0.00    8.74    72.735    72.735
  kitchen             0.00    0.00   21.33    1.00   21.33    0.00    8.74    52.402    52.402
Delays in ms, instead of the configured ones:
  garage               0.000  none           residual 0.000
  kitchen             20.333  player_server  residual 0.000
Pairs with these delays:
  garage / kitchen: 0.000 ms COHERENT, drift 0.000 ms
Checks:
  [PASS] SAFETY_OK: DSP delays, EQ, limiter, test levels and play cap are within the safe bounds.
  [PASS] CHUNK_BUFFER_OK: garage: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: kitchen: the chunk buffer of 21.333 ms is long enough.
  [PASS] DELAY_NOT_NEEDED: garage: is the latest zone and needs no delay.
  [WARN] DELAY_IN_PLAYER: kitchen: 20.333 ms is more than 20.0 ms. Set it in the player or server (Music Assistant, Snapcast) and not in CamillaDSP.
  [PASS] SKEW_COHERENT: garage and kitchen: 0.000 ms apart. They sound as one.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a delay, and measure the arrivals afterwards.
exit 0
```

- **Use fewer taps.** 1025 taps take 10.667 ms, and the kitchen then needs 9.667 ms, which CamillaDSP can do. The price is less control in the bass.

`WARN` after `align` does not mean that the zones are still apart. It reminds you that the delay belongs into the player.

### Garage and a Bluetooth patio: FAIL

A Bluetooth speaker on the patio next to the wired garage:

```sh
python3 -m garage_audio.multiroom_clock_sync_engine analyze --preset garage-plus-bluetooth-patio-echo-fail; echo "exit $?"
```

```text
garage-plus-bluetooth-patio-echo-fail: FAIL
  Air 20 C, sound 343.42 m/s
Latency in ms:
  zone              jitter   codec   chunk  filter    alsa   radio     air     total   arrival
  garage              0.00    0.00   21.33    0.00   21.33    0.00    8.74    51.402    51.402
  patio               0.00    5.00   21.33    0.00   21.33  160.00   11.65   219.314   219.314
Pairs:
  garage / patio: 167.912 ms AUDIBLE_ECHO_FAIL, drift 0.000 ms
Checks:
  [PASS] SAFETY_OK: DSP delays, EQ, limiter, test levels and play cap are within the safe bounds.
  [PASS] CHUNK_BUFFER_OK: garage: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: patio: the chunk buffer of 21.333 ms is long enough.
  [FAIL] SKEW_AUDIBLE_ECHO_FAIL: garage and patio: 167.912 ms apart. This is heard as an echo.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a delay, and measure the arrivals afterwards.
exit 1
```

168 ms is a clear slap echo. The garage would have to wait:

```sh
python3 -m garage_audio.multiroom_clock_sync_engine align --preset garage-plus-bluetooth-patio-echo-fail; echo "exit $?"
```

```text
garage-plus-bluetooth-patio-echo-fail: WARN
  Air 20 C, sound 343.42 m/s
Latency in ms:
  zone              jitter   codec   chunk  filter    alsa   radio     air     total   arrival
  garage              0.00    0.00   21.33    0.00   21.33    0.00    8.74    51.402    51.402
  patio               0.00    5.00   21.33    0.00   21.33  160.00   11.65   219.314   219.314
Delays in ms, instead of the configured ones:
  garage             167.912  player_server  residual 0.000
  patio                0.000  none           residual 0.000
Pairs with these delays:
  garage / patio: 0.000 ms COHERENT, drift 0.000 ms
Checks:
  [PASS] SAFETY_OK: DSP delays, EQ, limiter, test levels and play cap are within the safe bounds.
  [PASS] CHUNK_BUFFER_OK: garage: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: patio: the chunk buffer of 21.333 ms is long enough.
  [WARN] DELAY_IN_PLAYER: garage: 167.912 ms is more than 20.0 ms. Set it in the player or server (Music Assistant, Snapcast) and not in CamillaDSP.
  [PASS] DELAY_NOT_NEEDED: patio: is the latest zone and needs no delay.
  [PASS] SKEW_COHERENT: garage and patio: 0.000 ms apart. They sound as one.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a delay, and measure the arrivals afterwards.
exit 0
```

**Treat this number as a rough start.** Bluetooth takes 120 to 200 ms and can change each time it connects, so an offset that fits today can echo tomorrow. A wired speaker or a
Snapcast player on the patio solves it for good. If it has to be Bluetooth, play it where nobody hears both zones.

### Open breezeway with three zones: PASS

Garage, breezeway and kitchen without a door in between. Everybody hears everything:

```sh
python3 -m garage_audio.multiroom_clock_sync_engine analyze --preset open-breezeway-three-zone-sync; echo "exit $?"
```

```text
open-breezeway-three-zone-sync: PASS
  Air 20 C, sound 343.42 m/s
Latency in ms:
  zone              jitter   codec   chunk  filter    alsa   radio     air     total   arrival
  garage              0.00    0.00   21.33    0.00   21.33    0.00    8.74    51.402    63.202
  breezeway           0.00    0.00   21.33    0.00   21.33    6.00   14.56    63.226    63.226
  kitchen             0.00    0.00   21.33    4.00   21.33    0.00    5.82    52.490    63.190
Pairs:
  garage / breezeway: 0.024 ms COHERENT, drift 0.000 ms
  garage / kitchen: 0.012 ms COHERENT, drift 0.000 ms
  breezeway / kitchen: 0.036 ms COHERENT, drift 0.000 ms
Checks:
  [PASS] SAFETY_OK: DSP delays, EQ, limiter, test levels and play cap are within the safe bounds.
  [PASS] CHUNK_BUFFER_OK: garage: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: breezeway: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: kitchen: the chunk buffer of 21.333 ms is long enough.
  [PASS] SKEW_COHERENT: garage and breezeway: 0.024 ms apart. They sound as one.
  [PASS] SKEW_COHERENT: garage and kitchen: 0.012 ms apart. They sound as one.
  [PASS] SKEW_COHERENT: breezeway and kitchen: 0.036 ms apart. They sound as one.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a delay, and measure the arrivals afterwards.
exit 0
```

The breezeway is the latest zone, so the other two wait for it: 11.8 ms in the garage and 10.7 ms in the kitchen, both in CamillaDSP. All three pairs are judged, also the garage and the kitchen at
the two ends. Aligning only the neighbors is not enough.

### Two USB DACs that drift apart: FAIL

Two identical zones, each with its own USB DAC. The clocks are 20 ppm apart, which is nothing unusual:

```sh
python3 -m garage_audio.multiroom_clock_sync_engine analyze --preset dual-usb-dac-clock-drift-4hr; echo "exit $?"
```

```text
dual-usb-dac-clock-drift-4hr: FAIL
  Air 20 C, sound 343.42 m/s
Latency in ms:
  zone              jitter   codec   chunk  filter    alsa   radio     air     total   arrival
  garage              0.00    0.00   21.33    0.00   21.33    0.00    8.74    51.402    51.402
  workshop            0.00    0.00   21.33    0.00   21.33    0.00    8.74    51.402    51.402
Pairs:
  garage / workshop: 0.000 ms COHERENT, drift 288.000 ms
Checks:
  [PASS] SAFETY_OK: DSP delays, EQ, limiter, test levels and play cap are within the safe bounds.
  [PASS] CHUNK_BUFFER_OK: garage: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: workshop: the chunk buffer of 21.333 ms is long enough.
  [PASS] SKEW_COHERENT: garage and workshop: 0.000 ms apart. They sound as one.
  [FAIL] DRIFT_AUDIBLE_ECHO_FAIL: garage and workshop: the clocks drift by 72.000 ms per hour, 288.000 ms within the play cap. This is heard as an echo. A fixed delay cannot remove this; use one clock or a player that corrects the rate.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a delay, and measure the arrivals afterwards.
exit 1
```

They start in perfect sync. But 1 ppm is 3.6 ms per hour, and 20 ppm add up:

| Time | Skew at 20 ppm | Class |
|---|---|---|
| Start | 0 ms | `COHERENT` |
| 1 min | 1.2 ms | `COMB_FILTER_RISK` |
| 10 min | 12 ms | `HAAS_PULL` |
| 30 min | 36 ms | `AUDIBLE_ECHO_FAIL` |
| 240 min | 288 ms | `AUDIBLE_ECHO_FAIL` |

**No fixed delay removes a drift.** `align` gives the same `FAIL`, on purpose. What helps:

- **One clock:** both zones on one multichannel DAC.
- **A player that corrects the rate:** Snapcast clients do that all the time. Then set `clock_ppm` to what is left, usually about 0.

To stay below 1 ms for the whole four hours, the clocks may differ by 0.069 ppm at most. No pair of ordinary USB DACs does that on its own.

## Compare everything at once

```sh
python3 -m garage_audio.multiroom_clock_sync_engine compare --all; echo "exit $?"
```

```text
group                                  status  aligned  latency ms    skew ms  needs ms   drift ms  class
garage-plus-driveway-wired-coherent    PASS    PASS         52.276      0.874     0.874      0.000  COHERENT
garage-plus-patio-snapcast-aligned     PASS    PASS         81.314      0.012     8.912      0.000  COHERENT
garage-fir-vs-kitchen-iir-skew-warn    WARN    WARN         72.735     20.333    20.333      0.000  HAAS_PULL
garage-plus-bluetooth-patio-echo-fail  FAIL    WARN        219.314    167.912   167.912      0.000  AUDIBLE_ECHO_FAIL
dual-usb-dac-clock-drift-4hr           FAIL    FAIL         51.402      0.000     0.000    288.000  COHERENT
tight-alsa-buffer-underrun-warn        WARN    WARN         14.651      0.582     0.582      0.000  COHERENT
open-breezeway-three-zone-sync         PASS    PASS         63.226      0.036    11.824      0.000  COHERENT
unsafe-dsp-delay-over-20ms-fail        FAIL    FAIL         76.402      0.000    25.000      0.000  COHERENT
garage-plus-isolated-bedroom-pass      PASS    WARN         83.490          -    32.088          -  -
critical-chunk-underrun-fail           FAIL    FAIL         31.985      0.582     0.582      0.000  COHERENT
exit 1
```

- **status** is the group as configured, **aligned** with the solved delays.
- **latency** is the latest zone without delays, **skew** the worst pair that is heard together, and **needs** the largest delay.
- **class** is about the skew at the start only. `dual-usb-dac-clock-drift-4hr` is `COHERENT` there and still fails, for its **drift**.
- `garage-plus-isolated-bedroom-pass` passes as it is. `align` works on all zones of a group, so it would delay the garage for a bedroom that nobody hears with it. Leave such a zone out of the group.

The exit status is 1 because some presets fail.

## Align your own zones

Save this as `my-zones.json` and change the values. Only `name` is required for a zone:

```json
{
  "name": "my-place",
  "temperature_c": 30,
  "zones": [
    {"name": "garage", "distance_m": 3, "filter_delay_ms": 10.667},
    {"name": "patio", "distance_m": 6, "link": "snapcast_wifi"},
    {"name": "kitchen", "distance_m": 2, "link": "airplay2"}
  ]
}
```

```sh
python3 -m garage_audio.multiroom_clock_sync_engine align --input my-zones.json; echo "exit $?"
```

```text
my-place: WARN
  Air 30 C, sound 349.48 m/s
Latency in ms:
  zone              jitter   codec   chunk  filter    alsa   radio     air     total   arrival
  garage              0.00    0.00   21.33   10.67   21.33    0.00    8.58    61.918    61.918
  patio               0.00    0.00   21.33    0.00   21.33    6.00   17.17    65.835    65.835
  kitchen             0.00    0.00   21.33    0.00   21.33   35.00    5.72    83.389    83.389
Delays in ms, instead of the configured ones:
  garage              21.472  player_server  residual 0.000
  patio               17.554  camilladsp     residual 0.000
  kitchen              0.000  none           residual 0.000
Pairs with these delays:
  garage / patio: 0.000 ms COHERENT, drift 0.000 ms
  garage / kitchen: 0.000 ms COHERENT, drift 0.000 ms
  patio / kitchen: 0.000 ms COHERENT, drift 0.000 ms
Checks:
  [PASS] SAFETY_OK: DSP delays, EQ, limiter, test levels and play cap are within the safe bounds.
  [PASS] CHUNK_BUFFER_OK: garage: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: patio: the chunk buffer of 21.333 ms is long enough.
  [PASS] CHUNK_BUFFER_OK: kitchen: the chunk buffer of 21.333 ms is long enough.
  [WARN] DELAY_IN_PLAYER: garage: 21.472 ms is more than 20.0 ms. Set it in the player or server (Music Assistant, Snapcast) and not in CamillaDSP.
  [PASS] DELAY_IN_DSP: patio: 17.554 ms in CamillaDSP.
  [PASS] DELAY_NOT_NEEDED: kitchen: is the latest zone and needs no delay.
  [PASS] SKEW_COHERENT: garage and patio: 0.000 ms apart. They sound as one.
  [PASS] SKEW_COHERENT: garage and kitchen: 0.000 ms apart. They sound as one.
  [PASS] SKEW_COHERENT: patio and kitchen: 0.000 ms apart. They sound as one.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn the volume down before you change a delay, and measure the arrivals afterwards.
exit 0
```

The AirPlay 2 kitchen is the latest zone. The patio waits in CamillaDSP, and the garage just misses the 20 ms and waits in the player. Then:

1. Turn the volume down and set each delay where `applied_in` says.
2. Put the delays into the file as `dsp_delay_ms` and `player_delay_ms`, and run `analyze` on it. The pairs should be `COHERENT`.
3. Walk to the place where you hear two zones and listen to a click track or to speech.
4. Measure the arrivals and correct the values. The [zone sync planner](zone-sync.md#calibration-from-measurements) calculates delays from measured times.

**Do it today:** start with a preset, then write your own file. Keep it, and run `analyze` again whenever you change a filter, a buffer or a player.

### JSON

`--json` prints the whole report. This shows the delays:

```sh
python3 -m garage_audio.multiroom_clock_sync_engine align --preset garage-plus-patio-snapcast-aligned --json | python3 -c 'import json, sys; report = json.load(sys.stdin); print(json.dumps({key: report[key] for key in ("status", "delays")}, indent=2))'
```

```json
{
  "status": "PASS",
  "delays": [
    {
      "name": "garage",
      "latency_ms": 72.402325627,
      "required_delay_ms": 8.911886319,
      "applied_in": "camilladsp",
      "camilladsp_delay_ms": 8.911886319,
      "player_delay_ms": 0.0,
      "aligned_ms": 81.314211946,
      "residual_skew_ms": 0.0
    },
    {
      "name": "patio",
      "latency_ms": 81.314211946,
      "required_delay_ms": 0.0,
      "applied_in": "none",
      "camilladsp_delay_ms": 0.0,
      "player_delay_ms": 0.0,
      "aligned_ms": 81.314211946,
      "residual_skew_ms": 0.0
    }
  ]
}
```

### From Python

```python
from garage_audio.multiroom_clock_sync_engine import align_group, clock_drift_ms

report = align_group({'zones': [{'name': 'garage', 'distance_m': 3},
                                {'name': 'patio', 'distance_m': 4, 'link': 'snapcast_wifi'}]})
for delay in report.delays:
    print(delay.name, round(delay.required_delay_ms, 3), delay.applied_in)
print(report.status, round(clock_drift_ms(ppm=5, session_min=60), 3), 'ms')
```

```text
garage 8.912 camilladsp
patio 0.0 none
PASS 18.0 ms
```

An invalid value raises `MultiroomSyncError`, a `ValueError` with `code` and `message`.

| Function | Result |
|---|---|
| `analyze_group(group)`, `align_group(group)` | A `SyncReport`; `to_dict()` is the JSON report |
| `compare_groups(groups)` | One dict for each group, as in `compare --json` |
| `load_group(data)` | A checked `Group` from JSON text or bytes |
| `preset_group(name)`, `list_presets()` | One preset as a `Group`, or the values of all |
| `zone_latency(zone, temperature_c)` | All parts of the latency of one zone |
| `solve_delays(latencies)` | Delays from pairs of name and latency, for example measured ones |
| `classify_skew(skew_ms)`, `classify_chunk_buffer(chunk_ms)` | The class of a skew, the status of a chunk buffer |
| `drift_ms_per_hour(ppm)`, `clock_drift_ms(ppm, session_min)` | The drift |
| `speed_of_sound_m_s(temperature_c)`, `acoustic_delay_ms(distance_m, temperature_c)` | Sound in air |
| `dsp_delay_is_safe(delay_ms)`, `thresholds()` | Whether CamillaDSP may have this delay, and all limits |

## Safety bounds

All limits are inclusive. A value outside is a `FAIL` with exit status 1. It is never clamped silently.

| Rule | Field | Limit | Finding |
|---|---|---|---|
| **Delay in CamillaDSP** | `dsp_delay_ms` | 0.0 to 20.0 ms | `UNSAFE_DSP_DELAY` |
| **EQ only cuts** | `eq_gain_db` | At most 0 dB | `UNSAFE_EQ_GAIN_DB` |
| **Limiter** | `limiter_dbfs` | -12.0 to -0.1 dBFS | `UNSAFE_LIMITER_DBFS` |
| **Sweep level** | `sweep_dbfs` | At most -12 dBFS | `UNSAFE_SWEEP_DBFS` |
| **Identify level** | `identify_dbfs` | At most -20 dBFS | `UNSAFE_IDENTIFY_DBFS` |
| **High-pass of a bi-amped tweeter** | `tweeter_hpf_hz` | At least 800 Hz | `UNSAFE_TWEETER_HPF_HZ` |
| **Play cap** | `play_cap_min` | At most 240 min | `UNSAFE_PLAY_CAP_MIN` |

These are only checked as numbers. The engine sets no limiter and stops no music. They are rules of the whole project: see [safety invariants](guides/safety-invariants.md).

## CLI reference

```text
python3 -m garage_audio.multiroom_clock_sync_engine COMMAND [OPTIONS]
```

| Command | What it does | Options |
|---|---|---|
| `analyze` | Judges groups as configured | `--preset`, `--all`, `--input`, `--json` |
| `align` | Solves the delays and judges the groups with them | `--preset`, `--all`, `--input`, `--json` |
| `compare` | One line for each group, as configured and aligned | `--preset`, `--all`, `--input`, `--json` |
| `presets` | Lists the presets | `--json` |
| `thresholds` | Lists all limits, also the ranges of the inputs | `--json` |

| Option | Meaning |
|---|---|
| `--preset NAME` | One preset. May be repeated |
| `--all` | All presets. Not together with `--preset` |
| `--input FILE` | A JSON file with one group, up to 256 KiB. May be repeated and combined with the presets |
| `--json` | Print JSON. One group is one object; several are `reports`, and `compare` always prints `groups` |
| `-h`, `--help` | Help, also for each command |

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL` of at least one group |
| 2 | Invalid value, unreadable file or wrong option, with one `error:` line on stderr |

With `--json`, an invalid value is printed as an object with `code` and `message` on stdout instead. A wrong option always prints the line on stderr. The code stays the same if the reader of
the output leaves early, as with `head`.

```sh
python3 -m garage_audio.multiroom_clock_sync_engine analyze --preset garage-and-moon; echo "exit $?"
```

```text
error: preset: must be one of garage-plus-driveway-wired-coherent, garage-plus-patio-snapcast-aligned, garage-fir-vs-kitchen-iir-skew-warn, garage-plus-bluetooth-patio-echo-fail, dual-usb-dac-clock-drift-4hr, tight-alsa-buffer-underrun-warn, open-breezeway-three-zone-sync, unsafe-dsp-delay-over-20ms-fail, garage-plus-isolated-bedroom-pass, critical-chunk-underrun-fail
exit 2
```

### Presets

```sh
python3 -m garage_audio.multiroom_clock_sync_engine presets; echo "exit $?"
```

```text
Presets:
  garage-plus-driveway-wired-coherent    garage and driveway speakers on one wired DAC at almost the same distance
  garage-plus-patio-snapcast-aligned     wired garage delayed in CamillaDSP to match a Snapcast patio on Wi-Fi
  garage-fir-vs-kitchen-iir-skew-warn    linear-phase FIR of 2049 taps in the garage against IIR filters in the kitchen
  garage-plus-bluetooth-patio-echo-fail  wired garage next to a Bluetooth speaker on the patio
  dual-usb-dac-clock-drift-4hr           two free-running USB DACs, 20 ppm apart and without rate correction, for four hours; fails
  tight-alsa-buffer-underrun-warn        chunks of 128 frames and short ALSA periods on a standard kernel
  open-breezeway-three-zone-sync         garage, breezeway and kitchen that hear each other, aligned in CamillaDSP
  unsafe-dsp-delay-over-20ms-fail        zones in sync, but by a CamillaDSP delay of 25 ms, above the bound of 20 ms
  garage-plus-isolated-bedroom-pass      AirPlay 2 bedroom that nobody hears together with the garage
  critical-chunk-underrun-fail           chunks of 64 frames, which a standard kernel cannot hold
exit 0
```

### Fields of a group

| Field | Default | Meaning |
|---|---|---|
| `zones` | required | 1 to 16 zones, each name only once in any case |
| `name`, `description` | `group`, empty | For the report |
| `temperature_c` | 20 | -40 to 60 °C |
| [Safety values](#safety-bounds) | 0 dB, -1, -18 and -24 dBFS, no tweeter, 240 min | In the order of the table, from `eq_gain_db` |

### Fields of a zone

| Field | Default | Range |
|---|---|---|
| `name` | required | 1 to 64 printable characters |
| `distance_m` | 0 | 0 to 1000 m |
| `sample_rate_hz` | 48000 | 8000 to 384000 Hz |
| `network_jitter_ms` | 0 | 0 to 10000 ms |
| `codec_decode_ms` | 0 | 0 to 1000 ms |
| `chunksize`, `queue_depth` | 1024, 1 | 1 to 1048576, 1 to 16; whole numbers |
| `filter_delay_ms` | 0 | 0 to 2000 ms |
| `period_size`, `periods` | 256, 4 | 1 to 1048576, 1 to 64; whole numbers |
| `link` | `wired` | `wired`, `snapcast_wifi`, `airplay2`, `bluetooth` |
| `wireless_latency_ms` | from `link` | 0 to 5000 ms |
| `dsp_delay_ms` | 0 | Any number; [judged](#safety-bounds) |
| `player_delay_ms` | 0 | 0 to 10000 ms |
| `clock_ppm` | 0 | -1000 to 1000 ppm, positive for a fast clock |
| `acoustic_overlap` | `true` | `true` or `false` |

Unknown fields, duplicate keys, `NaN`, `Infinity`, texts and booleans in place of numbers are refused, so a typing error cannot pass as a 0.

## Limits of the model

- **One listener, one spot.** Each step of 1 m towards one zone and away from the other changes the skew by 5.8 ms. Align for the place where the zones meet, and accept the rest.
- **The values are yours.** Links, buffers and codecs are typical values. A calculated residual of 0.000 ms means that the numbers add up, not that your system does.
- **Loudness is left out.** A quiet zone disturbs less than the skew says.
- **Drift is taken as constant** over the whole play cap. Real clocks also move with their temperature.
- **Jitter within a zone, reflections and the room are left out.**

## Where next

- Run [`compare --all`](#compare-everything-at-once), then [align your own zones](#align-your-own-zones).
- Measure and correct with the [zone sync planner](zone-sync.md).
- Check that the filters themselves do not smear the bass with the [group delay advisor](group-delay-advisor.md).
