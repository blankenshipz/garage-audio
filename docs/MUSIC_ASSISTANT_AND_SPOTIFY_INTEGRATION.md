# Music Assistant and Spotify Connect: stream to your garage, keep the speakers safe

Pick **Garage Speakers** in the Spotify app and press Play: that is the daily routine. This guide shows the path the music takes, and the
boot contract that decides whether the system may start at all. You can check such a contract now, on a laptop, without any audio hardware.

You need Python 3.13 or newer, and nothing else:

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/audio-boot-verify-kit/verify_boot_contract.py --all
```

- [Signal-chain architecture](#signal-chain-architecture)
- [Zero-hardware 10-second contract check](#zero-hardware-10-second-contract-check)
- [The sample contracts](#the-sample-contracts)
- [Why Restart=no and SHA-256 receiver pinning protect your speakers](#why-restartno-and-sha-256-receiver-pinning-protect-your-speakers)
- [Standing 4-hour play cap and agent control](#standing-4-hour-play-cap-and-agent-control)
- [Contribute your streaming setup](#contribute-your-streaming-setup)

## Signal-chain architecture

```mermaid
flowchart LR
  SP["Spotify Connect"] --> MA["Music Assistant"]
  AP["AirPlay"] -.-> MA
  LL["Local library"] -.-> MA
  MA --> RX["Carrier / receiver<br/>SHA-256 pinned"]
  RX --> DSP["CamillaDSP<br/>cut-only EQ + limiter"]
  DSP --> DAC["ALSA USB DAC"]
  DAC --> AMP["Power amp"]
  AMP --> SPK["Garage speakers"]
```

> **Dotted sources need your own hub.** The Docker stack opens the DAC for a fresh Play from its pinned **Spotify Connect** receiver, and
> for nothing else. AirPlay or a library track can look as if it plays there and stays silent. For those sources, build
> [route B, your own hub](STREAMING_AND_SOURCE_INTEGRATION.md#route-b-one-hub-one-rate-one-limiter), where the limiter, the pin and the play
> cap are **your job**.

| Stage | What it does | What protects you |
|---|---|---|
| **Music Assistant** | Hosts the Spotify Connect receiver and the player | Its image is pinned by id |
| **Carrier / receiver** | Gives the stack its own network address; the receiver takes the stream | The running receiver binary must match `receiver_binary_sha256` |
| **CamillaDSP** | EQ, crossover, limiter | EQ only cuts, and the limiter is last on every output |
| **USB DAC** | The one device that may be opened | Its identity is fixed in `docker-device.json`, without a fallback |
| **Power amp and speakers** | Make it loud | You: turn the amplifier down before a first start |

## Zero-hardware 10-second contract check

The [verification kit](../examples/audio-boot-verify-kit/verify_boot_contract.py) uses the Python standard library only. It opens no network
connection and no audio device, writes no file and plays nothing.

```sh
python3 examples/audio-boot-verify-kit/verify_boot_contract.py --all
```

The end of the real output:

```text
ok   exit 2  unsafe_play_cap_over_240min
       CONTRACT_REFUSED: max_play_minutes
8 of 8 samples gave the documented result: 4 valid, 1 terminal stop, 3 refused.
```

`ok` means that the sample gave its documented result. So `--all` exits 0 although it contains unsafe samples: they were refused, as they
should be.

### Look at one contract

```sh
python3 examples/audio-boot-verify-kit/verify_boot_contract.py --list
python3 examples/audio-boot-verify-kit/verify_boot_contract.py --sample receiver_upgrade_sha256_mismatch_blocked
```

From the output of the second command, which exits 1:

```text
RECEIVER_SHA256_MISMATCH_TERMINAL_STOP  receiver_upgrade_sha256_mismatch_blocked  (exit 1)
  FAIL receiver_sha256_match: PermissionError: the receiver binary differs from its pin (pinned 0123456789ab..., observed fedcba987654...)
