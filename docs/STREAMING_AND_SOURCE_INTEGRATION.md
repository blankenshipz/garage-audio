# Streaming and source integration: get every source into the garage

Phones, playlists, the workshop TV, a turntable: how to connect each one, what Garage Audio does for you today, and what to check when the
progress bar moves but the room is silent.

**Try the planners now, without audio hardware.** You need Python 3.13 or newer:

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/source-switching/verify_source_chain.py --list-presets
```

If this helps, [star the repository](https://github.com/blankenshipz/garage-audio) so that other builders find it, and
[tell us which sources work for you](https://github.com/blankenshipz/garage-audio/issues/new/choose).

Planning zones, DACs and speakers? Start with the companion guide, [multi-zone workshop architectures](MULTI_ZONE_WORKSHOP_ARCHITECTURES.md).

## Read this first: two routes

> **The Docker stack plays Spotify Connect, and only that.** Its device worker opens the DAC only when the observer sees a fresh Play from the
> configured Spotify Connect receiver ([`audio_observer.py`](../garage_audio/audio_observer.py)). Anything else sent to the same player,
> including a Music Assistant library track or radio station, can look as if it plays and **stays silent**.

| | Route A: the Docker stack | Route B: your own source hub |
|---|---|---|
| **Sources** | Spotify Connect | Whatever you install |
| **Who runs CamillaDSP** | The device worker | You |
| **Limiter, 4-hour play cap, DAC identity check** | Enforced in code | **Your job** |
| **What Garage Audio adds** | Playback, tuning, scenes, agent tools | Offline planners and checks |
| **Choose it if** | Spotify covers your day | You need AirPlay, Bluetooth, a TV or a turntable |

**One DAC has one owner.** Never let a second program open the DAC of the stack. To use both routes, give each its own DAC and amplifier input.

### What each source needs

| Source | In the Docker stack | On route B |
|---|---|---|
| [Spotify Connect](#spotify-connect) | **Built in**, reported working on one reference system | Music Assistant plugin or another receiver |
| [Music Assistant library, radio](#music-assistant) | Included as the backend, but **these sources do not open the DAC** | Your own Music Assistant and player |
| [AirPlay](#airplay-with-shairport-sync) | No receiver | Shairport Sync, or a Music Assistant plugin |
| [Snapcast](#snapcast-multi-room) | No server, no client | Your own server, one client per room |
| [Bluetooth A2DP](#bluetooth-a2dp) | Switched off in the audio container | A paired adapter or a hardware receiver |
| [TV, turntable, line-in](#tv-turntable-and-other-line-in) | No capture input | An input of your interface |

Names such as `airplay`, `bluetooth` and `line_in` also exist in the [routing rules](source-routing.md#sources). There they are labels for
planning. They install no receiver, and nothing applies the rules.

## Route A: how the stack carries sound

```mermaid
flowchart LR
  P["Spotify app"] -->|LAN| S["Soloist receiver<br/>in Music Assistant"]
  S --> Q["Squeezelite<br/>48 kHz"] --> W["PipeWire sink<br/>garage_music"] --> D["Device worker<br/>CamillaDSP + limiter"] --> DAC["USB DAC"]
  S -.->|fresh Play| O["Observer"] -.->|one-use ticket| D
