# Porting the full stack to another host

Garage Audio v0.1.0 runs on one machine: the author's. This page lists **every value and
assumption that binds an installation to a host**, where each lives, and what you set or
change to run it elsewhere. It covers the supported Docker stack only; the native
generation A is legacy and is not a porting target
([architecture](../design/architecture.md#1-two-generations-in-one-tree)).

Read this first:

* **Nobody has done this port.** Everything below is derived from reading the code. No
  step was executed on a second host, and nothing was run on audio hardware.
* **The per-install values are configuration.** The USB serial, the macvlan parent
  interface, the carrier MAC, the carrier image and the install root are read from root-owned files under
  `/etc/garage-audio/` and validated by `garage_audio/host_config.py`. Nothing has a
  default. A different audio interface model needs a version 2 device policy, not a code
  edit. What is still fixed in the code: the uids and gids.
* **Search by symbol name, not by line number.** Line numbers move.
* This page does not print the author's own values. Errors from the validators name the
  key and never echo the value.

Placeholders used here: `192.0.2.10` (your host's LAN address), `<user>` (an account
name), `<audio-host>`, `/srv/garage-audio` (your install root), `<SERIAL>` (your
interface's USB serial number), `<PARENT_INTERFACE>`, `<CARRIER_MAC>`.

Related pages: [install procedure](install.md),
[host configuration migration](host-config-migration.md) (for a host that ran the
earlier, compiled-in version), [architecture](../design/architecture.md),
[troubleshooting](../guides/troubleshooting.md).

## Summary

| # | What | Where | Kind of change |
|---|---|---|---|
| 1 | [Install root and Music Assistant paths](#install-root-and-music-assistant-paths) | `install_root` and `ma_settings` in `/etc/garage-audio/audio-boot.json`; `.env` | Configuration |
| 2 | [USB serial and the hardware model](#usb-serial-and-the-hardware-model) | `/etc/garage-audio/docker-device.json`: `identity.serial`, and in version 2 the whole model. The version 1 model (UMC1820) is in `garage_audio/audio_device.py` | Configuration |
| 3 | [Network: parent interface, carrier MAC, carrier image](#network-parent-interface-carrier-mac-carrier-image) | `parent_interface`, `carrier_mac` and `carrier_image` in `/etc/garage-audio/audio-boot.json` | Configuration |
| 4 | [Fixed uids and gids 1000 to 1003](#fixed-uids-and-gids-1000-to-1003) | Compose files, `Dockerfile.audio`, several modules | Host preparation; not parametrised |
| 5 | [Images: build and pin](#images-build-and-pin) | `Dockerfile.*`, `/etc/garage-audio/audio-boot.json` | Procedure |
| 6 | [amd64 only](#amd64-only) | `Dockerfile.dashboard`, `vendor/dsp/` | Not portable without new vendored binaries |
| 7 | [The input manifest](#the-input-manifest) | `config/audio-boot-inputs.json`, `scripts/gen-audio-boot-inputs.py` | Regenerate after any change to a listed file |
| 8 | [`.cached` Dockerfiles](#cached-dockerfiles-are-maintainer-only) | `Dockerfile.audio.cached`, `Dockerfile.dashboard.cached` | Do not use |
| 9 | [Other fixed values](#other-fixed-values) | various | Mostly leave alone |
| 10 | [Values that are already configuration](#values-that-are-already-configuration) | `.env`, environment | No code change |

Check the configuration before the first start with
[`scripts/check-host-config`](#checking-the-configuration). It runs the same validators
as the owner, needs no network and no Docker, and never prints values.

## The boot configuration at a glance

`/etc/garage-audio/audio-boot.json` is root-owned, mode 0600, strict JSON (duplicate keys
and `NaN`/`Infinity`, including overflowing literals such as `1e999`, are refused) and has **exactly** eleven required keys
(`host_config.BOOT_KEYS`): `project`, `compose`, `environment`, `images`, `hook`,
`receiver_binary_sha256`, `ma_settings`, `install_root`, `parent_interface`,
`carrier_mac`, `carrier_image`. Three more keys are optional (`host_config.OPTIONAL_BOOT_KEYS`):

* `ma_enrollment`: `"disabled"` (the default) or `"enabled"`;
* `carrier_network`: the [carrier's address](#carrier-address-carrier_network), DHCP by default;
* `notify_hook`: `"disabled"` (the default) or a pinned
  [notification program](../audio-recovery.md#notification-hook-optional).

Start from
[`config/audio-boot.example.json`](../../config/audio-boot.example.json); its placeholder
values are all rejected, so a copied example cannot start the owner by accident.

| Failure | Message (from `garage_audio/host_config.py`) |
|---|---|
| A key is missing | `exact network-only boot schema required: missing key(s) <names> (see docs/operations/host-config-migration.md)` |
| An extra key | `exact network-only boot schema required: unknown key(s) <names>` |
| `project` is not `garage-audio-next` | `exact network-only boot schema required` |
| Not a root-owned regular file with no group/world bits, or not read as root | `private root boot configuration required` |
| Larger than 64 KiB | `bounded root boot configuration required` |
| Duplicate key, `NaN`, `Infinity` or an overflowing number such as `1e999` | `duplicate JSON key refused`, `non-finite JSON number refused` |

## Install root and Music Assistant paths

One key, `install_root`, fixes every installation path the root code may touch. The other
paths are **derived** from it (`host_config.derived_paths`), never configured separately:

| Path | Value |
|---|---|
| Music Assistant state directory | `install_root` + `/state/ma` |
| Music Assistant `settings.json` (the boot key `ma_settings`) | `install_root` + `/state/ma/settings.json` |
| Enrollment root | `install_root` + `/state/ma-enrollment` |

### `install_root` (`validate_install_root`)

An absolute, already normalized path of at most 200 characters. Each component matches
`[A-Za-z0-9_][A-Za-z0-9._-]*` (so no component starts with `.`); no `..`, no `//`, no
trailing `/`. It must be a dedicated directory, not `/` or a top-level system directory
(`/etc`, `/home`, `/opt`, `/srv`, `/usr`, `/var` and the others in
`host_config.RESERVED_ROOTS`), and not anywhere beneath a kernel, runtime, boot or OS tree:
its first component may not be `proc`, `sys`, `dev`, `run`, `tmp`, `boot`, `etc`, `bin`,
`sbin`, `lib`, `lib64` or `usr` (`host_config.RESERVED_FIRST_COMPONENTS`).
`/srv/garage-audio` is fine; `/srv`, `/usr/local/garage-audio` and `/run/garage-audio` are not.

| Failure | Message |
|---|---|
| Not a string | `install_root: string required (see docs/operations/host-config-migration.md)` |
| Relative, `/`, or trailing slash | `install_root: absolute path without trailing slash required` |
| Bad component, `..`, `//` | `install_root: normalized path of [A-Za-z0-9._-] components required` |
| A component such as `CHANGEME` or `install-root` | `install_root: placeholder path component; set the real path` |
| A system directory, a path beneath one of the reserved first components, or longer than 200 characters | `install_root: dedicated install directory required, not a system directory` |

### `ma_settings`

Kept as a key so that the root-run rewrite can only ever touch one known file, but it
must **equal** `install_root` + `/state/ma/settings.json`. Anything else raises
`PermissionError` `existing retained MA data only: ma_settings must equal install_root +
/state/ma/settings.json`.

What the path is used for: `Boot.network_settings` rewrites the `bind_ip` and `publish_ip`
of Music Assistant's `streams` and `webserver` sections to the carrier's current DHCP
address at every generation, after saving the previous bytes to
`retained-settings-before.json`. It refuses if any running container has that directory
mounted.

### Enrollment root

`scripts/install-ma-enrollment.py` reads `install_root` from the boot configuration (same
loader, same checks) and substitutes `install_root` + `/state/ma-enrollment` for
`@ENROLLMENT_ROOT@` in both `ExecStart` (`--root`) and `ReadWritePaths` of
`config/system/garage-ma-enrollment.service`, so the two cannot differ. It refuses any
`@...@` token left in the rendered unit. The daemon itself
(`garage_audio.ma_enrollment_installer`) requires `--root` and checks it with
`validate_enrollment_root`: `enrollment_root: must be <install_root>/state/ma-enrollment`.

You need this only if the boot configuration has `"ma_enrollment": "enabled"`. Then
`scripts/audio-lifecycle.py` writes `/etc/garage-audio/ma-enrollment/network-endpoint.json`
and starts `garage-ma-enrollment-admission.service` once per generation. That unit is
`config/system/garage-ma-enrollment-admission.service`; you render and install it by hand
([install, step 8](install.md#8-owner-unit-and-drop-ins)). When the key is absent or
`"disabled"`, the owner touches neither.

The enrollment installer and the admission builder accept only
`http://music-assistant:8095` or `http://<private IPv4>:8095` as the Music Assistant
endpoint (`host_config.validate_ma_endpoint`): a dotted-quad address without leading
zeros inside `10.0.0.0/8`, `172.16.0.0/12` or `192.168.0.0/16`, and no path, userinfo,
query or other port. Loopback, link-local, public addresses and other host names are
refused with `fixed MA endpoint required` (installer) or
`fixed current-lease MA endpoint required` (admission).

### `.env` must agree

Compose reads the state directories from `.env` (or the frozen `deployment.env`), not
from the boot configuration. `scripts/check-host-config --boot-config ... --env ...`
cross-checks them and reports, without values:

* `GARAGE_MA_STATE_DIR must equal install_root + /state/ma`
* `GARAGE_MA_ENROLLMENT_DIR must equal install_root + /state/ma-enrollment` (if set)
* `GARAGE_MA_SETTINGS must equal install_root + /state/ma/settings.json` (if present)

`GARAGE_MA_ENROLLMENT_DIR` matters because `compose.dashboard-enrollment.yaml` binds
`${GARAGE_MA_ENROLLMENT_DIR}/app` with `create_host_path: false`.

### What is already configurable

The helper scripts take their paths from the environment: `scripts/stage`,
`scripts/dashboard-stage` and `scripts/dashboard-status` take `GARAGE_REMOTE_ROOT`;
`scripts/prepare-spotify-connect.py` takes `GARAGE_MA_STATE_DIR`. See `.env.example`.

## USB serial and the hardware model

**The stack opens exactly one physical USB audio interface.** The worker can never open a
different device (a default sound card, another interface, a replaced unit) and send it
full-scale audio. That property is unchanged. What changed is where the serial comes
from: a version 1 policy admits the **model** pinned in code (UMC1820) with the **serial** of
your unit; a version 2 policy describes [another interface](#to-use-a-different-interface).

### Where it is

`garage_audio/audio_device.py` pins the version 1 model:

| Symbol | Content |
|---|---|
| `MODEL` | USB `vendor` `1397`, `product` `0514`, `alsa_card` `UMC1820`, `pcm` `0` |
| `CAPABILITIES` | 12 channels, format `S24_3LE`, 48000 Hz |
| `STEREO_OUTPUTS`, `SUB_OUTPUTS` | `[3, 4]` and `[3, 4, 5]` |
| `identity(serial)` | `MODEL` plus one validated serial: the exact identity the worker admits |
| `validate_policy`, `load_policy` | The policy file must be root-owned, not group or world writable, at most 4096 bytes, strict JSON, and **equal, type for type**, to `{version: 1, identity: identity(serial), capabilities: CAPABILITIES, device_uid: 1002, device_gid: 1003, outputs: ...}` with one of the two output lists |
| `inventory`, `validate_inventory` | The single ALSA card whose id is `UMC1820`; its nearest USB ancestor's vendor, product and serial; the playback descriptor; device nodes owned `1002:1003` mode 0600 |

The serial lives in `identity.serial` of `/etc/garage-audio/docker-device.json`
(mounted in the worker as `/device-policy.json` by `compose.audio-hardware.yaml`). The
host boot preflight loads the same file: `audio_boot.load_config` validates it, when the
file exists, before any carrier namespace, link or DHCP lease is created (a standby host
may have no policy file), and the hardware path loads it again before mapping devices. A changed serial in that file revokes the
current generation (`device policy identity changed; revoke current generation`).

### `identity.serial` (`validate_serial`)

1 to 64 ASCII letters, digits, `-`, `_`, `.` or `:`. Restricted on purpose: the serial is written into
a udev rule as `ATTRS{serial}=="..."`, where quotes, backslashes and `* ? [` would change
what the rule matches. Do not loosen the check; if your interface reports a serial with
other characters, use a USB port binding.

| Failure | Message |
|---|---|
| Not a string | `identity.serial: string required (see docs/operations/host-config-migration.md)` |
| Empty, too long, any other character | `identity.serial: 1-64 ASCII letters, digits or - _ . : required; no fallback to discovery` |
| `CHANGEME`, `serial`, `none`, one repeated character and similar (`<SERIAL>` already fails the shape check) | `identity.serial: placeholder value; set the real USB serial of this interface` |
| Any other key or value differs from the model | `exact reviewed UMC policy required` (with `: keys ...` or `: identity keys` when the key set is wrong) |
| Ownership, mode or size wrong | `immutable root-owned device policy required` |

The repository's `config/audio-device-policy.json` and
`config/audio-device-policy.example.json` are templates with `<SERIAL>`, which the
validator rejects. Nothing loads them at run time.

### To use your own UMC1820

1. Read your unit's serial. With the interface plugged in:

   ```sh
   cat /proc/asound/cards                                   # the card id must be UMC1820
   for d in /sys/class/sound/card*/; do
     [ "$(cat "$d/id")" = UMC1820 ] && udevadm info --attribute-walk --path="$d" | grep -m1 'ATTRS{serial}'
   done
   cat /proc/asound/card*/stream0                           # expect 12 channels, S24_3LE, 48000 under Playback
   ```

   (Ordinary Linux commands, suggested here; they are not part of the repository.)
2. Run the device bootstrap with `--serial <SERIAL>`
   ([install, step 5](install.md#5-device-bootstrap)). Inspect-only first, then
   `--apply`. It validates the serial, compares the connected device with
   `identity(<SERIAL>)`, and writes both the udev rule and the policy file from that one
   value. To re-run it later, `--policy /etc/garage-audio/docker-device.json` reads the
   serial back from the installed policy instead.
3. No rebuild is needed for the serial: the audio image contains the model, not the
   serial.
4. **Keep your serial out of a public fork.** It belongs in the root-owned policy file
   only.

Tests that exercise this code: `tests/audio_device_identity.py` and
`tests/host_config_pins.py` (both synthetic).

### To use a different interface

A version 2 device policy describes another USB DAC without a source edit. It is tested with
synthetic devices only; no maintainer has run one on real hardware yet.

```json
{"version": 2,
 "identity": {"vendor": "<VID>", "product": "<PID>", "alsa_card": "<CARD>", "pcm": 0, "serial": "<SERIAL>"},
 "capabilities": {"channels": 2, "format": "S32_LE", "samplerate": 48000},
 "device_uid": 1002, "device_gid": 1003, "outputs": [1, 2], "profile_id": "generic-usb-stereo"}
```

1. List what is attached: `scripts/bootstrap-container-audio.py --inspect`. It prints each USB
   card's ids, serial, USB port, playback alternate settings and matching built-in profile
   (`config/hardware-profiles/`).
2. Check the device (add `--apply` and its arguments as in install step 5 to write the policy):

   ```sh
   scripts/bootstrap-container-audio.py --serial <SERIAL> --vendor <VID> --product <PID> \
     --card-id <CARD> --channels 2 --format S32_LE --rate 48000 --outputs 1,2
   ```

   `--profile <ID>` supplies defaults for anything omitted. Channels, format and rate must equal
   one playback alternate setting exactly; otherwise the error lists the available ones.
3. **No usable serial?** Use `--usb-port 1-2.3` instead of `--serial`. This is opt-in because it
   identifies the port, not the DAC: moving the DAC stops audio until the bootstrap is repeated,
   and another unit of the same model in that port is accepted. Two attached DACs that match the
   same identity are always refused as ambiguous.

Limits: 2 to 32 channels, 44.1 to 192 kHz, two to four outputs: two are stereo, a third is the
subwoofer, and four need a `layout` (`2.2` or `bi-amp`), given with `--outputs` and `--layout`. See
[hardware profiles](../hardware-profiles.md#3-write-the-policy).
The pipeline itself runs at 48 kHz and is resampled for any other device rate; measurement
needs a 48 kHz policy. The worker always runs as uid 1002.

## Network: parent interface, carrier MAC, carrier image

`Carrier.start(hook, link, image, network)` in `garage_audio/audio_network.py` receives
`(parent_interface, carrier_mac)` from `host_config.carrier_link` and the image from
`host_config.carrier_image`, plus the optional address settings from
`host_config.carrier_network`, and validates them all before any container or link exists. It then creates the macvlan with
`ip link add link <parent_interface> name ga-lan netns <pid> address <carrier_mac> type
macvlan mode bridge`.

### `parent_interface` (`validate_interface`)

The wired interface on the LAN your phone uses. 1 to 15 characters, first one a letter or
digit, then `[A-Za-z0-9._-]`. Not `lo` and nothing starting with `ga-` (the carrier's
own names).

```sh
ip -br link            # your interfaces
ip route show default  # the one carrying your LAN
```

| Failure | Message |
|---|---|
| Not a string | `parent_interface: string required (see docs/operations/host-config-migration.md)` |
| Bad shape (`/`, `:`, space, too long) | `parent_interface: Linux interface name of 1-15 characters [A-Za-z0-9._-] required` |
| `lo` or `ga-*` | `parent_interface: loopback or carrier-internal interface refused` |
| `nic`, `iface`, `interface`, `CHANGEME` and similar | `parent_interface: placeholder value; set the wired LAN interface of this host` |

Requirements that follow from the design (general networking knowledge, not tested here):
the switch or access point must allow a second MAC address on that port and the DHCP
server must give it a lease; macvlan on a Wi-Fi client interface usually does not work.

### `carrier_mac` (`validate_mac`)

The carrier's own MAC address. Lower-case colon form, unicast, locally administered: the
second hexadecimal digit of the first octet must be `2`, `6`, `a` or `e`, for example
`02:xx:xx:xx:xx:xx` with your own values. Every installation on one LAN needs its own.

| Failure | Message |
|---|---|
| Not a string | `carrier_mac: string required (see docs/operations/host-config-migration.md)` |
| Upper case, dashes, wrong length | `carrier_mac: lower-case aa:bb:cc:dd:ee:ff form required` |
| Multicast or broadcast bit set | `carrier_mac: unicast address required (multicast/broadcast bit set)` |
| Universally administered (bit 0x02 clear) | `carrier_mac: locally administered address required (bit 0x02 of first octet)` |
| `xx:00:00:00:00:00` | `carrier_mac: placeholder value; choose a unique address for this installation` |

The address is used for the macvlan, for the check that waits until no other namespace
still holds it (`mac_holders`, up to `MAC_RELEASE_WAIT` = 20 s), and for the DHCP packet
capture filter. If you make a DHCP reservation for the carrier (advice, untested; see
[troubleshooting](../guides/troubleshooting.md#the-address-changed-dhcp)), this is the
address to reserve. Keep it stable: changing it gives the carrier a new lease.

### Carrier address (`carrier_network`)

Optional. It sets how the carrier gets its own LAN address. **Everything in this section has been
tested only with synthetic tests, not yet on real hardware or with a real router.**

**DHCP (default).** Without the key, the carrier uses DHCP and sends the stable hostname
`garage-audio`, so your router can show the same name for every generation. To use
another name, for example for a second installation on the same LAN:

```json
"carrier_network": {"mode": "dhcp", "hostname": "garage-audio-2"}
```

The hostname is one label of 1 to 63 characters `a-z`, `0-9` and `-`, without a `-` at either
end. Whether the router also resolves the name depends on the router; nothing here needs it.

**Static address.** Use this if you do not want to depend on a DHCP server:

```json
"carrier_network": {"mode": "static", "address": "<CARRIER_IPV4>/24", "gateway": "<ROUTER_IPV4>"}
```

* `address` must be a private (RFC1918) IPv4 address with a prefix length of 16 to 30, and not
  the network or broadcast address. Choose one **outside the router's DHCP range** that no other
  device uses, and not the host's own address.
* `gateway` is optional and must be another host address in the same subnet.
* Before using the address the owner probes for another device that has it, and refuses to
  continue if one answers (`static carrier address already in use on the LAN`). The probe needs the
  `arping` applet of the host's `busybox`; without it the probe is skipped and
  `arping-skipped.json` is written to the generation directory.

**No router.** If the DHCP server offers no router, or a static address has no `gateway`, the
carrier starts without a default route. It is then reachable only from its own subnet and has no
internet access, which Spotify needs. DNS servers offered by DHCP are recorded in `lease.json`
but not applied.

The owner validates the key again for every generation, and a change applies to the next one.
Change it while the owner is stopped.

### Carrier image

`carrier_image` in `/etc/garage-audio/audio-boot.json` (`validate_carrier_image`) names the
image of the carrier container, which only runs `sleep infinity` with `--network none`,
read-only, all capabilities dropped (`Carrier.own`). It takes one of two forms:

* a local image id: `sha256:` plus 64 lower-case hexadecimal digits;
* a registry reference pinned by digest: `<repository>@sha256:<64 hexadecimal digits>`.

| Failure | Message |
|---|---|
| Not a string | `carrier_image: string required (see docs/operations/host-config-migration.md)` |
| A tag, with or without a digest, or another shape | `carrier_image: sha256:<64 lowercase hex> or <repository>@sha256:<64 lowercase hex> required; a tag is not a pin` |
| All zeros, or a placeholder repository name | `carrier_image: placeholder value; set the real carrier image` |
| Longer than any valid reference | `carrier_image: bounded image reference required` |
| Valid, but not on this host | `carrier image not present locally; build or load the configured carrier_image first` |

The last check (`Carrier.require_local_image`) runs before any container, namespace or link
exists. The owner never pulls, so build, load or pull the image first.

**To port:** build your images ([install, step 2](install.md#2-build-the-three-images)) and
use the id of one that contains `sleep`. Your own audio image is the obvious choice, but
that is an inference: the repository does not say which properties the carrier image must
have beyond what `Carrier.own` uses.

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
| uid 1002 | The device worker; owner of the DAC's device nodes and of the device lock file | `compose.audio.yaml`, `Dockerfile.audio` (`garage-device`), `garage_audio/audio_device.py`, `scripts/bootstrap-container-audio.py` (which also creates the host account `garage-dac` with uid 1002 through `/etc/sysusers.d/garage-audio.conf`) |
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
   * `carrier_image` in the boot configuration, if you use your audio image as the carrier
     image.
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
* `garage_audio/spotify_socket_guard.py` (legacy generation A, unsupported) is x86_64-specific.
* CI builds with `--platform linux/amd64`.

An arm64 port (for example a Raspberry Pi) needs a CamillaDSP binary and an ALSA library
for that architecture vendored with their own checksums, sources and license files, and
edits to the checks in `Dockerfile.dashboard`. Nothing in the repository supports that
today.

## The input manifest

`config/audio-boot-inputs.json` lists the files the network helper installer trusts,
each with a sha256 (`python3 scripts/gen-audio-boot-inputs.py --check` prints the count). Its consumer is
`scripts/install-audio-network.py`, which takes the manifest's own sha256 as an argument
and refuses to install (`frozen package input differs`) if the manifest or any listed
file differs.

The manifest is generated, not hand-edited:

```sh
python3 scripts/gen-audio-boot-inputs.py --check   # exit 1 and list the stale files if any differ
python3 scripts/gen-audio-boot-inputs.py --write   # rewrite it deterministically from the tree
sha256sum config/audio-boot-inputs.json            # the value you pass to the installer
```

CI runs `--check`, so the manifest in the repository matches the tree at every commit.
Pinning per-install values in configuration means a normal port edits **none** of the
listed files. If you do change one (for example a Compose file),
run `--write`, review the diff, and pass the new manifest sha256 to the installer. Treat
the manifest as what it is meant to be: a statement, by you, of exactly which bytes you
reviewed. The top-level keys `base_audio_image` and `base_ma_image` are not read by the
installer.

`garage_audio/audio_config.py` is in the list too, although the network helper does not install it.
Three documents are in that list (`docs/audio-boot.md`, `docs/container-audio.md`,
`docs/audio-scalar-qualification.md`). Editing them changes the manifest too.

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
| Copyright holder and package author/maintainer | `LICENSE`, `pyproject.toml` `authors` and `maintainers` | The copyright holder of the original code. Not yours to change in a fork, beyond adding your own notice |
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
| Install root for the root-run legacy generation A scripts (unsupported): `GARAGE_INSTALL_ROOT`; admin account: `GARAGE_ADMIN_USER` or `scripts/provision.py --admin-user` | the command's environment |
| Guard heartbeat tolerance: `GARAGE_AUDIO_GUARD_HEARTBEAT_TOLERANCE` | the owner unit's environment |
| Everything about the ops MCP server | its JSON configuration and `GARAGE_OPS_MCP_*` ([ops-mcp.md](../ops-mcp.md#configuration)) |

## Checking the configuration

`scripts/check-host-config` is read-only and standard library only. It imports the same
`garage_audio/host_config.py` the owner uses, so a file it accepts passes the same
validators at start. It prints file names, key names and verdicts (`ok` or `FAIL`),
never values. Exit status 0 if every file passes, 1 otherwise.

```sh
# Candidate files, as any user who can read them:
python3 scripts/check-host-config --boot-config /path/to/audio-boot.json \
    --device-policy /path/to/docker-device.json --env /path/to/.env

# On the host, against the installed files, with the runtime's ownership and mode checks:
sudo python3 scripts/check-host-config --installed \
    --boot-config /etc/garage-audio/audio-boot.json --device-policy /etc/garage-audio/docker-device.json
```

It does not check that the image ids exist locally, that the frozen file hashes match,
or that the USB device is present; `audio_boot.load_config` and the device preflight
check those at start.

## Before you publish a fork

Run the gate that keeps host-specific values out of tracked files:

```sh
git add -N .        # so new files are scanned too
python3 scripts/check-no-host-values.py
```

It knows only the *author's* values (user name, home path, LAN prefix in plain and
regex-escaped form, host name, USB serial, interface name, MAC prefix) and has a
line-scoped allowlist for the copyright holder's name. It will not notice yours. Your
serial, interface, MAC and paths belong in the root-owned files under
`/etc/garage-audio/`, not in the tree; if you want the gate to catch them anyway, add
patterns to your fork's copy.

## Open questions for the project owner

Also listed in the [documentation index](../README.md#open-questions).

1. Will images be published?
2. Are uids and gids 1000 to 1003 negotiable?
3. How does `garage_audio` become importable for the owner's guard and for
   `audio-lifecycle.py` in a release directory (`WorkingDirectory` or `PYTHONPATH`)? See
   [install, step 8](install.md#8-owner-unit-and-drop-ins).
