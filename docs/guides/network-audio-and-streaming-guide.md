# Network audio and streaming protocols

How AirPlay, Spotify Connect, Snapcast and Dante move sound through a house and a garage, how the devices find each other, and how to lay
out a network that suits them. A small script audits the figures of your setup, and this page says plainly what it cannot see.

> **The one rule: finding a speaker and feeding it are two different problems.** A perfect link does not help a phone that cannot see the
> speaker. A speaker that shows up at once can still stutter all evening. Work out which of the two you have before you change anything.

> **Status:** the presets of the script are **illustrative assumptions** and its results are planning figures. Nothing on this page was
> measured on a real network. The descriptions of protocols and switches are general knowledge: if the manual of your device says
> something else, the manual is right.

| You want to | Go to |
|---|---|
| Choose a way to get the network into the garage | [Wire, bridge or Wi-Fi](#wire-bridge-or-wi-fi) |
| Know what each protocol needs | [Four protocols](#four-protocols) |
| Find a speaker that has vanished | [Discovery, mDNS and VLANs](#discovery-mdns-and-vlans) |
| Know if QoS would help | [Switch QoS basics](#switch-qos-basics) |
| Know how Garage Audio itself sits on the network | [How Garage Audio uses the network](#how-garage-audio-uses-the-network) |
| Check your own figures | [Run the auditor](#run-the-auditor) |
| Know what the script cannot see | [What this does not check](#what-this-does-not-check) |

| File | What it is |
|---|---|
| [`audit_network_audio.py`](../../examples/network-audio/audit_network_audio.py) | The script. Standard library only, uses no network, writes no file |
| [`test_network_audio.py`](../../examples/network-audio/test_network_audio.py) | Its tests |
| [Network audio advisor](../network-audio-advisor.md) | `garage_audio.network_audio_advisor`: every formula, threshold and limitation |

This page is the companion of [Network audio, Wi-Fi RF and jitter-buffer tuning](network-audio-and-wifi-tuning.md). That one covers signal,
walls, link budget, buffer sizes and how to measure them. This one covers protocols and network design, and does not repeat it.

## The short version

1. **Wire whatever does not move**: the server, the access points and the fixed speakers. Leave the Wi-Fi to phones.
2. **Start with one flat network.** Split off a VLAN for speakers only if you are ready to look after an mDNS reflector and firewall rules.
3. **A speaker that is missing is a discovery problem.** Look at guest Wi-Fi, client isolation and VLANs, not at the signal bars.
4. **A speaker that stutters is a link problem.** Look at signal, loss and jitter, and only then at the buffer.
5. **QoS sorts a queue. It does not make a weak radio link stronger.**
6. **Dante and other AoIP belong on wired switches.** For music in the garage you almost certainly do not need them.

Turn the volume down before you change a network that is playing. The music can come back suddenly.

## Wire, bridge or Wi-Fi

The other guide [compares Ethernet, MoCA and wireless bridges](network-audio-and-wifi-tuning.md#ethernet-moca-or-a-wireless-bridge) in cost,
effort and reliability. Here is the choice by situation:

| Your garage | Good choice | Why |
|---|---|---|
| Attached, an access point in the next room, wooden door | Wi-Fi at 5 GHz, the server on a wire | Short path and one radio hop. Wiring the server saves airtime for every zone |
| Attached, with a coax outlet | MoCA | Steady, and no new cable. The metal door no longer matters |
| Detached, a trench is open or planned | Fiber or outdoor Ethernet | The best link there is. Between buildings, fiber also carries no surge |
| Detached, no trench, clear view between the walls | Point-to-point bridge | Two aimed outdoor radios outside the metal, instead of a phone-sized antenna behind it |
| Detached, trees or parked vans in the view | A wire after all | A bridge without a clear view is just another weak radio link |
| A bench speaker that moves around | Wi-Fi from an access point **inside** the garage | The access point is on the wire or the bridge, and the last metres are easy |

### When MoCA or a bridge beats Wi-Fi

Take a detached garage with a closed metal door, and a house access point 28 m away. A stronger house router does not help much, because
the small radio in the speaker has to answer through the same door. MoCA and a bridge win because they **go around the door**, and an
access point or switch inside then serves the garage.

Three things to check before you buy:

- **It must be a bridge and not a router.** Garage and house should be one layer-2 network. Many range extenders and spare routers do NAT
  instead. The garage becomes a network of its own, web pages load fine, and every speaker in it vanishes from the phone in the house.
- **It must pass multicast**, because discovery needs it. With VLANs it has to pass the tags too.
- **The Garage Audio host itself wants a wire.** It appears on the network with a second MAC address, and that
  [usually does not work on a Wi-Fi client interface](../operations/porting.md#parent_interface-validate_interface).

### Mesh Wi-Fi: count the hops

A mesh node without a cable sends everything twice: from the main node to the garage node, and from there to the speaker. A second wireless
node in between adds another turn. Each hop waits for free airtime again, so the delay does not only grow, it also **varies** more.

Many mesh nodes have an Ethernet socket. A node with a wired or MoCA backhaul is an ordinary access point, and the extra hop is gone. This
is often the cheapest repair of all.

## Four protocols

| | AirPlay 2 | Spotify Connect | Snapcast | Dante / AoIP |
|---|---|---|---|---|
| **Who sends the sound** | The phone or computer, or in some cases the speaker fetches it itself | The speaker fetches it from the internet. The phone is a remote control | Your Snapcast server | Every device to every other, as you patch it |
| **Transport** | Realtime or buffered streams on the LAN | Ordinary internet connections, with a buffer in the player | TCP from the server to each client | Small UDP packets, unicast or multicast |
| **How it is found** | mDNS: `_airplay._tcp` and `_raop._tcp` | mDNS: `_spotify-connect._tcp`, and also through the Spotify account | mDNS: `_snapcast._tcp`, or simply the address of the server | mDNS for Dante. AES67 devices often use SAP or a manual entry |
| **Buffer** | Up to about 2 s when buffered, much less in realtime | Seconds, chosen by the player | 1000 ms by default, set on the server | Usually from 0.25 to 5 ms |
| **Rooms in sync** | Yes, between AirPlay 2 speakers | Only within the system of one maker, or behind a server that does it | Yes, that is its purpose | Yes, to a tiny fraction of a millisecond, by a shared clock |
| **Loss sounds like** | A gap, a speaker that drops out of the group | Nothing at first, then a pause | Nothing at first, then a gap or a room out of step | A click for every packet that is late |
| **Good for** | Playing from an Apple device | Music for hours without a phone nearby | Several rooms with open-source parts | Stages, studios, many live channels on a wire |

### Jitter and loss in one minute

**Jitter** is delay that varies. **Loss** is a packet that never arrives. What they do depends on two things: how much is in the buffer, and
whether there is time to send a packet again.

- **TCP** (Snapcast, and most internet streaming) repeats what was lost. Loss turns into delay, and you hear nothing until the buffer is empty.
- **UDP with a deadline** (Dante and AES67) does not wait. A packet that is late is as bad as a lost one.
- **Wi-Fi** repeats lost unicast frames by itself, so a bad radio link often shows up as jitter before it shows up as loss.

How large a buffer has to be is in [Tuning the jitter buffer](network-audio-and-wifi-tuning.md#tuning-the-jitter-buffer).

### AirPlay

The phone asks by mDNS who offers AirPlay, then connects straight to the speaker. Next to the audio there are connections for control and
timing, some of them on ports that are agreed on the way. That is why a firewall between phone and speaker needs more than one open port.

**In the garage:** the phone in your pocket is often the weakest part. If it is the one that sends, it needs a good link too, and the
music can stop when you walk to the end of the drive. Buffered AirPlay 2 hides short gaps. Realtime playback, such as the sound of a video,
has much less in reserve. The delay of both is in [Transports and codecs](av-lipsync-and-codec-latency.md#transports-and-codecs).

### Spotify Connect

The phone only says what to play. The speaker logs in to Spotify and fetches the stream itself. So the phone may leave and the music goes on,
and what counts is the path **from the internet to the speaker**.

It has two ways to be found, and this explains many riddles:

| Way | Works across VLANs | Notes |
|---|---|---|
| Local, by mDNS | No, unless something passes mDNS on and the firewall allows the connection | The only way for a guest with their own account |
| Through the account | Often yes, since it goes through Spotify's servers | Only for a device that is already logged in to **your** account |

**In the garage:** your phone shows the speaker, your friend's phone on the same bench does not. The speaker sits in the IoT VLAN and is still
logged in to your account. Your friend needs the local way, and that one is blocked. It is no fault of the speaker.

### Snapcast

The server cuts the music into chunks with a time stamp, and every client plays each chunk at the same moment, one buffer later. Clients
compare their clock with the server all the time and correct for small differences. All of this runs over TCP.

**Finding the server is optional.** If a client has the address of the server in its settings, it needs no mDNS at all. That makes Snapcast
the easiest of the four across VLANs: one routed connection from the client to the server (TCP 1704 by default) is enough for the sound.

**In the garage: how a double-hop mesh breaks the sync.** The kitchen is on a wire, and the garage is behind two wireless mesh hops:

1. The buffer was cut to 250 ms, because the pause button felt slow.
2. Somebody starts a large download. The hops queue, and chunks for the garage arrive in bursts. TCP repeats what was lost, later still.
3. The garage runs out of chunks and goes silent for a moment. The kitchen plays on.
4. The garage client starts again and has to find the right place. Its clock comparison travels over the same uneven link, so for a while
   you may hear an echo between the rooms.

The cure, in this order: a cable to the mesh node, then a buffer that suits the **worst** room, the same for all. The preset
[`wifi-mesh-hop-jitter`](#wifi-mesh-hop-jitter-warn) shows it in figures. Rooms that drift apart slowly on a **good** network have another
cause: see [several rooms](sample-rate-and-clock-sync-guide.md#several-rooms).

### Dante and AoIP

AoIP (audio over IP) replaces the multicore cable of a stage. Dante is the best known system, and AES67 is a standard that lets different
systems exchange streams. They send uncompressed audio in small packets and play it a few milliseconds later. One device is the clock leader, and
all others follow it by PTP, the Precision Time Protocol.

With 5 ms or less in reserve there is no time to send anything again. Therefore:

- **Wire everything.** Vendor guidance does not support Dante over ordinary Wi-Fi. A strong signal does not change that: see
  [`dante-aoip-over-wifi`](#dante-aoip-over-wifi-fail).
- Use gigabit switches without tricks, and turn **Energy-Efficient Ethernet** (EEE, "green Ethernet") off on the audio ports. Its naps upset
  the clock.
- If you use multicast flows, set up [IGMP snooping](#igmp-snooping-basics) with a querier.
- Keep it in one VLAN. Dante across routers needs extra management products.

**In the garage:** it makes sense if you record a band and want 16 microphones on one cable to the house. For four pairs of speakers that play
the same playlist, it brings cost and rules and no better sound. The tools for playing and hearing yourself are in
[live monitoring](av-lipsync-and-codec-latency.md#live-monitoring-instruments-and-dj-practice).

## Discovery, mDNS and VLANs

**mDNS** (Bonjour) is how a phone asks "who here can play music?" without a server. The question goes to the multicast address
224.0.0.251, UDP port 5353. That address is **link-local**: it reaches every device in the same layer-2 network, and routers do not pass it
on.

A **VLAN** is a layer-2 network of its own on shared switches. So this is not a defect. It is what both were made for:

```text
 VLAN "home"                    router                  VLAN "iot"
 phone                                                  speaker
   |-- "who offers AirPlay?" ---->| stops here
   |                              |                     (never hears the question)
```

### Why the speaker vanishes

| You see | Likely cause | What to do |
|---|---|---|
| The speaker is missing on guest Wi-Fi only | Guest networks are separate and isolate clients | Use the home Wi-Fi. That is what guest Wi-Fi is for |
| Missing since "smart devices" moved to an IoT VLAN | mDNS stops at the router | A reflector and firewall rules, or move the speaker back |
| Phone and speaker in one VLAN, and still missing | Client (AP) isolation, or an access point that filters multicast | Turn it off for that Wi-Fi |
| Spotify shows it to you, but not to a friend | You see it through your account | See [Spotify Connect](#spotify-connect) |
| It shows up, but connecting fails | Discovery passes, and the firewall blocks the rest | Allow the connection from the phone to the speaker |
| It is there for a few minutes, then gone | Multicast filtering without a querier, or a sleepy access point | See [IGMP snooping](#igmp-snooping-basics) |
| Missing in one app on an iPhone only | The app has no Local Network permission | Allow it in the settings of the phone |

To see what is announced, run one of these on a computer **in the same VLAN as the phone**, then again in the VLAN of the speaker:

```sh
avahi-browse -rt _airplay._tcp                  # Linux
avahi-browse -rt _spotify-connect._tcp
dns-sd -B _airplay._tcp local.                  # macOS, stop with Ctrl-C
```

If the speaker appears only in its own VLAN, you have found it: the link is fine and discovery does not cross.

### An mDNS reflector

A reflector (also called repeater, gateway or Bonjour forwarding) has a foot in both VLANs and repeats mDNS from one to the other. Many
routers have a switch for it. On a Linux router, Avahi can do it. The interface names are examples:

```ini
# /etc/avahi/avahi-daemon.conf
[server]
allow-interfaces=vlan10,vlan20

[reflector]
enable-reflector=yes
```

**That is only half of the work.** The reflector carries the question and the answer. The music needs normal routed connections, so the
firewall has to allow them:

- From the phones to the speakers. For AirPlay and Spotify Connect the ports can change, so a rule for the **address** of the speaker is
  usually more practical than one for a port.
- Replies back, which a stateful firewall allows by itself. AirPlay can also open connections or send timing packets from the speaker to the
  phone, so look at the firewall log if it connects and stays silent.
- From the speakers to the internet, if they fetch the stream themselves.

Run **one** reflector between two VLANs. Two of them can repeat each other in a loop. And list only the VLANs that need it: a reflector
tells each side what is on the other.

**Is the VLAN worth it?** For a few speakers you trust, one flat home network is a sound choice and has the fewest surprises. The
separation pays for cheap devices without updates. A speaker that everybody has to reach is seldom the best one to lock away.

### IGMP snooping basics

A simple switch sends multicast to **every** port, like a radio station. With **IGMP snooping** the switch listens to which devices join
a group, and sends the stream only there.

| Situation | Does it matter? |
|---|---|
| Spotify Connect, Snapcast, AirPlay to a few rooms | Little. The sound mostly goes as unicast, and mDNS is only a trickle |
| Dante or AES67 with multicast flows | Yes. Without it, every port carries every flow, and a 100 Mbps port or an access point can drown |
| Multicast reaching the Wi-Fi | Yes. Access points tend to send it at a slow rate and without repeats, which costs a lot of airtime |

Two traps:

- **Snooping needs a querier**, one device in the VLAN that keeps asking who still listens. Often this is the router, and some switches can do
  it. Without one, memberships expire and a stream that worked stops after a few minutes.
- **mDNS must not be filtered.** Its address belongs to the link-local range that switches should always send everywhere. If
  speakers vanish after you turned snooping on, turn it off as a test.

Snooping works **inside** a VLAN. It never carries anything from one VLAN to another, so it is no replacement for a reflector.

## Switch QoS basics

QoS decides **who goes first when there is a queue**. Packets can carry a label for it, the DSCP value in the IP header:

| Label | DSCP | Typical use |
|---|---|---|
| CS7 | 56 | Dante: the time-critical clock packets |
| EF | 46 | Voice over IP. Dante: audio. AES67: the clock |
| AF41 | 34 | Video calls. AES67: audio |
| CS0, best effort | 0 | Everything else, and usually most home streaming |

A label does nothing by itself. Every switch on the way has to **trust** it and put it into a faster queue. Switches differ in what they do by
default, and the labels are often erased on the internet. Look into the manual before you count on it.

### Why QoS rarely fixes weak Wi-Fi

A weak link has no queue to sort. It has a signal problem: frames get lost and are sent again at a lower rate. A priority packet that the
metal door swallows is just as lost as any other.

The preset [`weak-detached-garage-24ghz`](#weak-detached-garage-24ghz-fail) makes the point. The stream needs only 11.52 % of what the link can
carry, so nothing has to go first. It fails on signal, noise and loss, and QoS changes none of the three.

Wi-Fi has its own version, **WMM**, with four classes. It gives a marked packet a better chance to get the next free slot. That can help when
the channel is busy with your own traffic. It does not silence the neighbours, and it does not bring back a signal.

### When QoS matters

- **Dante or AoIP shares a switch** with cameras, backups or file copies. Follow the settings of the vendor.
- **A slow link is really full**: a 100 Mbps cable or a bridge to the garage that also carries the evening backup. Priority for the audio
  helps. Moving the backup to the night helps as much.
- **The internet line is the bottleneck.** A large upload can make Spotify stall. Here the queue is in the **router**, and its setting for smart
  queues (often called SQM) does more than a switch.

On a gigabit switch with a few music streams there is nothing to sort: four FLAC zones use
[less than one percent](#wired-gigabit-garage-hub-pass) of it.

## How Garage Audio uses the network

Garage Audio keeps its own network part small on purpose. This is what the files show:

| Part | Network | Where it is defined |
|---|---|---|
| Music Assistant, base file only | Host networking, "required for Spotify/Soloist LAN DNS-SD pairing" | [`compose.yaml`](../../compose.yaml) |
| Music Assistant and the player, full stack | One shared namespace with **its own address on the LAN**: a macvlan interface with its own DHCP lease | [`compose.audio-network.yaml`](../../compose.audio-network.yaml), [`audio_network.py`](../../garage_audio/audio_network.py) |
| Device worker, which opens the DAC | None (`network_mode: none`) | [`compose.audio.yaml`](../../compose.audio.yaml) |
| Dashboard | A private bridge, with port 8098 published on loopback and one LAN address | [`compose.dashboard.yaml`](../../compose.dashboard.yaml) |

So "host networking" is the plain base, for **one** container and one reason: discovery has to happen on the LAN, and a normal Docker bridge
does not take part in it. The [architecture roadmap](../architecture-roadmap.md) says that this need "does not justify host networking for
every service". The full stack goes one step further and replaces it: the speaker becomes
[a second device on your network](deployment-and-operations.md#host-prerequisites), with a firewall of its own.

**Why this stays simple:**

- **Discovery just works on a flat network.** The speaker sits in the same layer-2 network as the phone, like a speaker you bought. There is no
  reflector to configure and none is included.
- **There is little to attack.** The firewall in the namespace drops by default. From the LAN it admits DHCP, mDNS and only the pairing ports
  that were verified, as the [security page](../../SECURITY.md) lists. The process that opens the DAC has no network at all.
- **The last part of the way is not a network.** Music Assistant hands the sound to the player over loopback, and the player hands it to the
  worker through a local socket. Wi-Fi jitter cannot get in between. What crosses your network is discovery, control and the stream from
  Spotify to the host.
- **Your network stays yours.** The stack sets up no VLAN, no reflector, no IGMP and no QoS on your router or switches.

**What follows from it:**

- Put the phone and the audio host into the same VLAN. Discovery through a reflector is not tested in this repository. The checks are in
  [device missing from Spotify](troubleshooting.md#device-missing-from-spotify).
- The switch port must accept a second MAC address, and the DHCP server must give it a lease. Port security with one MAC per port stops
  the speaker: see [no DHCP lease](troubleshooting.md#no-dhcp-lease).
- The namespace drops IPv6, so only discovery over IPv4 counts.
- **The stack includes [no AirPlay receiver](architecture-and-safety.md#the-stack)**, and it sets up no Snapcast server and no Dante. Its
  firewall has no rule for Snapcast clients either. The four protocols are on this page because garages use them next to Garage Audio. The
  [zone sync planner](../zone-sync.md) calculates delays for such rooms and changes nothing.

## Run the auditor

Run every command from the root of the checkout. The script only calculates. It sends no packet, not even a ping.

```sh
python3 examples/network-audio/audit_network_audio.py --list-presets
```

```text
The preset values are ILLUSTRATIVE and not measurements. Replace them with your own readings.
  wired-gigabit-garage-hub [PASS] Snapcast: Server and four synchronized players in the garage, all
      on one gigabit switch.
  wifi-mesh-hop-jitter [WARN] Snapcast: Three synchronized players behind a wireless Wi-Fi 5/6 mesh
      hop, with the buffer shortened to 250 ms. The signal to the mesh node is good, but the hop
      adds jitter and some loss.
  hires-six-zones-wifi [WARN] Snapcast: Six players with 96 kHz / 24 bit FLAC on Wi-Fi 5. Signal and
      buffer are fine; the airtime gets tight.
  weak-detached-garage-24ghz [FAIL] Spotify Connect: One speaker in a detached garage on the 2.4 GHz
      Wi-Fi of the house, through two inner walls, the outer wall and the closed metal door.
  cross-vlan-no-mdns-reflector [FAIL] AirPlay 2: Phone and two speakers in different VLANs, without
      an mDNS reflector. The path through the busy router and the Wi-Fi also loses packets.
  cross-vlan-good-link-no-mdns [PASS] AirPlay 2: The same two VLANs without an mDNS reflector, but
      on a good link. The link figures pass, and the speakers are still not expected to show up on
      the phone.
  dante-aoip-over-wifi [FAIL] Dante/AoIP: Two receivers with 8 channels of uncompressed audio each
      over Wi-Fi 6, at a receive latency of 5 ms. The signal is good, but the p99 jitter alone is
      longer than that.
The status covers the figures of the advisor only, not discovery, VLANs or QoS.
```

| Status | Exit | Meaning |
|---|---|---|
| `PASS` | 0 | No problem in the stated figures. **Not a promise that the speaker is found** |
| `WARN` | 0 | It can work, but read every warning |
| `FAIL` | 1 | Expect dropouts. This is a result, not a crash |
| Refused | 2 | Invalid input, with one line `error: ...` on standard error |

The overall status is the worst of the sections. In a script, read `overall_status` from `--json`, because exit status 0 covers both `PASS` and
`WARN`.

### Options

Without options you get `wired-gigabit-garage-hub`. **Every value that you do not replace is an assumption of the preset.**

| Option | What it sets |
|---|---|
| `--preset NAME` | The starting values |
| `--list-presets` | Lists the presets with their status. Only `--json` goes with it |
| `--json` | The whole result as JSON, with inputs, checks and notes |
| `--codec`, `--sample-rate-hz`, `--bit-depth`, `--channels` | The format of one stream on this link |
| `--zone-count` | Number of zones. Each one gets a copy |
| `--link-type` | `ethernet_1000`, `ethernet_100`, `moca`, `wifi_6`, `wifi_5` or `wifi_4`: the slowest link that all streams share |
| `--measured-throughput-mbps` | Your reading, instead of the planning table |
| `--band-ghz`, `--distance-m`, `--obstacles` | The radio path. Obstacles look like `drywall,brick:2`, or `none` |
| `--tx-power-dbm`, `--tx-gain-dbi`, `--rx-gain-dbi`, `--noise-floor-dbm` | Radio details, if you know them |
| `--bluetooth-coexistence`, `--shop-emi-risk` | Active Bluetooth nearby, or shop equipment that runs. `--no-...` turns each off |
| `--rtt-ms`, `--jitter-p99-ms`, `--packet-loss-pct` | Your readings of the network |
| `--configured-buffer-ms` | The playback buffer |
| `--multi-room-sync`, `--no-multi-room-sync` | Whether several rooms play in sync. It raises the smallest buffer from 30 to 60 ms |

The options for the radio path need a Wi-Fi link type. How to get the readings is in [How to measure](network-audio-and-wifi-tuning.md#how-to-measure).
A few names differ between the two scripts of this folder, for example `--jitter-p99-ms` here and `--jitter-ms` there.

### How to read a report

- **`From:`** names the checks that decided the status. Start there.
- **`NOT CHECKED`** lists conditions that the preset only states. They have **no effect on the status**, good or bad.
- **`Network need`** is what the stated delay, jitter and loss call for. **`Safe minimum`** is that value or the floor, whichever is larger.
- The line of a check can differ from the table above it in the last digit, such as 20.90 and 20.91 Mbps: a need is rounded up in the
  check.
- **`Audit of this result: ok`** means that the figures are consistent with the inputs. It does not mean that the inputs are true.

## The presets

Two reports are shown in full. The others are **trimmed**: `...` marks lines left out. All of it is real output of the script.

### wired-gigabit-garage-hub: PASS

A server and four players on one gigabit switch. This is what boring, reliable audio looks like. Full output, exit status 0:

```sh
python3 examples/network-audio/audit_network_audio.py --preset wired-gigabit-garage-hub
```

```text
Network audio streaming audit

Preset:   wired-gigabit-garage-hub
Protocol: Snapcast
  Server and four synchronized players in the garage, all on one gigabit switch.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own readings.

OVERALL STATUS: PASS (figures of the advisor only, see NOT CHECKED)

NOT CHECKED by the advisor (only stated by the preset, no effect on the status):
  - Network: one flat LAN, so discovery crosses no VLAN
  - Switch QoS: none

Stream bandwidth: PASS
  Streams                 4 x flac, 48000 Hz, 24 bit, 2 channels
  Link type               ethernet_1000
  Practical throughput    900 Mbps (planning table of the advisor)
  Usable throughput       900 Mbps (airtime factor 1)
  One stream on the wire  1741.82 kbps
  All zones               6.97 Mbps, headroom 893.03 Mbps
  Limits                  pass up to 30 %, warn up to 50 %
  - PASS  utilization: 4 x flac needs 6.97 Mbps, which is 0.78 % of the 900 Mbps that ethernet_1000
    can use.
  Audit of this result: ok

Wi-Fi link (estimate): not judged, the streams use a wire

Jitter buffer: PASS
  Round trip, p99 jitter  1 ms, 1 ms
  Packet loss             0 %
  Multi-room sync         yes
  Configured buffer       1000 ms (48000 frames at 48000 Hz)
  Network need            6 ms
  Safe minimum            60 ms, the larger of the need and the floor of 60 ms
  Recommended             81 ms or more
  - PASS  packet_loss: The packet loss is 0 %.
  - PASS  buffer_size: The buffer of 1000 ms is 16.66 times the safe minimum of 60 ms.
  Audit of this result: ok

Recommendations:
  - The throughput comes from a cautious table; measure it at the place of the speaker, for example
    with iperf3, and check again.

Limits of the advisor:
  - The advisor does not model multicast, mDNS/Bonjour discovery, VLANs, IGMP snooping, QoS/DSCP,
    mesh hops as such, Dante/AoIP clocking or clock drift between rooms. Nothing here has tested
    them. They only show indirectly, through the throughput, the jitter and the loss that you state.
  - It does not check whether the options fit together, for example --band-ghz and --link-type.
  - All results are planning figures from stated values, not measurements.
  - Read-only: nothing was changed. This judges stated values with cautious planning figures and is
    no measurement. Measure the throughput, the signal and the loss at the place of the speaker
    before you rely on it, and turn the volume down before you change a network or a buffer that is
    playing.
```

A buffer of 1000 ms on a network that needs 6 ms is a large reserve. For music it costs nothing but a slower pause button.

### wifi-mesh-hop-jitter: WARN

Three Snapcast rooms behind a wireless mesh hop. Trimmed output, exit status 0:

```sh
python3 examples/network-audio/audit_network_audio.py --preset wifi-mesh-hop-jitter
```

```text
...
OVERALL STATUS: WARN (figures of the advisor only, see NOT CHECKED)
  From: jitter_buffer.packet_loss, jitter_buffer.buffer_size
...
Wi-Fi link (estimate): PASS
...
  - PASS  rssi: The signal (RSSI) is -52.52 dBm.
  - PASS  snr: The signal-to-noise ratio is 39.48 dB.
...
Jitter buffer: WARN
  Round trip, p99 jitter  12 ms, 40 ms
  Packet loss             0.6 %
  Multi-room sync         yes
  Configured buffer       250 ms (12000 frames at 48000 Hz)
  Network need            224 ms
  Safe minimum            224 ms, the larger of the need and the floor of 60 ms
  Recommended             303 ms or more
  - WARN  packet_loss: The packet loss is 0.6 %; less than 0.5 % is recommended.
  - WARN  buffer_size: The buffer of 250 ms is 1.11 times the safe minimum of 224 ms; at least 1.35
    times is recommended.
  Audit of this result: ok

Recommendations:
  - Find the cause of the loss first: use wired Ethernet or MoCA, a better Wi-Fi signal or a less
    busy channel.
  - Set the buffer to 303 ms or more, the same in every synchronized room. A larger buffer delays
    the sound, which matters for video and live monitoring.
...
```

**The signal is excellent and does not help.** -52.52 dBm is the last hop, from the node to the speaker. The trouble is behind the node. The
advisor knows no mesh hops: it sees only the 40 ms of jitter and the 0.6 % of loss that the preset states.

### hires-six-zones-wifi: WARN

Six rooms with 96 kHz / 24 bit. Trimmed output, exit status 0:

```sh
python3 examples/network-audio/audit_network_audio.py --preset hires-six-zones-wifi
```

```text
...
OVERALL STATUS: WARN (figures of the advisor only, see NOT CHECKED)
  From: stream_bandwidth.utilization
...
Stream bandwidth: WARN
  Streams                 6 x flac, 96000 Hz, 24 bit, 2 channels
  Link type               wifi_5
  Practical throughput    100 Mbps (stated)
  Usable throughput       50 Mbps (airtime factor 0.5)
  One stream on the wire  3483.65 kbps
  All zones               20.90 Mbps, headroom 29.10 Mbps
  Limits                  pass up to 30 %, warn up to 50 %
  - WARN  utilization: 6 x flac needs 20.91 Mbps, which is 41.81 % of the 50 Mbps that wifi_5 can
    use; at most 30 % is recommended.
...
Recommendations:
  - Connect the server and as many speakers as possible by wired Ethernet, or by MoCA over existing
    coax.
  - Play to fewer zones at once over this link, or split the zones between links.
  - Use a lossy codec such as opus_256 for the zones where it is good enough.
...
```

Here the air is the limit: 41.81 % of the usable throughput for music alone. Put the server and two or three of the rooms on a wire. Or
play at 48 kHz: half the rate, and half the load. [Choose the sample rate](sample-rate-and-clock-sync-guide.md#choose-the-sample-rate) explains
why you give up little.

### weak-detached-garage-24ghz: FAIL

One Spotify speaker, 28 m from the house, behind the closed metal door. Trimmed output, exit status 1:

```sh
python3 examples/network-audio/audit_network_audio.py --preset weak-detached-garage-24ghz
```

```text
...
OVERALL STATUS: FAIL (figures of the advisor only, see NOT CHECKED)
  From: wifi_link.rssi, wifi_link.snr, jitter_buffer.packet_loss
...
Stream bandwidth: PASS
...
  - PASS  utilization: 1 x spotify_ogg_320 needs 0.35 Mbps, which is 11.52 % of the 3 Mbps that
    wifi_4 can use.
...
Wi-Fi link (estimate): FAIL
  Band and distance       2.4 GHz, 28 m
  Transmitter             20 dBm, antenna gains 3 dBi (tx) and 2 dBi (rx)
  Obstacles               2 x drywall, 1 x insulated_exterior_wall, 1 x metal_garage_door
...
  - FAIL  rssi: The signal (RSSI) is -76.00 dBm, below the minimum of -75 dBm.
  - FAIL  snr: The signal-to-noise ratio is 16.00 dB, below the minimum of 18 dB.
...
Jitter buffer: FAIL
...
  - FAIL  packet_loss: The packet loss is 4 %; at 2 % or more no buffer makes playback reliable.
  - PASS  buffer_size: The buffer of 500 ms is 1.56 times the safe minimum of 320 ms.
...
Recommendations:
  - Do not rely on this link: use wired Ethernet, MoCA over existing coax, or a dedicated access
    point inside the garage that is itself wired.
  - Find the cause of the loss first: use wired Ethernet or MoCA, a better Wi-Fi signal or a less
    busy channel.
...
```

Bandwidth passes and the buffer passes, and it still fails. More megabits, a larger buffer and QoS are all the wrong tool. This garage needs
[a wire or a bridge](#when-moca-or-a-bridge-beats-wi-fi).

### cross-vlan-no-mdns-reflector: FAIL

Two AirPlay speakers in another VLAN, and a busy path that loses packets. Trimmed output, exit status 1:

```sh
python3 examples/network-audio/audit_network_audio.py --preset cross-vlan-no-mdns-reflector
```

```text
...
OVERALL STATUS: FAIL (figures of the advisor only, see NOT CHECKED)
  From: jitter_buffer.packet_loss

NOT CHECKED by the advisor (only stated by the preset, no effect on the status):
  - mDNS reflector: none. mDNS does not cross VLANs by itself, so the phone is not expected to find
    the speakers, however good the link is
  - Firewall rules between the VLANs: not known
...
Stream bandwidth: WARN
...
  - WARN  utilization: 2 x airplay2 needs 2.20 Mbps, which is 36.58 % of the 6 Mbps that wifi_5 can
    use; at most 30 % is recommended.
...
Jitter buffer: FAIL
...
  - FAIL  packet_loss: The packet loss is 2.5 %; at 2 % or more no buffer makes playback reliable.
  - PASS  buffer_size: The buffer of 2000 ms is 8.00 times the safe minimum of 250 ms.
...
```

**Read the `From:` line carefully.** The status comes from the 2.5 % packet loss, and **not** from the missing reflector. The next preset is the
proof.

### cross-vlan-good-link-no-mdns: PASS

The same two VLANs, still without a reflector, on a good link. Full output, exit status 0:

```sh
python3 examples/network-audio/audit_network_audio.py --preset cross-vlan-good-link-no-mdns
```

```text
Network audio streaming audit

Preset:   cross-vlan-good-link-no-mdns
Protocol: AirPlay 2
  The same two VLANs without an mDNS reflector, but on a good link. The link figures pass, and the
  speakers are still not expected to show up on the phone.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own readings.

OVERALL STATUS: PASS (figures of the advisor only, see NOT CHECKED)

NOT CHECKED by the advisor (only stated by the preset, no effect on the status):
  - mDNS reflector: none. mDNS does not cross VLANs by itself, so a PASS here says nothing about
    whether the phone finds the speakers
  - Firewall rules between the VLANs: not known

Stream bandwidth: PASS
  Streams                 2 x airplay2, 44100 Hz, 16 bit, 2 channels
  Link type               wifi_5
  Practical throughput    150 Mbps (stated)
  Usable throughput       75 Mbps (airtime factor 0.5)
  One stream on the wire  1097.35 kbps
  All zones               2.19 Mbps, headroom 72.81 Mbps
  Limits                  pass up to 30 %, warn up to 50 %
  - PASS  utilization: 2 x airplay2 needs 2.20 Mbps, which is 2.93 % of the 75 Mbps that wifi_5 can
    use.
  Audit of this result: ok

Wi-Fi link (estimate): PASS
  Band and distance       5 GHz, 6 m
  Transmitter             20 dBm, antenna gains 3 dBi (tx) and 2 dBi (rx)
  Obstacles               1 x drywall
  Losses                  61.99 dB free space, 4 dB obstacles
  Noise floor             -92 dBm, including 0 dB for shop EMI
  Bluetooth active        no
  Limits                  RSSI at least -75, better -65 dBm; SNR at least 18, better 25 dB
  - PASS  rssi: The signal (RSSI) is -41.00 dBm.
  - PASS  snr: The signal-to-noise ratio is 51.00 dB.
  - PASS  bluetooth_coexistence: No active Bluetooth is stated.
  Audit of this result: ok

Jitter buffer: PASS
  Round trip, p99 jitter  4 ms, 8 ms
  Packet loss             0.1 %
  Multi-room sync         yes
  Configured buffer       2000 ms (88200 frames at 44100 Hz)
  Network need            40 ms
  Safe minimum            60 ms, the larger of the need and the floor of 60 ms
  Recommended             81 ms or more
  - PASS  packet_loss: The packet loss is 0.1 %.
  - PASS  buffer_size: The buffer of 2000 ms is 33.33 times the safe minimum of 60 ms.
  Audit of this result: ok

Recommendations:
  - none

Limits of the advisor:
  - The advisor does not model multicast, mDNS/Bonjour discovery, VLANs, IGMP snooping, QoS/DSCP,
    mesh hops as such, Dante/AoIP clocking or clock drift between rooms. Nothing here has tested
    them. They only show indirectly, through the throughput, the jitter and the loss that you state.
  - It does not check whether the options fit together, for example --band-ghz and --link-type.
  - All results are planning figures from stated values, not measurements.
  - Read-only: nothing was changed. This judges stated values with cautious planning figures and is
    no measurement. Measure the throughput, the signal and the loss at the place of the speaker
    before you rely on it, and turn the volume down before you change a network or a buffer that is
    playing.
```

**A `PASS`, and the phone is still not expected to find the speakers.** The link would carry the music well. The script cannot see that
nobody can start it. If your report looks like this and the speaker is missing, go to [Why the speaker vanishes](#why-the-speaker-vanishes).

### dante-aoip-over-wifi: FAIL

Eight channels to each of two receivers over Wi-Fi 6, with a receive latency of 5 ms. Trimmed output, exit status 1:

```sh
python3 examples/network-audio/audit_network_audio.py --preset dante-aoip-over-wifi
```

```text
...
OVERALL STATUS: FAIL (figures of the advisor only, see NOT CHECKED)
  From: jitter_buffer.buffer_size

NOT CHECKED by the advisor (only stated by the preset, no effect on the status):
  - PTP clock sync, IGMP snooping and DSCP priority: not known
  - The advisor is made for buffered streaming. Its buffer floor of 30 ms (60 ms in sync) fails
    every AoIP latency of a few ms, on a good wired network too. For AoIP, compare the buffer with
    "Network need" instead, and take a recommended buffer as a sign that the network does not fit
    and not as a Dante setting
  - AoIP sends small packets with more header overhead than the 1.08 of the advisor, so the real
    load is higher
  - Dante over Wi-Fi: not supported by vendor guidance
...
Stream bandwidth: PASS
...
  All zones               19.91 Mbps, headroom 80.09 Mbps
...
Wi-Fi link (estimate): PASS
...
  - PASS  rssi: The signal (RSSI) is -39.41 dBm.
  - PASS  snr: The signal-to-noise ratio is 52.59 dB.
...
Jitter buffer: FAIL
  Round trip, p99 jitter  4 ms, 8 ms
  Packet loss             0.3 %
  Multi-room sync         yes
  Configured buffer       5 ms (240 frames at 48000 Hz)
  Network need            40 ms
  Safe minimum            60 ms, the larger of the need and the floor of 60 ms
  Recommended             81 ms or more
  - PASS  packet_loss: The packet loss is 0.3 %.
  - FAIL  buffer_size: The buffer of 5 ms is below the safe minimum of 60 ms.
...
```

Plenty of bandwidth and a superb signal. But the network need is 40 ms, and the receiver waits only 5. The jitter alone (8 ms) is longer than
that. **Do not take the 81 ms as a Dante setting.** It says that this network does not suit Dante.

## Use your own values

### Repair the mesh garage

Suppose the mesh node gets a cable, and the buffer goes back to the Snapcast default. The new jitter and loss are assumptions again: measure yours.
Trimmed output, exit status 0:

```sh
python3 examples/network-audio/audit_network_audio.py --preset wifi-mesh-hop-jitter \
  --jitter-p99-ms 15 --packet-loss-pct 0.2 --configured-buffer-ms 1000
```

```text
...
Overrides:
  --jitter-p99-ms = 15
  --packet-loss-pct = 0.2
  --configured-buffer-ms = 1000

OVERALL STATUS: PASS (figures of the advisor only, see NOT CHECKED)
...
Jitter buffer: PASS
  Round trip, p99 jitter  12 ms, 15 ms
  Packet loss             0.2 %
  Multi-room sync         yes
  Configured buffer       1000 ms (48000 frames at 48000 Hz)
  Network need            84 ms
  Safe minimum            84 ms, the larger of the need and the floor of 60 ms
  Recommended             114 ms or more
  - PASS  packet_loss: The packet loss is 0.2 %.
  - PASS  buffer_size: The buffer of 1000 ms is 11.90 times the safe minimum of 84 ms.
...
```

With only the larger buffer (`--configured-buffer-ms 1000` alone) the status stays `WARN`, because of the packet loss. **A buffer hides jitter. It
does not repair a link.**

### Move the weak garage to MoCA

Trimmed output, exit status 0:

```sh
python3 examples/network-audio/audit_network_audio.py --preset weak-detached-garage-24ghz \
  --link-type moca --rtt-ms 4 --jitter-p99-ms 5 --packet-loss-pct 0
```

```text
...
Overrides:
  --link-type = moca
  --rtt-ms = 4
  --jitter-p99-ms = 5
  --packet-loss-pct = 0
  The measured throughput of the preset was dropped, because it belongs to another link type. The
  jitter and the loss are still those of the preset, unless you replaced them.

OVERALL STATUS: PASS (figures of the advisor only, see NOT CHECKED)
...
Stream bandwidth: PASS
  Streams                 1 x spotify_ogg_320, 44100 Hz, 16 bit, 2 channels
  Link type               moca
  Practical throughput    400 Mbps (planning table of the advisor)
...
Wi-Fi link (estimate): not judged, the streams use a wire

Jitter buffer: PASS
...
```

Another link type drops the measured throughput of the preset, because it belongs to the old link. The jitter and the loss stay unless you
replace them, so give all three. If the last metres in the garage are Wi-Fi, audit those too.

### Dante on a good wire still fails

This one is a limit of the tool and not of the network. Trimmed output, exit status 1:

```sh
python3 examples/network-audio/audit_network_audio.py --preset dante-aoip-over-wifi \
  --link-type ethernet_1000 --rtt-ms 0.5 --jitter-p99-ms 0.2 --packet-loss-pct 0
```

```text
...
OVERALL STATUS: FAIL (figures of the advisor only, see NOT CHECKED)
  From: jitter_buffer.buffer_size
...
Jitter buffer: FAIL
  Round trip, p99 jitter  0.5 ms, 0.2 ms
  Packet loss             0 %
  Multi-room sync         yes
  Configured buffer       5 ms (240 frames at 48000 Hz)
  Network need            1.8 ms
  Safe minimum            60 ms, the larger of the need and the floor of 60 ms
  Recommended             81 ms or more
  - PASS  packet_loss: The packet loss is 0 %.
  - FAIL  buffer_size: The buffer of 5 ms is below the safe minimum of 60 ms.
...
```

The network needs 1.8 ms, and the receiver waits 5 ms: by the advisor's own formula that fits. It fails because of the **floor of 60 ms**,
which is meant for buffered streaming. For AoIP, compare your latency with `Network need` and ignore the verdict on the buffer. Then trust the
tools of the vendor, which count late packets.

### Invalid input

A value out of range is refused, not corrected. One line on standard error, exit status 2:

```sh
python3 examples/network-audio/audit_network_audio.py --packet-loss-pct 120
```

```text
error: argument --packet-loss-pct: '120' is not from 0 to 100 %
```

So is a radio option for a wire, because it would have no effect. Exit status 2:

```sh
python3 examples/network-audio/audit_network_audio.py --preset wired-gigabit-garage-hub --band-ghz 5
```

```text
error: --band-ghz: the link type ethernet_1000 is a wire; add a --link-type of wifi_6, wifi_5, wifi_4
```

## What this does not check

The auditor is a front end of `network_audio_advisor.py`. It adds no knowledge of its own. Between them they know the stated bandwidth, one radio
path and one buffer.

**Not modelled at all:**

| Topic | What that means for you |
|---|---|
| mDNS / Bonjour discovery | A `PASS` never says that a phone finds a speaker |
| VLANs, firewalls, client isolation | They are not inputs. Every preset that mentions them only states them |
| Multicast and IGMP snooping | Neither flooding nor a missing querier is seen |
| QoS, DSCP and WMM | There is no option for them, and no verdict depends on them |
| Mesh hops | Not counted. They show up only in the throughput, jitter and loss that you state |
| Dante and AoIP clocking (PTP) | Not looked at. A `PASS` on the wire says nothing about the clock |
| Clock drift between rooms | Not looked at. A larger buffer does not cure it |
| The internet line and the streaming service | A speaker that fetches its own stream depends on both |

**Modelled, but with assumptions that may not be yours:**

- **`NOT CHECKED` conditions have no effect.** They are text in the preset. If you add a reflector at home, no figure changes.
- **The advisor is made for buffered streaming.** Its smallest buffer is 30 ms, or 60 ms for rooms in sync. Every AoIP latency of a few ms
  fails, on a perfect wired network too.
- **Every zone counts as its own copy** (unicast). An AoIP multicast flow leaves the sender once however many devices listen, so the
  estimate can be too high for the link of the sender.
- **The headers count as a factor of 1.08.** That suits large packets. Small ones carry more: an AES67 packet with 1 ms of 24 bit stereo at 48 kHz
  holds 288 bytes of audio, and its RTP, UDP, IP and Ethernet headers add 58. That is a factor of 1.20, so for such streams the estimate is too
  low.
- **Wi-Fi counts half**, whatever your access point can do. That is cautious if the server is wired.
- **Options are not checked against each other**, such as a 2.4 GHz band with `wifi_5`.
- **It believes you.** The loss is an average, which hides bursts. The signal is an estimate from distance and walls.

The complete list is under [limitations of the advisor](../network-audio-advisor.md#limitations).

## A checklist for the weekend

1. Draw the path from the source to the speaker. Mark every radio hop.
2. Is the speaker missing? Compare `avahi-browse` in both VLANs before you touch anything else.
3. Does it stutter? Lay a temporary cable for an hour. If that cures it, the radio link is the cause.
4. Wire the server, then the access point or mesh node in the garage.
5. Measure throughput, delay, jitter and loss with the door closed, and give them to the auditor.
6. Set the buffer last, the same in every synchronized room.
7. Change one thing at a time, and keep the report of a good evening. It is the best thing to compare with on a bad one.

The [troubleshooting checklist](network-audio-and-wifi-tuning.md#troubleshooting-checklist) of the other guide goes deeper into signal, noise and EMI.

## Run the tests

```sh
python3 -m unittest examples/network-audio/test_network_audio.py
```

They test the auditor: the presets, the options, the refusals, and that its figures are those of the advisor. They use no
network, so they prove nothing about yours. The links and anchors of this page are checked with all others:

```sh
python3 -m unittest tests/docs_links.py
```

## Where next

- [Network audio, Wi-Fi RF and jitter-buffer tuning](network-audio-and-wifi-tuning.md): signal, walls, buffers and how to measure
- [Network audio advisor](../network-audio-advisor.md): the three checks from Python
- [Zone sync planner](../zone-sync.md): line up rooms that have different delays
- [Sample rate, resampling and clock sync](sample-rate-and-clock-sync-guide.md): clicks and drift on a good network
- [AV lip-sync, live monitoring and codec latency](av-lipsync-and-codec-latency.md): what each transport costs in time
- [Deployment and operations](deployment-and-operations.md): what the audio host needs, and what must stay private
- [Troubleshooting](troubleshooting.md): faults of the player, the containers and the address