```

| Part | Fixed value | Where |
|---|---|---|
| Player | `squeezelite`, 48 kHz only, output `garage_music`, id `02:00:00:00:21:01` | [`container-transport`](../scripts/container-transport) |
| Private sound graph | 48 kHz only, no sound card in it | [`pipewire.conf`](../config/pipewire.conf), [`asound.conf`](../config/asound.conf) |
| Capture | `pw-record` from `garage_music`, 48 kHz, 2 channels | [`audio_child.py`](../garage_audio/audio_child.py) |
| DAC | The exact card in the device policy, no fallback | [`audio_device.py`](../garage_audio/audio_device.py) |

### Ports

| Port | Used for | From your LAN |
|---|---|---|
| UDP 5353 | Discovery (mDNS) | Allowed |
| Pairing ports, chosen at run time | Spotify Connect | Opened after the listener is verified |
| TCP 8098 | Dashboard | On the one LAN address you configure, and on loopback |
| TCP 8095 | Music Assistant web page and API | **Blocked** |
| TCP 3483, 8097 | Player protocol and audio stream | **Not admitted**; used inside the shared namespace |
| TCP 1234 | CamillaDSP websocket | **Blocked. Never publish it** |

This is the full stack with [`compose.audio-network.yaml`](../compose.audio-network.yaml). The base [`compose.yaml`](../compose.yaml) alone runs
only Music Assistant, with host networking.

### Spotify Connect

1. Get the stack running. This is still [a porting job](../README.md#4-the-full-stack-is-a-porting-job): start with the
   [quickstart](guides/quickstart.md).
2. Put the phone on the same LAN as the audio host, not on a guest network.
3. Turn the amplifier down. In Spotify, choose **Garage Speakers**, then press **Play**.
4. Raise the amplifier slowly.

After a restart or reconnect, press **Pause, then Play**: an old "playing" state never opens the DAC. More in
[everyday Spotify playback](spotify-only-quickstart.md). Account and terms of the receiver are [your choice](spotify.md).

### Agent control

`playback_status`, `playback_pause`, `playback_stop`, `audio_volume_set` and `audio_mute_set` cover daily use. `playback_play` with a library
URI and `playback_source_switch` send a request to Music Assistant. Neither one opens the DAC for another source, and both results
say `audible_playback_claimed: false`.

## Route B: one hub, one rate, one limiter

Bring all sources into one sound server at 48 kHz, and let one CamillaDSP own the DAC.

```mermaid
flowchart LR
  SH["Shairport Sync"] --> H
  BT["Bluetooth A2DP"] --> H
  SC["Snapclient"] --> H
  MA["Music Assistant player"] --> H
  LI["Line-in or TV"] --> H
  H["Your PipeWire sink<br/>48 kHz, trim per source"] --> C["Your CamillaDSP<br/>EQ, crossover, limiter last"] --> DAC["USB DAC"] --> A["Amplifier"]
```

The products below are **not part of Garage Audio**, and this project has not tested these combinations. Take their install steps from their own
documentation. What matters here is where each one connects.

### The hub

Create a 48 kHz null sink in **your own** PipeWire. The `context.objects` block in [`pipewire.conf`](../config/pipewire.conf) is a working
model; do not touch the graph of the stack. Point every receiver at that sink, never at the DAC. Then save this as `source-hub.json`.
It is for two full-range speakers:

```json
{"devices": {"samplerate": 48000, "chunksize": 1024, "target_level": 2048, "enable_rate_adjust": true,
   "resampler": {"type": "AsyncSinc", "profile": "Balanced"},
   "capture": {"type": "Stdin", "channels": 2, "format": "F32_LE"},
   "playback": {"type": "Alsa", "channels": 2, "device": "hw:CARD=YourDAC,DEV=0", "format": "S32_LE"}},
 "filters": {"headroom": {"type": "Gain", "parameters": {"gain": -6.0}},
   "safety_limiter": {"type": "Limiter", "parameters": {"clip_limit": -1.0}}},
 "pipeline": [{"type": "Filter", "channels": [0, 1], "names": ["headroom"]},
   {"type": "Filter", "channels": [0, 1], "names": ["safety_limiter"]}]}
```

The resampler and rate adjust stay on although both sides run at 48 kHz: the hub and the DAC have separate clocks. The device worker of the
stack does the same. Set card, channels and format to those of your DAC, and check the file before you load it:

```sh
export PYTHONPATH="$PWD"
python3 -B -m garage_audio.cli lint-dsp check source-hub.json
```

Then, **with the amplifier off for the first run**, start it with the capture command that the stack uses:

```sh
pw-record --target garage_music \
  --properties='stream.capture.sink=true node.dont-fallback=true node.dont-move=true' \
  --rate 48000 --channels 2 --format f32 - | camilladsp source-hub.json
