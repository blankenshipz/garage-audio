# Porting the full stack to another host

Garage Audio v0.1.0 runs on one machine: the author's. This page lists **every remaining
value and assumption that binds the source tree to that machine**, where each lives, and
what you would change to run it elsewhere.

Read this first:

* **Nobody has done this port.** Everything below is derived from reading the code. No
  step was executed on a second host, and nothing was run on audio hardware.
* **Most of these are code edits, not configuration.** Several are deliberate safety pins.
  Changing one means you are running your own fork, and you take over the reasoning that
  the pin encoded.
* **Search by symbol name, not by line number.** Line numbers move.
* This page does not print the author's own values (USB serial, MAC address, interface
  name, home directory). It tells you which constant to read.

Placeholders used here: `192.0.2.10` (your host's LAN address), `<user>` (an account
name), `<audio-host>`, `/srv/garage-audio` (your install root), `<SERIAL>` (your
interface's USB serial number).

Related pages: [install procedure](install.md), [architecture](../design/architecture.md),
[troubleshooting](../guides/troubleshooting.md).

## Summary

| # | What | Where | Kind of change |
|---|---|---|---|
| 1 | [Install root and Music Assistant paths](#install-root-and-music-assistant-paths) | `garage_audio/audio_boot.py`, `ma_enrollment_installer.py`, `ma_reference.py`, `speaker_controller.py`, `scripts/install-ma-enrollment.py`, `config/system/garage-ma-enrollment.service` | Code edit (four independent places) |
| 2 | [Hardware identity pin](#hardware-identity-pin) | `garage_audio/audio_device.py`, `/etc/garage-audio/docker-device.json`, `config/audio-device-policy.json` | Code edit; safety pin |
| 3 | [Network: parent interface, carrier MAC, carrier image](#network-parent-interface-carrier-mac-carrier-image) | `garage_audio/audio_network.py` | Code edit |
| 4 | [Fixed uids and gids 1000 to 1003](#fixed-uids-and-gids-1000-to-1003) | Compose files, `Dockerfile.audio`, several modules | Host preparation; not parametrised |
| 5 | [Images: build and pin](#images-build-and-pin) | `Dockerfile.*`, `/etc/garage-audio/audio-boot.json` | Procedure |
| 6 | [amd64 only](#amd64-only) | `Dockerfile.dashboard`, `vendor/dsp/` | Not portable without new vendored binaries |
| 7 | [The stale input manifest](#the-stale-input-manifest) | `config/audio-boot-inputs.json`, `scripts/install-audio-network.py` | Blocks the installer as shipped |
| 8 | [`.cached` Dockerfiles](#cached-dockerfiles-are-maintainer-only) | `Dockerfile.audio.cached`, `Dockerfile.dashboard.cached` | Do not use |
| 9 | [Other fixed values](#other-fixed-values) | various | Mostly leave alone |
| 10 | [Values that are already configuration](#values-that-are-already-configuration) | `.env`, environment | No code change |

A note that applies to items 1 to 3: `audio_boot.py`, `audio_device.py` and
`audio_network.py` are listed with their sha256 in `config/audio-boot-inputs.json`. Editing
them changes a pinned installer input. Since that manifest is already out of date (item 7),
you will have to regenerate it anyway.

## Install root and Music Assistant paths

The author's install root is a directory under the author's home directory. Four places
still contain it. They are independent of each other.

### 1a. `ma_settings` in the boot configuration (blocks the owner)

`garage_audio/audio_boot.py`, function `load_config`, contains:

```python
if config['ma_settings']!='<one absolute path>':raise PermissionError('existing retained MA data only')
```

The boot configuration is rejected unless its `ma_settings` value is exactly that path.
It is the path of Music Assistant's `settings.json` inside the state directory. Find it:

```sh
grep -n "ma_settings" garage_audio/audio_boot.py
```

**To port:** edit the string in that comparison to the absolute path of *your* Music
Assistant `settings.json`, for example `/srv/garage-audio/state/ma/settings.json`, and put
the same value in `/etc/garage-audio/audio-boot.json`. It should be the `settings.json`
inside the directory you set as `GARAGE_MA_STATE_DIR`.

What the path is used for: `Boot.network_settings` rewrites the `bind_ip` and `publish_ip`
of Music Assistant's `streams` and `webserver` sections to the carrier's current DHCP
address at every generation, after saving the previous bytes to
`retained-settings-before.json`. It refuses if any running container has that directory
mounted. The equality check exists so that this root-run rewrite can only ever touch one
known file. Keep that property: compare against one fixed path, do not accept arbitrary
paths from the configuration.

`docs/audio-boot.md` documents the same literal and is hash-pinned too.

### 1b. The enrollment root (blocks the enrollment helper and, through it, the owner)

Three files must agree:

| File | Symbol |
|---|---|
| `garage_audio/ma_enrollment_installer.py` | `ROOT` |
| `scripts/install-ma-enrollment.py` | the directory list in `main` (`.../state/ma-enrollment`, `/app`, `/observer`) |
| `config/system/garage-ma-enrollment.service` | `ReadWritePaths=` |

and `GARAGE_MA_ENROLLMENT_DIR` in `.env` must equal the same directory, because
`compose.dashboard-enrollment.yaml` binds `${GARAGE_MA_ENROLLMENT_DIR}/app` with
`create_host_path: false`.

**To port:** change all three to your path, for example
`/srv/garage-audio/state/ma-enrollment`. The root installer only substitutes `@BOOTSTRAP@`
in the unit; it does not template the state path, and the unit runs with
`ProtectSystem=strict`, so a mismatch fails closed rather than writing somewhere else.

Why this matters even if you do not want the enrollment UI: `scripts/audio-lifecycle.py`
writes `/etc/garage-audio/ma-enrollment/network-endpoint.json` and runs
`systemctl start garage-ma-enrollment-admission.service` with `check=True` in every
generation. See [install, known gaps](install.md#known-gaps).

### 1c. `ma_reference.py` (generation A only)

`garage_audio/ma_reference.py`, function `verify_description`, has an `expected`
dictionary with the Compose working directory, the Music Assistant data directory, the
container name `garage-audio-music-assistant-1` and the socket `/run/garage-speakers/ma`.
The comment says it is "NEVER read from IPC, container, environment or the service pin".
It belongs to the native generation's custom provider bridge. If you only run the Docker
stack you do not need it. If you do need it, edit `directory` and `data` there.

### 1d. `speaker_controller.py` (generation A only, display)

`garage_audio/speaker_controller.py`, `NativeChain.source_status`, reads Music Assistant's
`settings.json` from the same absolute path to show a configuration summary. It opens the
file read-only. Edit the `Path(...)` if you run the native generation.

### What is already configurable

The helper scripts no longer contain the path: `scripts/stage`, `scripts/dashboard-stage`
and `scripts/dashboard-status` take `GARAGE_REMOTE_ROOT`; `scripts/deploy-connect-muted.py`
and `scripts/freeze-connect-scoped.py` take `GARAGE_INSTALL_ROOT`;
`scripts/prepare-spotify-connect.py` takes `GARAGE_MA_STATE_DIR`. See `.env.example`.

## Hardware identity pin

**This is a deliberate safety pin, and changing it is a code edit.** The stack will open
exactly one physical USB audio interface: the author's own Behringer UMC1820, identified
by its serial number. The pin exists so that the worker can never open a different device
(a default sound card, another interface, a replaced unit) and send it full-scale audio.

### Where it is

`garage_audio/audio_device.py`:

| Symbol | Content |
|---|---|
| `IDENTITY` | USB `vendor` `1397`, `product` `0514`, `serial` (the author's unit), `alsa_card` `UMC1820`, `pcm` `0` |
| `CAPABILITIES` | 12 channels, format `S24_3LE`, 48000 Hz |
| `STEREO_OUTPUTS`, `SUB_OUTPUTS` | `[3, 4]` and `[3, 4, 5]` |
| `load_policy` | The policy file must be root-owned, not group or world writable, at most 4096 bytes, and **equal** to `{version: 1, identity: IDENTITY, capabilities: CAPABILITIES, device_uid: 1002, device_gid: 1003, outputs: ...}` with one of the two output lists |
| `inventory`, `validate_inventory` | The single ALSA card whose id is `UMC1820`; its nearest USB ancestor's vendor, product and serial; the playback descriptor; device nodes owned `1002:1003` mode 0600 |
| `hardware_graph` | Forces `hw:CARD=UMC1820,DEV=0`, 12 channels, `S24_3_LE` |

The policy file is therefore not a place to *configure* the device. It is a second copy
that must match the code exactly; anything else is rejected with
`exact reviewed UMC policy required`.

### The three copies of the identity

| Copy | Role |
|---|---|
| `IDENTITY` in `garage_audio/audio_device.py` | The source of truth. It is copied into the audio image at build time |
| `/etc/garage-audio/docker-device.json` on the host | The root-owned policy the worker loads (mounted at `/device-policy.json` by `compose.audio-hardware.yaml`). Written by `scripts/bootstrap-container-audio.py --apply` from `IDENTITY` |
| `config/audio-device-policy.json` in the repository | **The author's own policy file**, with the author's serial. Nothing loads it at run time: it is a hash-pinned release input that `scripts/dashboard-stage` requires to be present. It is not a template |

A template with a placeholder serial is
[`config/audio-device-policy.example.json`](../../config/audio-device-policy.example.json).
No code reads the example file.

### To use your own UMC1820

1. Read your unit's serial. With the interface plugged in:

   ```sh
   cat /proc/asound/cards                                   # the card id must be UMC1820
   for d in /sys/class/sound/card*/; do
     [ "$(cat "$d/id")" = UMC1820 ] && udevadm info --attribute-walk --path="$d" | grep -m1 'ATTRS{serial}'
   done
   cat /proc/asound/card*/stream0                           # expect 12 channels, S24_3LE, 48000 under Playback
   ```

   (These are ordinary Linux commands, suggested here; they are not part of the
   repository. The inspect-only run of `scripts/bootstrap-container-audio.py` cannot help
   at this point, because it refuses any device that does not already match `IDENTITY`.)
2. Edit `IDENTITY['serial']` in `garage_audio/audio_device.py` to `<SERIAL>`. This is the
   code edit. It is the only edit needed if your unit is otherwise identical.
3. Rebuild the audio image, because `audio_device.py` is copied into it
   (`Dockerfile.audio`), and pin the new image id.
4. Let the bootstrap write the udev rule and the policy file from the edited `IDENTITY`
   ([install, step 5](install.md#5-device-bootstrap)). The udev rule text is generated
   from `IDENTITY` too, so the serial lives in one place.
5. Replace `config/audio-device-policy.json` in your fork with your own policy (copy the
   example and fill in `<SERIAL>`), so that your fork's pinned inputs describe your
   device. Then regenerate the input manifest (item 7).
6. **Never commit your serial to a public fork** if you would rather not publish it. The
   author's is in the tree; whether it should stay there is an open question for the
   project owner.

Tests that exercise this code and that you should re-run after the edit:
`tests/audio_device_identity.py` (it reads the serial from `IDENTITY`, so it follows your
edit).

### To use a different interface

That is more than a serial change, and nothing in the repository has been tried with one.
At minimum you would have to change, consistently:

* `IDENTITY` (vendor, product, serial, ALSA card id) and `CAPABILITIES` (channel count,
  format, rate) in `audio_device.py`;
* the literal card id `UMC1820` in `inventory`, `DeviceLease.verify` and `hardware_graph`
  in the same file, and the playback device block in `hardware_graph` (channel count and
  CamillaDSP sample format);
* the descriptor parsing in `inventory`, which expects exactly one playback alternate
  setting in `/proc/asound/cardN/stream0`;
* `STEREO_OUTPUTS` and `SUB_OUTPUTS`, if your outputs are numbered differently, together
  with the output range accepted by `garage_audio/audio_config.py`;
* other files that mention the card id: `garage_audio/audio_container.py`,
  `garage_audio/hardware.py`, and for generation A `garage_audio/human_playback.py`,
  `scripts/provision.py`, `scripts/prepare-umc1820-silent.py`.

You would also be replacing a reviewed, exact-match admission with your own. Keep the
structure (one exact identity, no fallback, no default device) rather than loosening it.

## Network: parent interface, carrier MAC, carrier image

All three are in `garage_audio/audio_network.py`.

### Parent interface

`Carrier.start` creates the macvlan with a call of this shape:

```python
run('ip', 'link', 'add', 'link', '<interface name>', 'name', 'ga-lan', 'netns', str(self.pid),
    'address', MAC, 'type', 'macvlan', 'mode', 'bridge')
```

The interface name is a string literal, the name of the wired network interface on the
author's host. Find it and your own:

```sh
grep -n "'ip', 'link', 'add', 'link'" garage_audio/audio_network.py
ip -br link            # your interfaces
ip route show default  # the one carrying your LAN
```

**To port:** replace the literal with your interface name. Requirements that follow from
the design (general networking knowledge, not tested here): the interface must be on the
LAN your phone uses; the switch or access point must allow a second MAC address on that
port and the DHCP server must give it a lease; macvlan on a Wi-Fi client interface usually
does not work. `docs/container-audio.md` mentions the same interface name and is
hash-pinned.

### Carrier MAC

The module-level constant `MAC`, directly below `IMAGE`, is one fixed, locally
administered MAC address. Every installation built from this source uses the same one.

```sh
grep -n '^MAC *=' garage_audio/audio_network.py
```

* If yours is the only Garage Audio installation on your LAN, you can leave it.
* **Two installations on one LAN would collide.** To change it, edit `MAC` to another
  locally administered unicast address: the second hexadecimal digit of the first octet
  must be `2`, `6`, `a` or `e`, for example `02:xx:xx:xx:xx:xx` with your own values.
* The constant is used for the macvlan address, for the check that waits until no other
  namespace still holds it (`mac_holders`, up to `MAC_RELEASE_WAIT` = 20 s), and for the
  DHCP packet capture filter.
* If you make a DHCP reservation for the carrier (advice, untested; see
  [troubleshooting](../guides/troubleshooting.md#the-address-changed-dhcp)), this is the
  address to reserve.

### Carrier image

The constant `IMAGE` is a local Docker image id (`sha256:` plus 64 hexadecimal digits).
`Carrier.own` passes it to `docker create` for the carrier container, which only runs
`sleep infinity` with `--network none`, read-only, all capabilities dropped.

An image id is only meaningful on the machine where that image was built or loaded. The
id in the source refers to an earlier audio image on the author's host
(`config/audio-boot-inputs.json` calls it `base_audio_image`). **On any other machine
`docker create` will fail** because the image does not exist.

**To port:** build your images ([install, step 2](install.md#2-build-the-three-images)),
then set `IMAGE` to the id of an image that exists locally and contains `sleep`. Using
your own audio image is the obvious choice, but that is an inference: the repository
does not say which properties the carrier image must have beyond what `Carrier.own`
uses. The same id also appears in `config/audio-boot-inputs.json`,
`config/audio-runtime.lock.json` and `scripts/audio-runtime-inventory.py`, where it
describes the author's cached build (item 8); those do not need to match for the owner to
run.

The DHCP client, `tcpdump` and `nft` are **host** binaries run with `nsenter` inside the
carrier's namespace. They do not come from the carrier image.

### Management address pool

`Carrier.management_network` allocates a `/29` from `10.203.0.0/16` for the private
bridge between the dashboard and Music Assistant. If your LAN or another Docker network
uses that range, change the literal in that method.

## Fixed uids and gids 1000 to 1003

These numbers are written into Compose files, the audio image and Python checks. They are
not parametrised, and changing them is a wide edit. Plan the host around them instead.

| Id | Used for | Where it is fixed |
|---|---|---|
| uid 1000, gid 1000 | Music Assistant and the dashboard run as `1000:1000`; this uid must own the Music Assistant state directory and the dashboard data and auth directories on the host. The Soloist receiver process is required to run as uid 1000 | `compose.yaml`, `compose.dashboard.yaml`, `Dockerfile.dashboard`, `Dockerfile.ma`, `garage_audio/audio_receiver.py`, `scripts/audio-lifecycle.py` (`docker exec --user 1000:1000`), `config/system/garage-ma-enrollment.service` and `.tmpfiles` (group 1000) |
| uid 1001, gid 1001 | `audio-transport` and `audio-observer` | `compose.audio.yaml`, `compose.audio-boot.yaml`, `Dockerfile.audio` (`garage-transport`) |
| uid 1002 | The device worker; owner of the UMC1820 device nodes and of the device lock file | `compose.audio.yaml`, `Dockerfile.audio` (`garage-device`), `garage_audio/audio_device.py`, `scripts/bootstrap-container-audio.py` (which also creates the host account `garage-dac` with uid 1002 through `/etc/sysusers.d/garage-audio.conf`) |
| gid 1003 | The "control" group: group of the device nodes, of the PipeWire socket and of the public control socket. The dashboard joins it with `group_add` | `compose.audio.yaml`, `compose.dashboard.yaml`, `Dockerfile.audio` (`garage-control`), `scripts/container-transport`, `garage_audio/audio_device.py` |

What that means for your host:

* **uid 1000 must be the account that owns the state directories.** On many distributions
  the first user created is uid 1000, which is why this works on the reference host. If
  your uid 1000 is someone else, either create the state directories owned by 1000 anyway
  (the containers do not need a named account) or accept that this user can read Music
  Assistant's state.
* **uid 1002 must be free**, or already be an account you are willing to make the owner
  of the DAC's device nodes. The bootstrap creates `garage-dac` with uid 1002 and primary
  group 1002, and fails if uid 1002 resolves to something with a different primary group.
* **gid 1003 does not need a host group entry**; the udev rule and the checks use the
  number. If a host group 1003 exists, its members get nothing by default, because the
  device nodes are mode 0600 (owner only).
* uid 1001 exists only inside containers and on named volumes.

`scripts/container-transport` accepts `GARAGE_TRANSPORT_CONTROL_GID`, but its own comment
says the variable exists only so tests can run unprivileged; the image never sets it and
nothing else would follow the change.

Whether these ids are negotiable is an open question for the project owner.

## Images: build and pin

Nothing is published to a registry. `DASHBOARD_IMAGE`, `AUDIO_IMAGE` and
`MA_PATCHED_IMAGE` are required Compose variables with no default, and the boot
configuration accepts only **local image ids**: `audio_boot.load_config` requires each
value to be `sha256:` plus 64 hexadecimal digits and to be returned unchanged by
`docker image inspect --format '{{.Id}}'`. There is no pull fallback, and
`Boot.create` runs `docker compose create --no-build --pull never`.

Build order and commands are in [install, step 2](install.md#2-build-the-three-images).
The pinning rule is:

1. Build each image with a tag of your choice.
2. Read its id: `docker image inspect --format '{{.Id}}' <tag>`.
3. Put that id, not the tag, in three places that must agree:
   * the `images` object of `/etc/garage-audio/audio-boot.json` (five roles: the audio
     image id three times, the patched Music Assistant id, the dashboard id);
   * `DASHBOARD_IMAGE`, `AUDIO_IMAGE` and `MA_PATCHED_IMAGE` in the frozen environment
     file, because `Boot.create` compares each role's resolved `image` with the boot
     configuration and raises `role image/restart differs from frozen plan` otherwise;
   * `IMAGE` in `audio_network.py`, if you use your audio image as the carrier image.
4. Any rebuild produces a new id. Update all three, recompute the sha256 of the
   environment file in the boot configuration, and restart the owner.

The builds are **not reproducible**: `Dockerfile.audio` runs `apt-get install` without
version pins, so the id you get will differ from the author's and from your own next
build. `THIRD_PARTY_NOTICES.md` makes no reproducibility claim.

## amd64 only

* `Dockerfile.dashboard` starts with `test "$(dpkg --print-architecture)" = amd64` and
  unpacks `camilladsp-linux-amd64-v4.1.3.tar.gz` and
  `libasound2_1.2.8-1+b1_amd64.deb` from `vendor/dsp/`, each checked against a sha256.
* The audio image is built on top of the dashboard image and inherits that.
* `garage_audio/spotify_socket_guard.py` (generation A) is x86_64-specific.
* CI builds with `--platform linux/amd64`.

An arm64 port (for example a Raspberry Pi) needs a CamillaDSP binary and an ALSA library
for that architecture vendored with their own checksums, sources and license files, and
edits to the checks in `Dockerfile.dashboard`. Nothing in the repository supports that
today.

## The stale input manifest

`config/audio-boot-inputs.json` lists 43 files with a sha256 each. Its only consumer is
`scripts/install-audio-network.py`, which takes the manifest's own sha256 as an argument
and refuses to install if the manifest or any listed file differs.

At v0.1.0, and still on this branch, **8 of the 43 entries do not match the files**:
`Dockerfile.audio`, `garage_audio/audio_boot.py`, `audio_container.py`, `audio_device.py`,
`audio_network.py`, `audio_observer.py`, `audio_receiver.py` and
`tests/audio_observer_trace.py`. The installer would therefore refuse this tree with
`frozen package input differs`. (Recomputed with the script below. The installer itself
was not run.)

No generator for the manifest exists in the repository, and neither CI nor any test checks
it. Recompute it yourself to see the state of your tree:

```sh
python3 - <<'EOF'
import hashlib, json, pathlib
manifest = json.loads(pathlib.Path('config/audio-boot-inputs.json').read_text())
stale = [name for name, digest in manifest['files'].items()
         if hashlib.sha256(pathlib.Path(name).read_bytes()).hexdigest() != digest]
print(len(manifest['files']), 'entries;', len(stale), 'stale:', *stale, sep='\n  ')
EOF
```

**To port** you will edit at least three of the listed files (items 1 to 3), so you have
to regenerate the manifest in any case: rewrite each value under `files` with the current
sha256, review the diff, then pass the manifest's new sha256 to the installer. Treat the
manifest as what it is meant to be: a statement, by you, of exactly which bytes you
reviewed. The top-level keys `base_audio_image` and `base_ma_image` are not read by the
installer.

The installer has a second problem that regenerating does not fix; see
[install, known gaps](install.md#known-gaps).

Because three documents are in that list (`docs/audio-boot.md`,
`docs/container-audio.md`, `docs/audio-scalar-qualification.md`), they still contain
values that were otherwise replaced with placeholders, and they were not edited when the
rest of the documentation was scrubbed.

## `.cached` Dockerfiles are maintainer-only

`Dockerfile.audio.cached` and `Dockerfile.dashboard.cached` are **not** alternative ways
to build the images. Each starts `FROM` a parent image that exists only on the author's
host:

* `Dockerfile.audio.cached`: `ARG AUDIO_CACHED_BASE=` an image tag from the author's
  local store, then a check of the result against `config/audio-runtime.lock.json`
  (a fingerprint of binaries, packages and Python distributions in that parent).
* `Dockerfile.dashboard.cached`: `ARG BASE_IMAGE=` a local image by digest. Its first
  comment line reads "Deployment derivative, NOT a fresh-install base."

They let the author rebuild thin layers on the reference host without network access.
On another machine they fail at `FROM`. Use `Dockerfile.dashboard`, `Dockerfile.audio`
and `Dockerfile.ma`. The same applies to `scripts/dashboard-cached-context`,
`scripts/audio-runtime-inventory.py`, `config/audio-runtime.lock.json` and the image ids in
`config/docker-release-inputs.json` (whose `fresh_install_ready` field is `false`).

## Other fixed values

| What | Where | Advice |
|---|---|---|
| Compose project name `garage-audio-next` | `audio_boot.load_config` requires `project` to equal it; `compose.audio-boot.yaml` names the dashboard container `garage-audio-next-dashboard` | Leave it. Remember `GARAGE_MCP_CONTAINER=garage-audio-next-dashboard` for `scripts/dashboard-mcp` |
| Player id `02:00:00:00:21:01` (synthetic, locally administered; not personal data) | `scripts/container-transport` (the Squeezelite `-m` argument), `scripts/audio-lifecycle-policy.py` (the Spotify Connect provider must be bound to exactly this player), `garage_audio/audio_observer.py` (default of `GARAGE_AUDIO_PLAYER`) and several generation A files | Leave it. It only matters that Music Assistant's Spotify Connect plugin is bound to this player |
| Player name "Garage Speakers FILE" | `scripts/container-transport` | Cosmetic. Changing it means rebuilding the audio image |
| Spotify Connect provider instance id `spotify_connect`, and `volume_mode` `spotify_authoritative` | `scripts/audio-lifecycle-policy.py` | Requires the patched Music Assistant image from `Dockerfile.ma` |
| Music Assistant version 2.10.5 by digest, Python 3.14 site-packages path | `compose.yaml`, `Dockerfile.ma` | The patch in `vendor/ma-volume/` is written against that version |
| State directory `/var/lib/garage-audio-network`, lock `/run/garage-audio-lifecycle.lock`, boot configuration `/etc/garage-audio/audio-boot.json`, device policy `/etc/garage-audio/docker-device.json`, device lock `/var/lib/garage-audio/device-lock/owner.lock`, helper directory `/usr/local/libexec/garage-audio-network` | `scripts/audio-lifecycle.py`, `garage_audio/audio_recovery.py`, `audio_boot.py`, `compose.audio-hardware.yaml`, `scripts/install-audio-network.py` | System paths, not personal ones. Leave them |
| Host Python at `/usr/bin/python3` | the systemd units | Any Python 3 that can run the owner modules. The 3.13 requirement in `pyproject.toml` is for the package; which minimum the host scripts need was not determined |
| Firewall ports: TCP 8095, 1234 and 1235 dropped from the LAN; 8097 allowed on loopback | the nftables ruleset in `Carrier.start` | Leave them |
| Author name in package metadata and license | `pyproject.toml` `authors`, `LICENSE` | The copyright holder. Not yours to change in a fork, beyond adding your own notice |
| Playwright module path in the seven `tests/*.cjs` browser tests | `require('/private/tmp/...')` at the top of each | Author-machine path. These tests are skipped unless `GARAGE_BROWSER_EXECUTABLE` is set, and need editing to run anywhere else |

## Values that are already configuration

No code change is needed for these. They have no defaults; Compose or the script fails
with a clear message until they are set.

| Value | Where to set it |
|---|---|
| State and music directories: `GARAGE_MA_STATE_DIR`, `GARAGE_MUSIC_DIR`, `GARAGE_DASHBOARD_DATA_DIR`, `GARAGE_DASHBOARD_AUTH_DIR`, `GARAGE_MA_ENROLLMENT_DIR` | `.env` or the frozen environment file ([`.env.example`](../../.env.example)) |
| Host LAN address and accepted dashboard authorities: `GARAGE_LAN_IP`, `GARAGE_APP_AUTHORITIES`, `GARAGE_TRUSTED_LAN_AUTHORITY` | same |
| Images: `DASHBOARD_IMAGE`, `AUDIO_IMAGE`, `MA_PATCHED_IMAGE` | same |
| Observer references: `GARAGE_CONNECT_PROVIDER`, `GARAGE_MA_TOKEN_FILE` | the frozen environment file |
| SSH target and remote root for the workstation scripts: `GARAGE_HOST`, `GARAGE_REMOTE_ROOT`, `GARAGE_EXPECTED_HOSTNAME`, `GARAGE_MCP_CONTAINER` | your shell |
| Install root for the root-run generation A scripts: `GARAGE_INSTALL_ROOT`; admin account: `GARAGE_ADMIN_USER` or `scripts/provision.py --admin-user` | the command's environment |
| Guard heartbeat tolerance: `GARAGE_AUDIO_GUARD_HEARTBEAT_TOLERANCE` | the owner unit's environment |
| Everything about the ops MCP server | its JSON configuration and `GARAGE_OPS_MCP_*` ([ops-mcp.md](../ops-mcp.md#configuration)) |

## Before you publish a fork

Run the gate that keeps host-specific values out of tracked files:

```sh
python3 scripts/check-no-host-values.py
```

It knows only the *author's* values (user name, home path, LAN prefix, host name) and has
a line-scoped allowlist for the literals described in items 1a to 1d. It will not notice
yours. If you would rather not publish your own serial, MAC address, interface name or
paths, add patterns for them to your fork's copy, or keep those edits on a private branch.

## Open questions for the project owner

These decide whether the edits above stay edits or become configuration. They are also
listed in the [documentation index](../README.md#open-questions).

1. Should the USB serial stay compiled in, or be read from the root-owned policy file
   with the same checks?
2. Should the parent interface, the carrier MAC and the carrier image move into
   `/etc/garage-audio/audio-boot.json`?
3. Should `ma_settings` and the enrollment root be derived from one configured install
   root?
4. How is `config/audio-boot-inputs.json` meant to be generated, and should it be current
   at a release tag?
5. Will images be published?
6. Are uids and gids 1000 to 1003 negotiable?
