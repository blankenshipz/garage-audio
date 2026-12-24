# Planning your own system

This page was moved out of the top-level README. It is **planning advice, not an install
procedure**. The values of your host and your DAC are configuration, but nobody has installed the
full audio stack on a second host yet; see
[Quickstart, path 3](quickstart.md#path-3-the-full-audio-stack-is-a-porting-job) for what is still in
the way. Docker is the only supported stack; the native units in the repository are legacy.

Start with a working stereo, then add DSP experiments and measurement. You do not
need a subwoofer, microphone or agent just to listen.

## What to plan for

| Piece | What to plan for |
|---|---|
| Host | Linux amd64 with systemd and root access, Docker Engine, a Docker Compose new enough for the `!reset` and `!override` tags used in `compose.audio.yaml` and `compose.audio-network.yaml`, persistent storage, a trusted LAN and SSH access. |
| Audio interface | See [hardware compatibility](../hardware-compatibility.md) before you buy. One USB DAC with 2 to 32 output channels, described in the root-owned device policy. Six [built-in profiles](../hardware-profiles.md) supply defaults, and `scripts/bootstrap-container-audio.py --inspect` shows what yours offers. Only the Behringer UMC1820 has been used on real hardware. The system opens exactly the DAC in the policy; it is not plug-and-play. |
| Speakers and amplification | A compatible amplifier and passive speakers, or suitable powered speakers, with correctly matched line-level connections and accessible physical volume/mute controls. |
| Optional subwoofer | A powered sub with a compatible line/LFE input on a free interface output (UMC1820: output 5). Listing that output third in the root-owned device policy switches the layout to 2.1 with an 80 Hz LR4 crossover; [two subs (2.2) or bi-amping](../audio-configuration.md#role-based-topologies) need four outputs. For two or more subs, [`garage-audio multisub`](../multisub-optimizer.md) plans delay, polarity and trim. The crossover, sub trim and delay can be changed later. For a ported sub, look up the port tuning: below it the cone is not protected without a subsonic high-pass. Plan the crossover and set the sub's own controls (gain at minimum, low-pass open, phase 0) before enabling 2.1. |
| Optional extra rooms | One player per room that Music Assistant can group with the garage. This project drives only the garage DAC. See [more than one room](#more-than-one-room). |
| Optional measurement kit | A calibrated microphone, its matching calibration file and repeatable placement. A USB calibrated microphone (UMIK-style, with its 0° and 90° calibration files) or an analogue mic on an interface input both work. REW text import supports measurements made externally; automated capture has additional hardware and approval prerequisites. |

The browser/MCP workspace, room records and REW analysis are not tied to the author's
speaker models. **The hardware output policy is device-specific**: you write one for your DAC and
your wiring. Nothing is detected and used by itself.

## Your path from hardware to music to DSP

For parts, wiring and an example configuration per speaker layout, use the [recipes](../recipes/README.md).

1. **Map the physical system.** Identify the interface, left/right outputs, amplifier
   inputs and safe gain settings. Leave any uncommissioned sub output disabled.
2. **Install the software and private state.** This needs operator setup and, today,
   porting work; it is not `docker compose up`. Start with [porting](../operations/porting.md) and the
   unverified [install procedure](../operations/install.md). Read
   [Docker installation](../docker-install.md), [container audio topology](../container-audio.md) and
   [device isolation](../dac-isolation.md) as records of how the reference host was built.
3. **Choose and authorize a music source.** Configure it in Music Assistant using
   the provider's own account/consent process. Source selection and speaker-output
   readiness are separate; a populated music library does not prove audio can play.
4. **Establish quiet stereo playback.** Commission the exact outputs with low
   physical gain, then verify Play, Pause, Stop and reconnect. Spotify Connect is
   the project's demonstrated route; qualify a different provider before relying on it.
5. **Prepare your DSP configuration.** Inspect the active routing and headroom;
   prepare a proposal for your layout, review its diff and validation, and retain
   the previous configuration. An agent can apply it directly unless the
   root-owned tuning policy says `hardware_apply: false`. If you want a human approval
   record and a self-reverting trial for each change, set `require_approval: true` on the
   ops server; the agent's account must then have no `sudo` and no Docker access. A change
   stops playback: press Play again. Corrections are cut-only (no boost). See
   [how a change reaches the speakers](measure-improve-verify.md#how-a-change-reaches-the-speakers).
6. **Measure before correcting.** Create a room/listening plan, import measurements,
   analyze and propose conservative cuts. Only call a change an improvement after
   matching new measurements, not because its predicted curve looks better. See
   [measure, improve, verify, roll back](measure-improve-verify.md).

## Choose a provider, not a different DSP stack

Music Assistant separates **where music comes from** from **which player receives
it**. Its upstream [music-source catalog](https://www.music-assistant.io/music-providers/)
includes local files, media servers such as Jellyfin/Plex, and streaming providers
such as Spotify, Qobuz and Tidal. Configure your chosen source in Music Assistant's
music-source/provider settings and follow the instructions for your installed version;
subscriptions, authentication and features vary by provider.

Garage Audio's output side is Squeezelite → PipeWire → CamillaDSP → ALSA. That
separation is the integration point for other sources: you should not need a new
EQ engine for each music service. **It is not yet a compatibility guarantee:**
those upstream providers have not all been qualified through this project's guarded
playback lifecycle. Adding a provider does not automatically arm the DAC or make
agent-initiated Play available. For another source, first verify the selected MA
player, admission/stop behavior, volume handling and reconnect on your installation.

Spotify has two distinct roles in Music Assistant:

* A **Spotify music source** supplies library/playback access inside Music Assistant.
* The **Spotify Connect plugin**, using the Soloist receiver on the documented path,
  advertises the selected MA player in the Spotify app. It is not another local audio
  transport; Squeezelite remains the player feeding the DSP chain.

The Garage Audio setup workflow focuses on the latter. Other provider onboarding
belongs in Music Assistant; the dashboard is not a universal provider wizard.

## More than one room

The full stack runs one set of speakers, the garage. Three separate things are involved in playing in other rooms:

| Part | What it does |
|---|---|
| Spotify Connect | Brings music from the phone to the garage player. It does not connect the rooms |
| Music Assistant | Groups other players with the garage player, also through [an agent](agent-workflows.md#play-in-two-rooms) |
| `garage-audio sync` | Plans how long each of 2 to 16 zones should wait for the slowest one. Read-only: it applies nothing |

The planner estimates from the settings of your zones, or uses arrival times that you measured. You set the delays
yourself. A fixed delay does not correct drifting clocks, and through an open door two rooms can still be heard apart. See
[zone sync](../zone-sync.md). Multi-room playback has not been verified on real hardware in this project.

## The everyday experience (reference installation)

For the commissioned Spotify Connect path, the listening experience is:

1. Open Spotify on a phone on the same trusted Wi-Fi.
2. Select **Garage Speakers** and press **Play**.
3. Use Spotify to pause, resume or stop. Dashboard and MCP controls also expose
   status and silence controls; neither is required to start ordinary listening.
4. Close and reopen Spotify to return to the same receiver. After a reconnect with
   stale playback state, Pause then Play creates a fresh playback transition.

Ordinary listening needs no daily terminal command, Music Assistant session button or
approval. Provider onboarding is a one-time setup concern. The short-lived approvals
(`sudo scripts/approve-audio-change ...`) exist only with `require_approval: true` on the ops
server; they are separate from normal playback. The 4-hour limit on one
playback session is unchanged by any of this.

For the reference fixed-level stereo setup, the amplifier knob is the primary
volume control; Spotify supplies optional digital attenuation. Start with the
amplifier turned down and raise it slowly. DSP headroom is not a safe-loudness
guarantee. See [everyday Spotify playback](../spotify-only-quickstart.md).

## Reference hardware

The reference system uses a UMC1820, Fosi V3 amplification and Klipsch R-28F mains;
an R-12SW powered sub is the intended 2.1 addition. These are the author's equipment,
not requirements. Stereo OUT3/OUT4 has user-reported working Spotify playback. With the
device policy set to `outputs: [3, 4, 5]`, the Docker hardware worker also feeds the sub's
line/LFE input from OUT5 with an 80 Hz LR4 crossover and a protection limiter on every output (see
[Powered sub on OUT5](../audio-configuration.md#powered-sub-on-out5)); level and phase are
not acoustically verified. The observed Linux playback PCM is 12-channel S24_3LE/48 kHz;
historical 20-channel software templates do not establish the physical jack map.

## Related

* [Recipes: one page per speaker layout](../recipes/README.md)
* [Hardware compatibility](../hardware-compatibility.md)
* [Sound troubleshooting](sound-troubleshooting.md): start from what you hear
* [Why this project exists](why-not-an-avr.md)
* [Architecture](../design/architecture.md)