```

`garage_music` is the name of your sink here. Without `node.dont-fallback`, a missing sink could make it record a microphone instead.
For subs or bi-amp, build the channel map with the [companion guide](MULTI_ZONE_WORKSHOP_ARCHITECTURES.md#dac-cheat-sheet) first. Prefer
an ALSA loopback, or one configuration per source? See [two ways to switch](guides/source-switching-and-sample-rate-guide.md#two-ways-to-switch).

### Music Assistant

Run your **own** instance for route B, not the one in the stack: the stack blocks its web page from the LAN, and its lifecycle checks expect
their own settings. Give it a player on the hub, for example Squeezelite with the hub as its output. It then plays your library and radio,
and can host the [Spotify Connect](https://www.music-assistant.io/plugins/spotify-connect/) and
[AirPlay receiver](https://www.music-assistant.io/plugins/airplay-receiver/) plugins.

### AirPlay with Shairport Sync

Install [Shairport Sync](https://github.com/mikebrady/shairport-sync) and select an output backend that reaches your hub: PipeWire, PulseAudio
or ALSA, depending on how it was built. Check three things:

- **Output:** the hub. The default sound card may be the HDMI output or, worse, the DAC itself, past your limiter.
- **Rate:** classic AirPlay delivers 44.1 kHz. The hub converts it once.
- **Use:** music. Its buffer, from a quarter of a second to 2 seconds, is too late for a separate TV picture.

### Snapcast multi-room

A [Snapcast](https://github.com/snapcast/snapcast) server sends time-stamped audio to every client, over TCP 1704 by default. The garage client
plays into the hub. Every other room needs a client and a DAC of its own.

- **One buffer for all rooms,** sized for the worst link. The usual default is 1000 ms: fine for music, useless for video.
- **Correct DSP and room delay once,** in CamillaDSP **or** as Snapcast client latency, never both. Plan it with
  `python3 -B -m garage_audio.cli sync plan --preset-demo`, then [measure](zone-sync.md).
- **Not with the stock stack:** its firewall admits no Snapclient, Squeezelite or stream request from the LAN. `playback_group_set` can ask Music
  Assistant to group players, but a room that has to connect back to the stack will not get sound.

### Bluetooth A2DP

Easiest: a small hardware receiver with a line or optical output, connected like a [line input](#tv-turntable-and-other-line-in). Or pair the
phone with a Linux host that offers A2DP sink, through PipeWire or [BlueALSA](https://github.com/arkq/bluez-alsa), and route it to the hub.

- Close pairing after the guest has connected. Otherwise the neighbor's phone may be next.
- **Set the trim before the phone connects.** Phones without normalization are often the loudest source.
- Not for TV sound. SBC alone is planned at 220 ms.

### TV, turntable and other line-in

| Source | Connect it like this | Watch out for |
|---|---|---|
| Workshop TV | Optical input of the interface, or analog line-out | Set the TV to stereo **PCM**, not bitstream. Optical has its own clock |
| Turntable | Phono preamp with RIAA, then line input; ground wire to the preamp | A bare cartridge is far too quiet and has no bass |
| USB turntable or USB input | Appears as a second capture device | A second clock: it needs rate adjust or a hub that resamples |
| Mixer, tape deck | Line input, not microphone input | Input gain at minimum first |

```sh
python3 examples/analog-input/verify_analog_chain.py --preset mm-turntable-ported-sub
```

It checks cartridge gain, input headroom, hum risk and the rumble filter. With a ported sub, that filter matters: a warped record moves the cone at
frequencies you cannot hear. See the [vinyl guide](guides/analog-and-vinyl-setup.md).

**No route B yet?** With passive full-range speakers, a TV can use a second input of the amplifier. That sound **skips EQ, limiter and play cap**,
so never do this with an active crossover.

## 44.1 or 48 kHz: convert once

Spotify and classic AirPlay use 44.1 kHz; TV uses 48 kHz. Choose **48 kHz for the DAC and everything in front of it**, and let one good resampler do the
work. The stack already does this.

| You see or hear | Likely cause | Fix |
|---|---|---|
| Works after a restart, silent after switching source | The first program locked the device at another rate | One hub at 48 kHz |
| Pitch about 9 % high | 44.1 kHz audio played as 48 kHz | Set the real capture rate |
| A click every few minutes, only from the TV | Two clocks drift apart | Rate adjust **and** an async resampler |
| Everything plays, but conversion happens twice | Player and DSP both resample | Turn one off |

This example fails on purpose, and says what to change:

```sh
python3 examples/source-switching/verify_source_chain.py --capture-rate-hz 48000
```

In depth: [sample rate and clock sync](guides/sample-rate-and-clock-sync-guide.md).

## Lip-sync: the TV budget

| Job | Good up to | Unusable above |
|---|---|---|
| Music | 500 ms | 2500 ms |
| TV and video | 45 ms | 125 ms |
| Playing an instrument | 10 ms | 20 ms |

These are the limits of the project's planner for the whole audio chain. A TV delays its picture too, so what counts in the end is the **difference**.
Nominal delays of the link alone:

| Link | Delay | With a TV picture |
|---|---|---|
| Wire (optical, analog, HDMI audio) | 0 ms | **Yes** |
| aptX Low Latency, both ends | 40 ms | Perhaps |
| Spotify Connect, Bluetooth, realtime AirPlay 2 | 200 to 250 ms | No |
| Snapcast, buffered AirPlay | 1000 to 2000 ms | No |

```sh
python3 examples/latency-codec/audit_latency_chain.py --preset tv-spdif-usb-dac    # wired: PASS
python3 examples/latency-codec/audit_latency_chain.py --preset sbc-tv-huge-chunks  # Bluetooth: FAIL
```

1. **Use a wire** and the TV's game mode.
2. **Sound too late?** Make buffers smaller, or delay the picture if the TV can. A DSP delay only makes it later. The 1024-frame chunk of
   `source-hub.json` suits music; try 512 for a TV and listen for dropouts.
3. **Sound too early?** Add delay on all speaker channels, for that source only.

All delays are planning figures. [Measure yours](guides/av-lipsync-and-codec-latency.md#measure-it).

## Equal loudness: only cut

A quiet TV at -23 LUFS and a hot phone at -8 LUFS are **15 dB** apart. That is about 32 times the amplifier power when somebody switches. Cut the
loud sources down to the quietest one, and never boost the quiet one:

| Source | Typical loudness | Trim to match the TV |
|---|---|---|
| TV, European broadcast | -23 LUFS | 0 dB |
| Line-in | -18 LUFS | -5 dB |
| AirPlay | -16 LUFS | -7 dB |
| Spotify, normalized | -14 LUFS | -9 dB |
| Bluetooth phone, not normalized | -8 LUFS | -15 dB |

These are typical example values. Without a TV, use your quietest remaining source and the trims get smaller. Let the verifier do the sums:

```sh
python3 examples/source-switching/verify_source_chain.py --preset airplay-tv-optical-switching \
  --other-source spotify:48000:-14:-9 --other-source bluetooth:48000:-8:-15