```

### Check your own contract

A contract is a **review sheet**: you write down what you observed. It is not `audio-boot.json`, and the kit never reads your host. Copy the
`contract` object of the closest entry in
[`sample_boot_contracts.json`](../examples/audio-boot-verify-kit/sample_boot_contracts.json) to a file outside the repository, change the
values, and run:

```sh
python3 examples/audio-boot-verify-kit/verify_boot_contract.py --contract-file my-contract.json
python3 examples/audio-boot-verify-kit/verify_boot_contract.py --contract-file my-contract.json --json
```

The hashes in the samples are counting patterns. Never use one as a real pin.

### Get a safe CamillaDSP starting point

```sh
python3 examples/audio-boot-verify-kit/verify_boot_contract.py --sample two_one_ported_sub_ma_pinned_valid --emit-safe-yaml
```

The pipeline ends with the ported sub: the subsonic high-pass comes first, the limiter last.

```yaml
  - type: Filter
    description: sub
    channels: [2]
    names: [sub_subsonic, sub_lowpass, output_limiter]
```

Every generated configuration has to pass the [DSP linter](dsp-linter.md) with 0 violations and 0 warnings, or the contract is refused. The
devices and the EQ values are placeholders: replace them and lint again. Only valid contracts give a configuration.

### What is checked

| Field | Rule |
|---|---|
| `audio_boot_json_mode` | Exactly `0600` |
| `docker_device_json_mode` | Exactly `0444` |
| `receiver_binary_sha256`, `observed_receiver_sha256` | 64 lowercase hex characters each, and equal |
| `systemd_restart` | Exactly `no`; never `always` or `on-failure` |
| `max_play_minutes` | A whole number from 1 to 240 |
| `limiter_dbfs` | -12.0 to -0.1 dBFS |
| `speaker_mode`, `output_channels` | `stereo` with `[0, 1]`, `2.1` with `[0, 1, 2]`, `biamp` with `[0, 1, 2, 3]` |
| `streaming_source` | `spotify_connect`, `music_assistant`, `airplay` or `local_library` |
| `ported_sub`, `fb_hz`, `subsonic_hpf_hz` | High-pass at least 18 Hz **and** at least 0.75 × the port tuning |
| `tweeter_hpf_hz` | Bi-amp only, and mandatory there: at least 800 Hz |

| Exit status | Meaning |
|---|---|
| 0 | Valid |
| 1 | The receiver differs from its pin: terminal stop |
| 2 | Refused, unsafe, malformed or a usage error; also if the receiver differs **and** something else is unsafe |

`--bypass-sha256-pin`, `--allow-restart-always` and `--allow-exceed-play-cap` exist only to be refused, with exit status 2.

**A pass is not a permission to play loud.** The kit does not know your drivers, your amplifier or your volume.

## The sample contracts

| Sample | Shows | Expected result |
|---|---|---|
| `stereo_2ch_spotify_connect_pinned_valid` | Stereo, matching pin, 240 minutes, limiter at -1.0 dBFS | Valid, exit 0 |
| `two_one_ported_sub_ma_pinned_valid` | Ported sub tuned to 28 Hz, subsonic high-pass at 21 Hz | Valid, exit 0 |
| `active_biamp_4ch_ma_pinned_valid` | Four outputs, tweeter high-pass at 1600 Hz | Valid, exit 0 |
| `receiver_upgrade_sha256_mismatch_blocked` | An update replaced the receiver | **Terminal stop, exit 1** |
| `short_session_90min_curfew_valid` | 90 minutes, limiter at -3.0 dBFS | Valid, exit 0 |
| `unsafe_world_readable_boot_json` | `audio-boot.json` with mode 0644 | **Refused, exit 2** |
| `unsafe_systemd_restart_always` | `Restart=always` | **Refused, exit 2** |
| `unsafe_play_cap_over_240min` | 480 minutes of playback | **Refused, exit 2** |

## Why Restart=no and SHA-256 receiver pinning protect your speakers

The receiver decides what reaches your amplifier, and Music Assistant can download a new one on its own. The pin turns that silent change into a
question for you. `Restart=no` makes sure that the question stays on the table.

| What happens | What the stack does | What a restart loop would do |
|---|---|---|
| **The receiver differs from its pin** | Refuses it and stops with exit 1 | Try the unknown binary again and again |
| **The DAC worker fails or the DAC is lost** | Closes the output and stops | Reopen a faulty device, with a possible thump each time |
| **A policy or permission check fails** | Stops with exit 1 | Bury the first error under a hundred copies |

A stopped system is quiet, and its journal ends with the reason. The base unit
[`garage-audio-network.service`](../config/system/garage-audio-network.service) has `Restart=no`. The optional
[recovery drop-in](audio-recovery.md) keeps it and retries only exit status 75, a network or Docker that was not ready yet, under a start
limit. Exit 1 is never retried by systemd.

### When Music Assistant updates the receiver

**Do not copy the new hash from the host into the pin just to get the music back.** That accepts whatever is there.

1. **Leave the service stopped**, and save the journal.
2. **Find the reason.** Did you update Music Assistant, or did it fetch a new receiver? Treat an unexplained change as a possible compromise.
3. **Verify the new binary.** Get its version and hash from the publisher, on another machine, and compare all 64 characters with the file on
   the host.
4. **Decide:**
   - **Confirmed:** change only `receiver_binary_sha256`, keep the file root-owned with mode 0600, and check the candidate with
     [`scripts/check-host-config`](../scripts/check-host-config).
   - **Not confirmed:** go back to the binary you pinned before, from your backup, and leave the pin alone.
5. **Start once, by hand**, with the amplifier turned down.

The commands for each step are in [update a pin safely](SELF_HOSTING_OPERATIONS_RUNBOOK.md#update-a-pin-safely).

**What the pin does not say:** that the binary was good when you accepted it. It only proves that it is still the same one.

## Standing 4-hour play cap and agent control

Playback ends after at most **240 minutes**, so a forgotten system does not play all night. In the Docker stack the device worker enforces it.
No setting, scene, tool or agent extends it, and a pause does not either. A new Play starts a new 4 hours. CamillaDSP itself has no such cap:
with your own hub, you need a timer of your own.

Within these limits, agents work directly. The [on-platform agent](agent-sdk.md) in the dashboard and your own MCP client can control playback, tune
and diagnose autonomously, through three servers:

| Server | Tools | Use it for |
|---|---|---|
| **Garage Audio MCP** | 116 | Playback, rooms, scenes and the rest of a running system |
| **Ops MCP** | 197, of which 136 are read-only | Diagnosis, planning, measuring and DSP |
| **Remote MCP** | 3 | Status, capabilities and diagnostics, read-only |

Connect a client with the [MCP client guide](AGENT_AND_MCP_INTEGRATION_GUIDE.md), and find every tool in the [MCP reference](guides/mcp.md).
The bounds are the same for a person and an agent: cut-only EQ, limiter last, 240 minutes.

## Contribute your streaming setup

**Did a check make sense, or did it miss your case? Both help the next builder.**

- **Share a provider setup or receiver notes.** What works, with which versions, and what broke after an update:
  [open an issue](https://github.com/blankenshipz/garage-audio/issues).
- **Add a sample contract or a check.** [Open a pull request](https://github.com/blankenshipz/garage-audio/pulls). A good one adds the sample,
  its expected result and a test.
- **First contribution?** [CONTRIBUTING.md](../CONTRIBUTING.md) explains the setup and the tests.
- **Useful to you?** [Star the repository](https://github.com/blankenshipz/garage-audio) so that others find it.

Before you post, remove tokens, addresses, serial numbers, account names and the hashes of your own files.

## Related guides

- [Everyday Spotify playback](spotify-only-quickstart.md): play, pause and what to expect
- [Spotify accounts and consent](spotify.md): the two receiver engines and their terms
- [Streaming and source integration](STREAMING_AND_SOURCE_INTEGRATION.md): AirPlay, Bluetooth, TV and turntable
- [The boot transaction](audio-boot.md): the exact format of `audio-boot.json`
- [Starter presets](PRESET_LIBRARY_AND_RECIPES.md): more complete CamillaDSP configurations
- [Speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md): every protection, and where it is enforced
