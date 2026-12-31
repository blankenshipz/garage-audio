# Install procedure for the Docker stack (best effort, not verified)

> **This procedure has never been completed on a fresh host.** It was assembled by reading
> `docs/docker-install.md`, `docs/container-audio.md`, `docs/audio-boot.md`,
> `docs/audio-recovery.md`, the scripts and the Dockerfiles. No command on this page was
> run while writing it: there was no Docker, no root and no audio hardware available.
> The reference host was built up incrementally over weeks, not from this sequence.
>
> Several steps are **known not to work as shipped**. They are marked
> **[BROKEN]**. Steps that should work but were not tried are marked **[UNVERIFIED]**.
> The list of [known gaps](#known-gaps) at the end is the honest summary. If you only
> want to try the software, use [quickstart paths 1 and 2](../guides/quickstart.md)
> instead.

This is the procedure for the Docker stack, the only supported deployment. The native
units of generation A are legacy and are not covered
([architecture](../design/architecture.md#1-two-generations-in-one-tree)).

Before starting, read [porting](porting.md). It lists the per-install values this
procedure asks for (install root, DAC, parent interface, carrier MAC), their exact
format and the error each one produces when wrong.

Placeholders: `192.0.2.10` (the host's LAN address), `<user>` (the account with uid 1000),
`/srv/garage-audio` (install root), `<SERIAL>` (your interface's USB serial),
`<PARENT_INTERFACE>` (the wired LAN interface), `<CARRIER_MAC>` (a locally administered
MAC address for the carrier),
`<release>` (a name you choose for one immutable copy of the source, for example a commit
id).

## Overview

| Step | What | State |
|---|---|---|
| [0](#0-prerequisites) | Host prerequisites | Listed from the code |
| [1](#1-per-install-values) | Choose the per-install values | Configuration; see porting |
| [2](#2-build-the-three-images) | Build dashboard, audio and patched Music Assistant images | [UNVERIFIED] |
| [3](#3-state-directories-and-environment) | State directories, `.env`, dashboard token | [UNVERIFIED] |
| [4](#4-music-assistant-spotify-connect-and-tokens) | Music Assistant onboarding, Soloist digest, MA tokens | No supported fresh-host path |
| [5](#5-device-bootstrap) | Inspect, check and apply your DAC: udev rule, `garage-dac` account, device policy, lock | [UNVERIFIED] |
| [6](#6-install-the-network-helper) | `scripts/install-audio-network.py` | [UNVERIFIED] |
| [7](#7-frozen-inputs-and-boot-configuration) | Root-owned frozen inputs and `/etc/garage-audio/audio-boot.json` | [UNVERIFIED] |
| [8](#8-owner-unit-and-drop-ins) | systemd unit, recovery drop-in, release directory | Layout undocumented |
| [9](#9-first-start) | First start | Makes sound; read first |
| [10](#10-agent-tuning-optional) | Agent tuning: tuning policy, approvals, sub, ops server (optional) | [UNVERIFIED] |

## 0. Prerequisites

Hardware and network:

* A Linux x86_64 host with systemd and root access. arm64 is not supported
  ([porting](porting.md#amd64-only)).
* A USB DAC with 2 to 32 output channels that [a device policy can describe](../hardware-profiles.md),
  preferably with a 48 kHz mode (room measurement needs it), and amplification on the outputs you
  name. Only the Behringer UMC1820 has been used on real hardware, with an amplifier on outputs 3
  and 4.
* A LAN port whose switch and DHCP server will give a second lease to an additional MAC
  address (the stack uses macvlan). The phone running Spotify must be on the same network.

Software on the host:

* Docker Engine and a Docker Compose that understands the `!reset` and `!override` YAML
  tags used in `compose.audio.yaml` and `compose.audio-network.yaml`. The repository does
  not state a minimum version.
* The commands the installer checks for: `docker`, `ip`, `nsenter`, `nft`, `busybox`
  (for `udhcpc`), `tcpdump` (`scripts/install-audio-network.py`). Also `/usr/bin/python3`,
  `fuser` (package `psmisc` on Debian-family systems), `systemd-sysusers` and `udevadm`
  for the device bootstrap.
* Disk space. `docs/docker-install.md` plans for roughly 3.4 GiB free for a clean build
  and insists on a 2 GiB reserve; CI requires 6 GiB before building one image. Treat
  those as the author's planning figures, not measurements for your host.

Accounts ([porting](porting.md#fixed-uids-and-gids-1000-to-1003)): uid 1000 will own the
state; uid 1002 must be free for the `garage-dac` account the bootstrap creates.

Distribution, kernel and Docker versions of the reference host are not recorded in the
repository. The audio image is Debian Bookworm based; `docs/docker-install.md` records
PipeWire 0.3.65, WirePlumber 0.4.13 and Squeezelite 1.9.9 as the versions observed in the
author's image.

## 1. Per-install values

The values that bind an installation to a host are configuration, read from root-owned
files and validated by `garage_audio/host_config.py`. Decide them now; you write them in
steps 5 and 7. Formats and error messages are in [porting](porting.md).

`scripts/install.sh` (or `garage-audio init`) writes candidates with these values filled in
and generates a carrier MAC if you give none. It installs nothing: review the files, then
use them in steps 3 and 7. Hashes, image ids and the serial stay as placeholders.

| Value | Goes into | Written in |
|---|---|---|
| `install_root`, for example `/srv/garage-audio` | `/etc/garage-audio/audio-boot.json`; `ma_settings` is derived from it, and `.env` must agree | Step 3 (`.env`), step 7 |
| Your DAC: `<SERIAL>` (or its USB port), and for anything but a UMC1820 its model, format, outputs and layout | `/etc/garage-audio/docker-device.json` | Step 5 (the bootstrap writes it) |
| `<PARENT_INTERFACE>` | `parent_interface` in `/etc/garage-audio/audio-boot.json` | Step 7 |
| `<CARRIER_MAC>` | `carrier_mac` in `/etc/garage-audio/audio-boot.json` | Step 7 |
| Carrier image, normally the id of the audio image you build in step 2 | `carrier_image` in `/etc/garage-audio/audio-boot.json` | Step 7 |

## 2. Build the three images

**[UNVERIFIED]** None of these builds was run for this page. CI builds all three. They need network access to pull base images and packages, and the repository
root as build context (`.dockerignore` already limits what is sent).

Order matters: the audio image is built **on top of** the dashboard image.

### 2a. Dashboard

This is the CI command (`.github/workflows/ci.yml`) with a different tag:

```sh
docker build --platform linux/amd64 -f Dockerfile.dashboard -t garage-audio-dashboard:local .
```

It starts from the official `python:3.13.16-slim-bookworm` image by digest, verifies and
unpacks the vendored CamillaDSP 4.1.3 binary and ALSA library from `vendor/dsp/`, installs
`requirements.lock` with `pip`, and copies `garage_audio/`, `profiles/` and `web/`. It runs
as `1000:1000`.

### 2b. Audio

`Dockerfile.audio` has `ARG BASE_IMAGE` with **no default**; its first comment says to
"reuse a reviewed Bookworm dashboard/DSP base by immutable digest, not latest". For a
local build the only immutable reference you have is the image id of what you just built:

```sh
dashboard_id=$(docker image inspect --format '{{.Id}}' garage-audio-dashboard:local)
docker build --platform linux/amd64 -f Dockerfile.audio \
  --build-arg BASE_IMAGE="$dashboard_id" -t garage-audio-audio:local .
```

(Passing an image id as `FROM` works with a local image in the classic builder and in
BuildKit's default `docker` driver; this exact invocation is inferred from the Dockerfile
and was not run. If your builder cannot resolve the id, pass the tag
`garage-audio-dashboard:local` instead.)

It installs `pipewire`, `pipewire-alsa`, `wireplumber`, `squeezelite` and `dbus` with
`apt-get` (no version pins), creates groups 1001 and 1003 and users 1001 and 1002, and
copies the `audio_*.py` modules, the PipeWire, ALSA and WirePlumber configuration and
`scripts/container-transport`. `Dockerfile.audio` calls itself a "separate unqualified
fresh dependency recipe" in `docs/audio-boot.md`: the author's running image was built
from a cached parent instead ([porting](porting.md#cached-dockerfiles-are-maintainer-only)).
So a fresh build may contain different package versions from the ones the author runs.

### 2c. Patched Music Assistant

```sh
docker build --platform linux/amd64 -f Dockerfile.ma -t garage-audio-ma:local .
```

It starts from `ghcr.io/music-assistant/server:2.10.5` by digest, verifies the sha256 of
`vendor/ma-volume/manifest.json` and of `scripts/apply-ma-volume-patch.py`, and applies
`vendor/ma-volume/spotify-authoritative.patch` to the installed Music Assistant package.
The image's own labels say `garage.ma.upstream.pending-release="true"` and
`garage.ma.runtime-qualified="false"`.

The patched image is required, not optional: the policy-admission script refuses to
continue unless the Spotify Connect provider offers `volume_mode`
`spotify_authoritative` (`scripts/audio-lifecycle-policy.py`).

### 2d. Record the image ids

```sh
for t in garage-audio-dashboard:local garage-audio-audio:local garage-audio-ma:local; do
  printf '%s %s\n' "$t" "$(docker image inspect --format '{{.Id}}' "$t")"
done
```

You need these three `sha256:...` ids in step 7. The audio image id is also the usual choice
for `carrier_image` there ([porting](porting.md#carrier-image)).

## 3. State directories and environment

**[UNVERIFIED]**

```sh
sudo install -d -o 1000 -g 1000 -m 0750 \
  /srv/garage-audio/state/ma /srv/garage-audio/state/music \
  /srv/garage-audio/state/dashboard/data
sudo install -d -o 1000 -g 1000 -m 0700 /srv/garage-audio/state/dashboard/auth
```

The modes are a suggestion; the repository specifies only that uid 1000 owns these
directories and that the token file is private.

**Dashboard token.** The dashboard refuses to start without the file named by
`GARAGE_APP_TOKEN_FILE` (`/auth/dashboard-token` in the container): a regular file, not a
symlink, owned by the server's uid, with no group or world permission bits, holding 24 to
4096 ASCII characters. The only code that creates it is the author's release tool
(`scripts/dashboard-stage --deploy`, with `secrets.token_urlsafe(32)`). By hand:

```sh
sudo -u '#1000' sh -c 'umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(32))" \
  > /srv/garage-audio/state/dashboard/auth/dashboard-token'
```

**Environment file.** Start from [`.env.example`](../../.env.example). For the owner-managed
stack the file is not `.env` in a checkout but a frozen file (step 7). It must define at
least:

| Variable | Value |
|---|---|
| `GARAGE_MA_STATE_DIR`, `GARAGE_MUSIC_DIR`, `GARAGE_DASHBOARD_DATA_DIR`, `GARAGE_DASHBOARD_AUTH_DIR` | The directories above |
| `GARAGE_LAN_IP` | `192.0.2.10`: the **host's** address, where port 8098 is published |
| `GARAGE_APP_AUTHORITIES` | `127.0.0.1:8098,localhost:8098,192.0.2.10:8098` |
| `GARAGE_TRUSTED_LAN_AUTHORITY` | `192.0.2.10:8098`, or empty to require the token on the LAN too. Must be an RFC 1918 address |
| `DASHBOARD_IMAGE`, `AUDIO_IMAGE`, `MA_PATCHED_IMAGE` | The three image ids from step 2d |
| `GARAGE_CONNECT_PROVIDER` | The identity of the existing Spotify Connect provider instance in Music Assistant. The expected form is not documented; `scripts/audio-lifecycle-policy.py` uses the instance id `spotify_connect` |
| `GARAGE_MA_TOKEN_FILE` | Host path of a private file holding a Music Assistant token for the observer (step 4) |

Do not set the `GARAGE_AUDIO_*` variables or `GARAGE_SOLOIST_RUNTIME`: the owner writes
them into `generation.env` for every generation (`audio_boot.Boot.create`).

## 4. Music Assistant, Spotify Connect and tokens

**There is no supported fresh-host path for this step.** The owner assumes an *existing*
Music Assistant state directory ("existing retained MA data only" is the literal error
message) in which all of the following are already true:

1. Music Assistant has been onboarded.
2. A Squeezelite player with the id `02:00:00:00:21:01` is known to it.
3. The Spotify Connect plugin is configured, logged in, and bound to exactly that player
   (`connected_players == ['02:00:00:00:21:01']`).
4. A Music Assistant access token exists in a file the dashboard container can read at
   `/auth-ma/token` (the policy script reads it there) and another the observer reads at
   `/run/ma-reference/token` (mounted from `GARAGE_MA_TOKEN_FILE`).
5. The Soloist receiver binary that the Spotify Connect plugin runs is present, and you
   know its sha256.

What the repository offers for each, and what is missing:

* **Onboarding.** In the owner-managed topology Music Assistant's web UI is not reachable
  from the LAN (the carrier's firewall drops TCP 8095 from the LAN interface). The base
  `compose.yaml` alone runs stock Music Assistant 2.10.5 with host networking, which is
  how the state on the reference host appears to have been created before the move to the
  Docker stack. That is an inference from `compose.yaml` and `docs/docker-install.md`
  ("Preserve ... accounts/queues"), not a documented step. **[UNVERIFIED]** A plausible
  route is to run the patched image with host networking once, onboard it in a browser,
  configure Spotify Connect, stop it, and then hand the state directory to the owner.
  Nobody has confirmed this works, and the player from point 2 only exists while a
  Squeezelite with that id is connected.
* **Tokens.** The only mechanism in the repository that creates the two token files is the
  dashboard's enrollment flow ([ma-enrollment.md](../ma-enrollment.md),
  [ma-enrollment-deploy.md](../ma-enrollment-deploy.md)): a root helper
  (`garage_audio.ma_enrollment_installer`) writes them under the enrollment root's `app`
  and `observer` directories after a person enrols through the dashboard. It depends on a
  root-built admission file and on Music Assistant being reachable. **There is no
  standalone token generator.** Creating a long-lived token in Music Assistant's own UI
  and writing it to those files by hand is the obvious workaround; it is not described
  anywhere in the repository and was not tested.
* **Where `/auth-ma` comes from.** Only `compose.dashboard-enrollment.yaml` mounts
  `/auth-ma` into the dashboard. `docs/audio-boot.md` gives the overlay order as "base,
  dashboard, audio, audio-network, hardware, audio-boot" and does not list the enrollment
  overlay. Without that mount the policy script cannot read its token. Which overlay list
  the reference host really uses is **not known**; see [known gaps](#known-gaps).
* **Soloist.** The binary is not in this repository and its origin, version and license
  are not documented. `scripts/prepare-spotify-connect.py` reads it from
  `<GARAGE_MA_STATE_DIR>/soloist/soloist`. The boot configuration needs the sha256 of the
  executable that is actually running (`audio_receiver.ReceiverEndpoint` hashes the
  process's executable and compares). Once Music Assistant has placed it:

  ```sh
  sudo sha256sum /srv/garage-audio/state/ma/soloist/soloist
  ```

  **[UNVERIFIED]** that this file is the executable the plugin runs on a fresh
  Music Assistant state.

## 5. Device bootstrap

`scripts/bootstrap-container-audio.py` writes the device policy for your DAC and makes its playback
and control nodes belong to `1002:1003` mode 0600, permanently. Run it from the repository root.
**[UNVERIFIED]** on any host but the author's.

Work in three steps: **inspect, check, apply.** Only the last one changes anything. How to choose a
profile, outputs and layout is in [hardware profiles](../hardware-profiles.md#set-up-your-dac).

### 5a. Inspect

```sh
python3 scripts/bootstrap-container-audio.py --inspect
```

It needs no root and lists every attached USB sound card: ids, serial, USB port, playback modes and
the matching [built-in profile](../hardware-profiles.md#built-in-profiles). What it finds is never
used by itself; you pass the values in the next step.

### 5b. Check

Without `--apply` the script only compares your description with the connected device. No root is
needed. Any DAC, here a stereo one:

```sh
python3 scripts/bootstrap-container-audio.py --serial <SERIAL> \
  --vendor <VID> --product <PID> --card-id <CARD> \
  --channels 2 --format S32_LE --rate 48000 --outputs 1,2
```

A UMC1820 needs only its serial, and gets a version 1 policy with outputs 3 and 4:

```sh
python3 scripts/bootstrap-container-audio.py --serial <SERIAL>
```

| Option | Use |
|---|---|
| `--serial <SERIAL>` | Identifies your unit; checked by `validate_serial` |
| `--usb-port 1-2.3` | Instead of `--serial`, for a DAC without a usable one. [Know the risk](../hardware-profiles.md#serial-number-or-usb-port) |
| `--policy PATH` | Instead of `--serial`: takes the identity from an existing root-owned policy. A version 2 policy is used as it is. For a version 1 policy, pass `--sub-output` again if you have the sub, or the outputs become 3 and 4 |
| `--profile <ID>` | Chooses a profile. Otherwise the best match supplies what you leave out |
| `--outputs` | `left,right`, `left,right,sub`, or four outputs in the order of the layout |
| `--layout 2.2` or `--layout bi-amp` | Required with four outputs. **The order matters:** a wrong one can send bass to a tweeter. [Order of the outputs](../hardware-profiles.md#3-write-the-policy) |
| `--sub-output` | Instead of `--outputs`: the profile's subwoofer outputs (UMC1820: OUT5) |

For four outputs on a UMC1820, name the profile too:
`--profile behringer-umc1820 --outputs 3,4,5,6 --layout 2.2`.

Success prints a JSON object with `"inspect_only": true`, the identity, and the PCM and control
node paths. Common errors:

| Message | Meaning |
|---|---|
| `no playback alternate setting offers ...` | Channels, format and rate must equal one mode of the DAC. The message lists the modes |
| `USB identity/capabilities changed; no remap or fallback` | The connected device is not the one you described |
| `configured audio device not present` | No attached USB sound card fits the description. Check power and cable, and compare with `--inspect` |
| `ambiguous audio device` | Two attached DACs fit the description |
| `identity.serial: ...` | The serial is malformed or a placeholder |

### 5c. Apply

Repeat the command from 5b as root, with `--apply` and the release arguments:

```sh
sha=$(sha256sum /absolute/path/to/frozen-inventory.json | cut -d' ' -f1)
sudo python3 scripts/bootstrap-container-audio.py --apply \
  --frozen-inventory /absolute/path/to/frozen-inventory.json \
  --candidate-sha256 "$sha" \
  --receipt /root/garage-audio-receipts/device-bootstrap-1 \
  --serial <SERIAL>          # and every other option you used in 5b
```

With a sub, the first Play already uses the `powered-sub-2.1` graph (80 Hz LR4
crossover); read [step 10d](#10d-channel-map-and-the-sub) before you choose it. With `bi-amp`, Play is
refused until you apply a configuration with a tweeter high-pass
([audio configuration](../audio-configuration.md#role-based-topologies)).

What the flags mean, from the code:

* `--frozen-inventory` and `--candidate-sha256`: the script only checks that the file's
  sha256 equals the digest you pass. It is meant to be the inventory of the release you
  reviewed, so that the receipt records what you applied; the script does not parse it.
* `--receipt`: a directory that must **not** exist yet. The script creates it with mode
  0700 and stores the previous host files and node metadata there for rollback.

What `--apply` does, in order: refuses if any process has the nodes open (`fuser`); creates
`/var/lib/garage-audio/device-lock/owner.lock` owned `1002:1003` mode 0600; changes the
two nodes' owner and mode; writes `/etc/sysusers.d/garage-audio.conf` and runs
`systemd-sysusers` to create `garage-dac` (uid 1002); writes
`/etc/udev/rules.d/99-garage-audio-docker.rules` and
`/etc/garage-audio/docker-device.json` (mode 0444); reloads udev rules. On failure it
restores the nodes' previous owner and mode.

Things to know:

* **The audio service must be stopped to change the wiring.** While `garage-audio-network.service`
  runs, or if that cannot be ruled out, the script refuses to change the outputs, layout, format or
  device, and writes nothing. Follow
  [changing the speaker layout](../hardware-profiles.md#changing-the-speaker-layout).
* **A desktop sound server will block it.** If PipeWire or PulseAudio on the host has the
  interface open, the `fuser` check fails with
  `DAC/control owner exists or owner scan unavailable; no cutover`. The stack expects to
  be the only user of this interface.
* It also rewrites `/etc/udev/rules.d/99-garage-audio-dac.rules` if that file exists with
  the native generation's two known rules, and refuses on anything else in that file.
* The script reloads the rules but does not trigger them; it sets the current nodes
  directly. Replug the interface or reboot once, then confirm with `ls -ln /dev/snd/`.
* The file's own docstring says `--apply` "must be run only after release gates and
  stopping old owners". On a fresh host there are no old owners.

## 6. Install the network helper

**[UNVERIFIED].** The installer is:

```sh
sudo python3 scripts/install-audio-network.py /opt/garage-audio/releases/<release> <sha256-of-config/audio-boot-inputs.json>
```

It verifies the manifest and every file it lists, checks for the six host commands, then
copies `audio_boot.py`, `audio_receiver.py`, `audio_network.py`, `audio_device.py`,
`audio_recovery.py`, `hardware_profile.py` and `host_config.py` (into
`/usr/local/libexec/garage-audio-network/garage_audio/`), `scripts/network-entry.py`,
`scripts/bootstrap-audio-network.py` (as `dhcp-hook`, mode 0755) and the unit file (to
`/etc/systemd/system/garage-audio-network.service`), and runs `systemctl daemon-reload`.
It does not start or enable anything, and it refuses if any target already exists.

The manifest in the repository matches the tree (CI runs
`scripts/gen-audio-boot-inputs.py --check`). If you edited a listed file in step 1,
regenerate it with `--write` and pass the new sha256. The one file you need from this
step in any case is the DHCP hook at
`/usr/local/libexec/garage-audio-network/dhcp-hook`, executable and root-owned, because
the boot configuration pins its path and sha256.

Still open: the guard is started as `python -m garage_audio.audio_network` without any
`sys.path` setup, so whether it finds the package depends on the unit's working directory
or `PYTHONPATH`; see [step 8](#8-owner-unit-and-drop-ins) and
[known gaps](#known-gaps).

## 7. Frozen inputs and boot configuration

**[UNVERIFIED]**

The owner does not read Compose files from a checkout. It reads a list of files named in
`/etc/garage-audio/audio-boot.json`, each with a sha256, and refuses any file that is not
root-owned or that sits in a directory that is group or world writable, all the way up to
`/` (`audio_boot.frozen_file`).

Create an immutable release directory and copy the inputs into it:

```sh
sudo install -d -o root -g root -m 0755 /opt/garage-audio/releases/<release>
sudo install -o root -g root -m 0644 compose.yaml compose.dashboard.yaml compose.audio.yaml \
  compose.audio-network.yaml compose.audio-hardware.yaml compose.audio-boot.yaml \
  /opt/garage-audio/releases/<release>/
sudo install -o root -g root -m 0600 /absolute/path/to/your/deployment.env \
  /opt/garage-audio/releases/<release>/deployment.env
sha256sum /opt/garage-audio/releases/<release>/* /usr/local/libexec/garage-audio-network/dhcp-hook
```

The overlay order comes from [audio-boot.md](../audio-boot.md): base, dashboard, audio,
audio-network, hardware, audio-boot. Whether the enrollment overlay belongs in the list is
the open point from step 4.

Write the boot configuration from the annotated example,
[`config/audio-boot.example.json`](../../config/audio-boot.example.json):

```sh
sudo install -d -o root -g root -m 0755 /etc/garage-audio
sudo install -o root -g root -m 0600 config/audio-boot.example.json /etc/garage-audio/audio-boot.json
sudoedit /etc/garage-audio/audio-boot.json
```

Rules the code enforces (`audio_boot.load_config`):

* The file is a root-owned regular file with no group or world permission bits.
* It is strict JSON (duplicate keys and `NaN` refused) with **exactly** the eleven keys
  `project`, `compose`, `environment`, `images`, `hook`, `receiver_binary_sha256`,
  `ma_settings`, `install_root`, `parent_interface`, `carrier_mac`, `carrier_image`, plus
  up to three optional ones: `ma_enrollment`, `carrier_network` and `notify_hook`. The example
  file sets all three to their defaults. It contains no comment keys for this reason: a
  missing or unknown key is rejected, and the error lists the key names.
* `project` is `garage-audio-next`.
* `compose` is a list of `{"path", "sha256"}` in overlay order; `environment` and `hook`
  are single `{"path", "sha256"}` objects. Paths are absolute.
* `images` has exactly the roles `audio-device`, `audio-transport`, `music-assistant`,
  `audio-observer`, `dashboard`, each a local `sha256:` image id. Use the audio image id
  for the three audio roles.
* `install_root`, `parent_interface`, `carrier_mac` and `carrier_image` pass the validators
  in `garage_audio/host_config.py` ([porting](porting.md) lists formats and messages).
* `carrier_image` is a local image id or `<repository>@sha256:<digest>`, never a tag, and
  the image must already be on the host: the owner does not pull it. The audio image id is
  the usual choice.
* `ma_enrollment` is `"disabled"` (the default) or `"enabled"`. Leave it disabled unless
  you have installed the enrollment units ([step 8](#8-owner-unit-and-drop-ins)).
* `carrier_network` is `{"mode": "dhcp"}` with an optional `hostname` (one label of 1 to 63
  characters `a-z`, `0-9` and `-`, no `-` at either end), or
  `{"mode": "static", "address": "a.b.c.d/nn"}` with an optional `gateway`. A static address
  is RFC1918 private with a prefix length of 16 to 30 and is not the network or broadcast
  address; the gateway is another host address in the same subnet. The default is DHCP with
  the hostname `garage-audio`. See [porting](porting.md#carrier-address-carrier_network).
* `notify_hook` is `"disabled"` (the default) or an object with exactly `path` (absolute) and
  `sha256` (64 lowercase hexadecimal characters). See
  [notification hook](../audio-recovery.md#notification-hook-optional).
* `ma_settings` equals `install_root` + `/state/ma/settings.json`.
* `receiver_binary_sha256` is 64 lowercase hexadecimal characters.

The image variables in `deployment.env` must be the same ids as in `images`, or creation
fails with `role image/restart differs from frozen plan`.

Check the per-install values and the device policy before going further. This is
read-only and prints no values:

```sh
sudo python3 scripts/check-host-config --installed \
  --boot-config /etc/garage-audio/audio-boot.json \
  --device-policy /etc/garage-audio/docker-device.json \
  --env /opt/garage-audio/releases/<release>/deployment.env
```

You can check the Compose side without starting anything, as long as you supply stand-in
values for the per-generation variables. This is a syntax and interpolation check only
**[UNVERIFIED]**:

```sh
cd /opt/garage-audio/releases/<release>
sudo env GARAGE_AUDIO_CARRIER_ID=x GARAGE_AUDIO_NETWORK_GENERATION=x \
  GARAGE_AUDIO_NETWORK_AUTHORITY_DIR=/tmp GARAGE_AUDIO_LAN_LEASE=192.0.2.20 \
  GARAGE_AUDIO_MANAGEMENT_NETWORK=x GARAGE_SOLOIST_RUNTIME=/network/receiver \
  GARAGE_AUDIO_PCM_NODE=/dev/null GARAGE_AUDIO_CONTROL_NODE=/dev/null \
  docker compose --project-name garage-audio-next --env-file deployment.env \
  -f compose.yaml -f compose.dashboard.yaml -f compose.audio.yaml \
  -f compose.audio-network.yaml -f compose.audio-hardware.yaml -f compose.audio-boot.yaml \
  config --quiet
```

Never run `docker compose up` with these files. `compose.audio-network.yaml` and
`compose.audio-boot.yaml` say so in their first lines.

## 8. Owner unit and drop-ins

The repository ships:

| File | Install as | Purpose |
|---|---|---|
| `config/system/garage-audio-network.service` | `/etc/systemd/system/garage-audio-network.service` (the installer in step 6 does this) | Base unit. `ExecStart` runs `network-entry.py`, which calls `garage_audio.audio_boot.main`: one generation, **no** bounded recovery |
| `config/system/garage-audio-network.service.d-recovery.conf` | `/etc/systemd/system/garage-audio-network.service.d/recovery.conf`, root, 0644 | Replaces `ExecStart` with `/usr/bin/python3 -B /opt/garage-audio/releases/<release>/audio-lifecycle.py`, the supervisor with bounded recovery. Sets `RestartForceExitStatus=75`, `RestartSec=60`, `StartLimitBurst=4`, `StartLimitIntervalSec=1800`, `TimeoutStopSec=90`. Edit `<release>` |
| `config/system/garage-audio-network.service.d-resource-protection.conf.example` | Optional: `.../garage-audio-network.service.d/10-resource-protection.conf` | Example memory, OOM-killer, CPU and I/O protection for the owner and its guard (`MemoryMin`, `MemorySwapMax=0`, `OOMScoreAdjust=-900`, `ManagedOOMPreference=avoid`, weights). Sizing values are placeholders. It does **not** cover the containers: they run in Docker's own scopes and do not inherit the daemon's OOM score either; they are created with `oom_score_adj` -800 by the Compose overlays and the carrier's `docker create`, effective at the next owner start after a redeploy. See [audio-recovery](../audio-recovery.md#resource-protection-and-its-limits) |
| `config/system/needrestart-garage-audio.conf` | `/etc/needrestart/conf.d/90-garage-audio.conf`, root, 0644 | Stops `needrestart` from restarting the owner after upgrades |
| `config/system/garage-ma-enrollment-admission.service` | Optional: `/etc/systemd/system/garage-ma-enrollment-admission.service`, root, 0644, with `@BOOTSTRAP@` replaced | Admits the current generation's dashboard to Music Assistant enrollment. Only used with `"ma_enrollment": "enabled"`; see below |

Everything the recovery, troubleshooting and ops MCP documentation describes is the
**drop-in** path (`audio-lifecycle.py`).

**The release directory layout is not documented.** What the code requires:

* `audio-lifecycle-policy.py` must sit **beside** `audio-lifecycle.py`
  (`ROOT=pathlib.Path(__file__).parent` in `scripts/audio-lifecycle.py`).
* `audio-lifecycle.py` imports `garage_audio.audio_boot`, `audio_network`,
  `audio_receiver` and `audio_recovery` (and, through `audio_boot`, `audio_device` and
  `host_config`; `audio_device` in turn imports `hardware_profile`, which needs only
  `host_config`). The built-in profiles in `config/hardware-profiles/` are not read at
  runtime, so they are not needed here. The
  shipped drop-in sets neither `WorkingDirectory` nor `PYTHONPATH`, while
  `docs/audio-recovery.md` says to "Retain WorkingDirectory/PYTHONPATH", which implies the
  unit on the reference host has settings the shipped files do not.
* Python puts the script's own directory first on `sys.path`. So placing a `garage_audio/`
  package directory containing `__init__.py` and those seven modules next to
  `audio-lifecycle.py` in the release directory should satisfy the imports without any
  `PYTHONPATH`. **[UNVERIFIED]** This is an inference, not the reference layout. It does
  not cover the guard, which the owner starts as a separate
  `python -m garage_audio.audio_network` process: `-m` resolves against the working
  directory and `PYTHONPATH`, not the script's directory.

A layout consistent with all of the above:

```text
/opt/garage-audio/releases/<release>/        root-owned, 0755, nothing group/world writable
  audio-lifecycle.py                         from scripts/
  audio-lifecycle-policy.py                  from scripts/
  garage_audio/__init__.py  audio_boot.py  audio_network.py  audio_receiver.py
               audio_recovery.py  audio_device.py  hardware_profile.py  host_config.py
  compose*.yaml  deployment.env              the frozen inputs from step 7
```

**Restart policy.** The base unit has `Restart=no` and the drop-in keeps it, so systemd
retries only exit status 75 (`RestartForceExitStatus=75`). Every other failure stays stopped
until you start the owner. Do not add a restart policy. See
[troubleshooting](../guides/troubleshooting.md#dns-and-transient-network-errors-at-startup).
This reading of the two files was not tested against systemd.

**The enrollment admission unit (optional).** Skip this unless you use the dashboard's Music
Assistant enrollment. Only when the boot configuration has `"ma_enrollment": "enabled"` does
`audio-lifecycle.py`, once per generation, write
`/etc/garage-audio/ma-enrollment/network-endpoint.json` and start
`garage-ma-enrollment-admission.service`. **[UNVERIFIED]** To use it:

1. Run `scripts/install-ma-enrollment.py` (root; arguments `--release`, `--inventory`,
   `--expected-digest`). It creates `/etc/garage-audio/ma-enrollment` and installs
   `garage-ma-enrollment.service` and a `tmpfiles.d` entry, but **not** the admission unit.
   The inventory and the source map from step 3 are described in
   [ma-enrollment-deploy.md](../ma-enrollment-deploy.md).
2. Install `config/system/garage-ma-enrollment-admission.service` as
   `/etc/systemd/system/garage-ma-enrollment-admission.service` (root, 0644) with
   `@BOOTSTRAP@` replaced by the `WorkingDirectory` of the installed
   `garage-ma-enrollment.service`. Do not enable it: it has no `[Install]` section.
3. Put the full app source map at `/etc/garage-audio/ma-enrollment/source-manifest.json`
   (root, 0600). The unit fails to start without it.

If enrollment is enabled but systemd has no usable unit (missing, or `@BOOTSTRAP@` left in),
the owner stops with exit status 1 before it creates a container, and does not retry.

Reload after installing unit files: `sudo systemctl daemon-reload`.

## 9. First start

**Starting the owner is hardware mode. It can make sound.** A retained Spotify session can
resume on its own, and the worker unmutes to its fixed ceiling once a play ticket
qualifies. Before the first start: amplifier off or volume at minimum, or speakers
disconnected. Read "Startup sound risk" in [audio-recovery.md](../audio-recovery.md).

```sh
sudo systemctl start garage-audio-network.service
systemctl status garage-audio-network.service --no-pager
sudo PYTHONPATH=/opt/garage-audio/releases/<release> python3 -B -m garage_audio.audio_recovery status
docker ps --filter label=garage.audio.generation
```

What a good start looks like, from the code: state `ready`; receipts `lease.json`,
`boot-inputs.json`, `hardware-preadmission.json`, `boot-ready.json`,
`receiver-listener.json` and `pairing-listeners.json` (with a non-empty `ports` list) in
the newest `/var/lib/garage-audio-network/generation-*` directory; the dashboard answering
on `http://192.0.2.10:8098`.

Do **not** `systemctl enable` the unit until you have decided to accept the startup sound
risk at every boot; the drop-in's `[Install]` comment says exactly that.

When it does not work, which is the expected outcome of a first attempt:
[troubleshooting](../guides/troubleshooting.md). To stop:
`sudo systemctl stop garage-audio-network.service`. Rollback of a failed cutover on the
reference host is described in [docker-rollback.md](../docker-rollback.md), which is
itself headed "procedure not yet release-verified".

## 10. Agent tuning (optional)

**[UNVERIFIED]** Nothing in this step has been run on real hardware. Skip it if you only
want to listen; the stack plays music as before.

> **Without a tuning policy file, connected agents can change the DSP and play measurement
> signals directly**, inside the fixed limits. To forbid that, install the policy of step 10b
> with `hardware_apply` and `measurement` set to `false`. The approval steps below apply only
> when the ops server has `require_approval: true`.

This step lets an agent, through the ops MCP server, play measurement sweeps and apply a
cut-only correction. The device worker enforces it from two root-owned places, which it
mounts read-only (`compose.audio-hardware.yaml`):

| Host path | Owner and mode | What it is |
|---|---|---|
| `/etc/garage-audio/tuning/tuning.json` | root:root 0644, directory root:root 0755 | The tuning policy: switches, caps and protection |
| `/var/lib/garage-audio/approvals/` | root:root 0755, files 0644 | Human approval records. Not secrets |

Do every part with the amplifier at minimum and playback paused. Background:
[ops MCP](../ops-mcp.md), [audio configuration](../audio-configuration.md#hardware-apply).

### 10a. Images and frozen inputs

The worker modules for tuning are in the audio image, and `compose.audio-hardware.yaml`
carries the two mounts. If you built the images and froze the inputs from this release
in steps 2 and 7, there is nothing more to do. If you are updating an older install,
follow
[host configuration migration](host-config-migration.md#agent-tuning-what-an-existing-host-needs).

### 10b. Tuning policy

```sh
sudo install -d -o root -g root -m 0755 /etc/garage-audio/tuning
sudo install -o root -g root -m 0644 config/audio-tuning.example.json /etc/garage-audio/tuning/tuning.json
sudoedit /etc/garage-audio/tuning/tuning.json
sudo python3 scripts/check-host-config --tuning /etc/garage-audio/tuning/tuning.json
```

Create the directory even if you leave tuning off, so that Docker does not have to
create the mount source itself. Keys to decide:

| Key | Example default | Meaning |
|---|---|---|
| `hardware_apply` | `false` | `false` refuses every DSP change on hardware. `true` allows direct changes, and approved proposals with `require_approval` |
| `measurement` | `false` | `false` refuses measurement signals and speaker identification. `true` allows them, with an approval record only under `require_approval` |
| `confirm_seconds` | `900` | Trial length. An applied configuration that is not confirmed in this time is reverted |
| `measurement_max_dbfs` | `-18.0` | Upper limit for any measurement level. The worker's own hard cap is −12 dBFS |
| `protection.limiter_db` | `-1.0` | Level of the final limiter on every routed output. It is a clipper, not a look-ahead limiter |
| `protection.soft_clip` | `false` | Soft instead of hard clamp |
| `protection.mains_highpass_hz` | `null` | Protective high-pass for the mains. Leave `null` until you know your speakers' tuning |
| `protection.sub_highpass_hz` | `20.0` | Subsonic high-pass for the sub |
| `protection.tweeter_highpass_hz` | not set (800) | Optional. Raises the lowest tweeter high-pass a `bi-amp` configuration may use, up to 8000 |

Without a file, agents may change the DSP and measure directly, and the default protection applies;
only the older operations that need an approval record are refused. A file that
exists but is unusable (wrong owner, writable by group or others, bad JSON, unknown key,
value out of range) **refuses playback** with reason `tuning_policy_invalid`, so run the
check after every edit. The worker reads the policy when it needs it; whether an edit
needs a restart of the owner was not tested. Restart it if in doubt.

### 10c. Approvals directory and the agent's account

`scripts/approve-audio-change` creates `/var/lib/garage-audio/approvals` (root:root 0755)
on first use. To have the mount source in place before the first start:

```sh
sudo install -d -o root -g root -m 0755 /var/lib/garage-audio/approvals
```

The command refuses to run unless it is root **and** the script, the library it imports
and every directory above them are root-owned and not writable by group or others. Run it
from a root-owned release copy, never from a checkout the agent's account can edit. For
the layout in step 8, add to the release directory:

```text
/opt/garage-audio/releases/<release>/
  scripts/approve-audio-change
  garage_audio/__init__.py  host_config.py  audio_tuning.py
```

and run `sudo /opt/garage-audio/releases/<release>/scripts/approve-audio-change list`
once to see that it accepts its location.

> **Warning: approval is only independent if the agent cannot become root.** The account
> that runs the ops MCP server and the agent (`<ops-user>`) must not be root, must have no
> `sudo` rights (with or without a password it can supply), and must **not be in the
> `docker` group**: Docker socket access is root-equivalent. It must also have no write
> access to `/etc/garage-audio/tuning`, the approvals directory or the release copy. If
> any of these is not true, the agent can write its own approval and the human step
> protects nothing. Check with `id <ops-user>` and `sudo -l -U <ops-user>`.

A consequence: the ops tool `get_containers` needs the Docker socket, so leave it
unavailable on a host where you rely on approval.

### 10d. Channel map and the sub

The layout follows the root-owned device policy, not a proposal. To add a powered sub, stop the
service and repeat [step 5](#5-device-bootstrap) with `--sub-output`, or with three `--outputs`
(UMC1820: output 5, so `outputs` becomes `[3, 4, 5]`). Two subs or a bi-amped pair need four
`--outputs` and a `--layout`. With one sub, the default layout becomes `powered-sub-2.1` with an 80 Hz
LR4 crossover, and the next Play uses it.

Before the first Play with a sub:

* sub gain at minimum;
* the sub's own low-pass at maximum or bypassed;
* phase at 0;
* auto-standby off, if it has one.

If a saved accepted configuration with the stereo layout exists, it no longer matches the
policy. The worker sets the file aside at start and uses the 2.1 default, without the old
correction and at −6 dB headroom, so turn the amplifier down first. See
[Powered sub on OUT5](../audio-configuration.md#powered-sub-on-out5).

### 10e. Ops server configuration

In your private copy of [`config/ops-mcp.example.json`](../../config/ops-mcp.example.json)
(all keys: [ops-mcp.md](../ops-mcp.md#configuration)):

| Key | Value |
|---|---|
| `worker.url` | The dashboard on host loopback, `http://127.0.0.1:8098`. This switches on worker mode |
| `worker.token_file` | A file holding the dashboard automation token (the token from step 3, in a separate copy), owned by `<ops-user>`, mode 0600. Do not put the token in the configuration, in client settings or in chat |
| `allow_write`, `allow_measure` | `true` |
| `camilladsp.channels` | 0-based output indexes. For policy outputs 3, 4 and 5: `{"left": 2, "right": 3, "sub": 4}` |
| `measurement.record_argv` | The recorder for your microphone. Templates are in the example file |
| `measurement.mic`, `measurement.capture_channels`, `measurement.mic_channel` | Your microphone: kind, channel count the recorder writes, and the 0-based channel the mic is on |
| `measurement.calibration.import_dir` | The only directory calibration files may be imported from |

`measurement.play_argv` is unused in worker mode: the worker plays the signal. Whether
the ops account can reach the dashboard on loopback with that token on your host is
inferred from `compose.dashboard.yaml`, not tested.

**Microphone access.** `<ops-user>` needs read access to the microphone's ALSA capture
node (usually membership of the `audio` group). Do not change the ownership or mode of
the DAC's playback or control nodes; step 5 set them for the worker. For a USB
calibrated mic, install both calibration files (0° and 90°) as described in
[measurement](../ops-mcp-measurement.md#umik-style-workflow-usb-calibrated-mic).

A unit file to start from is `config/system/garage-audio-ops-mcp.service.example`.

### 10f. Each tuning session

This part applies **only with `require_approval: true`**. Without it there is nothing to run: changes apply
directly and stay until they are reverted.

A person does this in a host shell, not the agent:

```sh
cd /opt/garage-audio/releases/<release>
sudo scripts/approve-audio-change measure --minutes 30 --max-dbfs -18
# for each correction, with the id shown on the dashboard Tuning panel:
sudo scripts/approve-audio-change apply <proposal id>
sudo scripts/approve-audio-change list      # what is valid now
sudo scripts/approve-audio-change revoke    # delete every record
```

* A `measure` record lasts at most 30 minutes; an `apply` record is for one proposal,
  one use, at most 15 minutes.
* Compare the proposal id with the dashboard's **Tuning** panel, not with what the agent
  reports. The web UI has no approve button.
* An applied correction is a trial of `confirm_seconds`. Confirm it (dashboard or agent)
  to keep it; otherwise the worker reverts. Confirm is not an approval.
* Apply, revert and expiry stop playback. Press Play again.
* The 4-hour playback cap is unchanged.

Commission in the order given in
[measure, improve, verify](../guides/measure-improve-verify.md#commissioning-order-l1-to-l7).
Refusal codes are explained in
[troubleshooting](../guides/troubleshooting.md#tuning-approval-trial-and-measurement-refusals).

## Known gaps

Things that are broken, missing or unknown for a fresh host. Each is stated where it
applies above; this is the list in one place.

| # | Gap | Effect | Evidence |
|---|---|---|---|
| 1 | The whole procedure has never been run end to end on a second host, and no DAC other than the UMC1820 has been used on real hardware | Unknown unknowns | Project status |
| 2 | **Resolved.** The carrier image was compiled in; it is now `carrier_image` in the boot configuration | None. The image must exist locally | [porting](porting.md#carrier-image) |
| 3 | Release directory layout and how `garage_audio` becomes importable for `audio-lifecycle.py` and for the guard (`python -m garage_audio.audio_network`) | The shipped units may fail with `ModuleNotFoundError` | Neither unit sets `WorkingDirectory` or `PYTHONPATH`; docs mention one |
| 4 | **Resolved.** `garage-ma-enrollment-admission.service` is shipped, and the owner starts it only when `ma_enrollment` is `"enabled"` | With enrollment enabled, you must render and install it by hand ([step 8](#8-owner-unit-and-drop-ins)) | `config/system/`, `scripts/audio-lifecycle.py` |
| 5 | No token generator for the Music Assistant tokens; only the enrollment flow creates them | The policy script and the observer have nothing to authenticate with on a fresh host | `scripts/audio-lifecycle-policy.py`, `compose.audio-boot.yaml` |
| 6 | Which overlay mounts `/auth-ma` in the owner-managed stack | The policy script may not find its token | `compose.dashboard-enrollment.yaml` versus the order in `docs/audio-boot.md` |
| 7 | No documented way to onboard Music Assistant and Spotify Connect on a fresh state directory | Step 4 has no supported path | `audio_boot.py`: "existing retained MA data only" |
| 8 | Soloist binary: origin, version, license and how it gets into the state directory | `receiver_binary_sha256` cannot be chosen with confidence | Not in the repository |
| 9 | **Resolved by PR #9.** The base unit had `Restart=on-failure`; it now has `Restart=no` | None with the current files: only exit 75 is retried. A host with an older base unit must install the current one | The two unit files |
| 10 | `Dockerfile.audio` has unpinned `apt-get` installs. CI builds all three images but never starts the stack or opens an audio device | Builds may differ over time | `.github/workflows/ci.yml`, `Dockerfile.audio` |
| 11 | **Resolved.** Setting the carrier image no longer edits `audio_network.py` after the audio image is built | None | `carrier_image`, step 7 |
| 12 | No images are published | Everything is a local build | Compose files |
| 13 | Minimum Docker, Compose, distribution and kernel versions | Unknown | Not stated in the repository |
| 14 | No uninstall script. A manual [uninstall procedure](uninstall.md) exists | Manual cleanup, with steps that have not been run on a real host | [uninstall](uninstall.md) |
| 15 | Agent tuning (step 10) has only been exercised with fakes | The worker-run measurement signal, the approval records across the two mounts, the dead-man and the protection limiter are unproven on hardware | [ops-mcp.md](../ops-mcp.md#known-limits-and-open-risks) |
| 16 | The release layout in step 8 does not include `scripts/approve-audio-change` and its library | The approval command must be copied into a root-owned tree by hand (step 10c) | `scripts/approve-audio-change` |

Resolved since v0.1.0: the per-install values (USB serial, parent interface, carrier MAC,
carrier image, install root) are configuration rather than source edits; the enrollment
admission unit is shipped and optional; `config/audio-boot-inputs.json`
is generated by `scripts/gen-audio-boot-inputs.py` and checked in CI; the network helper
installer copies every module its entry points import. See
[host configuration migration](host-config-migration.md) and the
[changelog](../../CHANGELOG.md).

If you get further than this page does, the project would benefit from knowing exactly
where: see [CONTRIBUTING.md](../../CONTRIBUTING.md).