```

It ends with `WARN`, because one resampler is not needed for every source. The loudness section passes.

- **Where the trim goes:** the input volume of that source in your hub. On the stack, use the volume in Spotify.
- **Leave normalization on in the apps.** Player normalization that can also *raise* quiet tracks breaks the cut-only rule. Limit it to cuts, or switch it off.
- **The limiter does not match loudness.** It catches peaks, from -12 to -0.1 dBFS.
- **After trimming, the amplifier knob sits higher.** A new, untrimmed source is then dangerously loud: start it low.
- **Nothing applies `cut_only_trim_db`** from a routing rule. It is a note for you or your agent.

Details: [cut-only trims](guides/source-switching-and-sample-rate-guide.md#cut-only-trims).

## Troubleshooting: start from the symptom

**Turn the amplifier down first,** so that a successful fix does not arrive at full volume.

| Symptom | Go to |
|---|---|
| Device is visible, timer runs, no sound | [Below](#visible-the-timer-advances-no-sound) |
| Device is not in the list | [Not visible](#not-in-the-list) |
| Sound stops after a while | [Stops by itself](#it-stops-by-itself) |
| Clicks, wrong pitch | [44.1 or 48 kHz](#441-or-48-khz-convert-once) |
| Lips and sound do not match | [Lip-sync](#lip-sync-the-tv-budget) |
| Echo between rooms | [Zone sync](zone-sync.md) |
| Hum | [Hum](guides/sound-troubleshooting.md#hum) |

### Visible, the timer advances, no sound

"Device appears in Spotify Connect or AirPlay, the playback timer advances, but no sound comes out." The timer only proves that **the receiver accepts
audio**. Everything after it can still be closed, muted or wired to the wrong place.

**On the Docker stack,** read the dashboard's Listen page, or ask your agent for `playback_status` and `diagnostics_analyze`. The operation
`audio.status` has the exact `readiness` and `reason`. Work from the top:

| # | What you find | Meaning | Do this |
|---|---|---|---|
| 1 | You use AirPlay, a library track or anything but Spotify Connect | The DAC opens for Spotify Connect only | Play from the Spotify app, or build [route B](#route-b-one-hub-one-rate-one-limiter) |
| 2 | `waiting_for_play` | No fresh Play was seen, often after a reconnect | **Pause, then Play.** Restart nothing |
| 3 | `receiver_unavailable`, `observation_unavailable` | Receiver not logged in or not active, or no report from it | Choose the speaker again. If it stays, check the containers |
| 4 | `network_unavailable` | The network carrier lost its authority, for example with its DHCP lease | Check router and link, then the [owner state](guides/troubleshooting.md#first-look-read-only). `backoff` and `waiting_for_dhcp` retry by themselves |
| 5 | `device_missing`, `device_changed`, `device_permission` | The DAC is off, or is not **exactly** the one in the policy (card, identity, node). There is no fallback card | Power and USB cable, then [device identity](guides/troubleshooting.md#device-identity-failures) |
| 6 | `playback_cap_reached`, `pause_expired` | 4 hours of play, or more than 10 minutes of pause | Nothing is broken. Press Play |
| 7 | `output_clipped` | Clipped samples stopped playback | Lower the volume or `headroom_db`, then Play. **Never raise a limit** |
| 8 | `owned_child_exited` after every Play | Known fault of older builds | [Update the audio image](guides/troubleshooting.md#sound-stops-as-soon-as-playback-starts) |
| 9 | `playing`, but the level is very low | Muted, volume near 0, or lowered by a scene or a quiet-hours rule. It does not come back up by itself | `audio_volume_get`, then `audio_mute_set` and `audio_volume_set` |
| 10 | `playing`, and the output level moves | The software delivers. The fault is after the DAC | Amplifier power, input, mute, cable. Compare the jacks with `dsp_status`; the reference system uses **3 and 4** |

There is no automatic ducking, so a "ducked" zone was turned down by someone, a scene, a rule or an agent. The limiter is not a likely cause: it lowers peaks and never
mutes. Then use `speaker_identify` for one speaker at a time, with the music stopped. It plays tones of -20 dBFS or less.
Step by step: [all speakers silent](guides/sound-troubleshooting.md#all-speakers-silent).

**On route B,** follow the sound from the receiver to the jack:

1. **Does the receiver play into the hub?** Look for its stream with `pw-top` or `wpctl status`. This is the most common mistake.
2. **Who owns the DAC?** `sudo fuser -v /dev/snd/*` must show only CamillaDSP on it. If a receiver is there, stop it: it skips your limiter.
3. **Is CamillaDSP running and moving audio?** `pgrep -a camilladsp`, then its log. Read the log before you restart.
4. **Does the rate match?** `grep -H . /proc/asound/card*/pcm*/sub*/hw_params`. `closed` means that nobody plays there.
5. **Is the DAC pinned by name?** `hw:0` can be another card after a reboot. Use `hw:CARD=YourDAC,DEV=0`.
6. **Is a mixer muted?** `amixer -c YourDAC`, if the DAC has a mixer at all.
7. **Right jacks?** Jack 3 is channel 2 in CamillaDSP. **With an active crossover, never try jacks at random:** bass kills tweeters.
   [Identify them](recipes/bi-amp.md#identify-each-output) with the amplifiers off.

To see what such a fault looks like in the verifier:

```sh
python3 examples/source-switching/verify_source_chain.py --preset visible-in-spotify-muted-sink
```

### Not in the list

1. Same LAN, no guest network, no VPN on the phone. On an iPhone, allow **Local Network** for the app.
2. From another Linux computer: `avahi-browse -rt _spotify-connect._tcp`. For AirPlay, use `_raop._tcp` or `_airplay._tcp`.
3. Listed there, but not on the phone? Look for client isolation in the access point.
4. Not listed? Check the receiver. On the stack: [device missing from Spotify](guides/troubleshooting.md#device-missing-from-spotify).

### It stops by itself

- **After 4 hours, or 10 minutes of pause:** intended. Press Play. The [play cap](guides/safety-invariants.md#playback-cap) cannot be raised.
- **At a fixed time:** a sleep timer or a quiet-hours rule.
- **At random, with dropouts:** weak Wi-Fi. Wire the audio host first; see [Wi-Fi tuning](guides/network-audio-and-wifi-tuning.md).
- **Every time, within a second:** see row 8 above.

## Before you invite people over

- [ ] Every source reaches the DAC through **one** limiter, or you know which one does not.
- [ ] Trims are set, and none is above 0 dB.
- [ ] Every source was started once at low volume, and once after switching from another.
- [ ] The TV was checked for lip-sync from where people stand.
- [ ] On route B, something stops playback after at most 4 hours. Nothing does it for you.
- [ ] Everybody knows where the amplifier switch is.

## Try it, then tell us

**Spotify Connect on one interface is the only path reported to work so far.** Your result moves the project, also if it failed:

- **Try it:** the [five-minute sandbox](guides/open-source-adoption.md#five-minute-sandbox-without-hardware) needs no hardware; the
  [quickstart](guides/quickstart.md) comes next.
- **Star it:** [a star](https://github.com/blankenshipz/garage-audio) helps other builders find the project.
- **Report it:** [open an issue](https://github.com/blankenshipz/garage-audio/issues/new/choose) with source, receiver and version, DAC, rate, route A or B,
  and the last step that worked. **Leave out** addresses, serial numbers, host names and tokens.
- **Contribute:** a tested receiver setup, or support for a second source in the stack, is a very welcome
  [pull request](https://github.com/blankenshipz/garage-audio/pulls). Start with [CONTRIBUTING](../CONTRIBUTING.md).

Next: [multi-zone workshop architectures](MULTI_ZONE_WORKSHOP_ARCHITECTURES.md), or [connect an AI agent](guides/agent-integration.md).
