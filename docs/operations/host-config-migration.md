# Host configuration migration: per-install pins moved into config

Three values that used to be compiled into the source are now read from root-owned operator
configuration. They are the USB DAC serial, the macvlan parent interface and the carrier
MAC. Several paths are now derived from one install root: the Music Assistant settings
path, the Music Assistant state directory checked by `ma_reference.py`, and the
enrollment root. Nothing has a default. A missing, empty, wrongly typed, placeholder or
malformed value refuses to start, and the error names the key. The value itself is never
printed.

This page lists what an existing host needs **before its next redeploy** with this code.
It gives names and formats only; it never shows real values. All validation lives in
`garage_audio/host_config.py`, and `scripts/check-host-config` reuses the same code.

**A host that is already running is unaffected.** It runs a frozen release that contains
its own copy of the old code. Nothing changes until you redeploy.

## What moved where

| Value | Before | Now read from | Validation (`garage_audio/host_config.py`) |
|---|---|---|---|
| USB DAC serial | `IDENTITY['serial']` in `audio_device.py` | `identity.serial` in `/etc/garage-audio/docker-device.json` (mounted in the worker as `/device-policy.json`) | `validate_serial`: 1 to 32 ASCII letters/digits; obvious placeholders refused |
| Macvlan parent interface | literal in `audio_network.Carrier.start` | `parent_interface` in `/etc/garage-audio/audio-boot.json` | `validate_interface`: 1 to 15 chars `[A-Za-z0-9._-]`, first char alphanumeric; not `lo`, not `ga-*` |
| Carrier MAC | `audio_network.MAC` | `carrier_mac` in `/etc/garage-audio/audio-boot.json` | `validate_mac`: lower-case `aa:bb:cc:dd:ee:ff`, unicast (bit 0x01 clear), locally administered (bit 0x02 set), not `xx:00:00:00:00:00` |
| Install root | literals in five files | `install_root` in `/etc/garage-audio/audio-boot.json` | `validate_install_root`: absolute, normalized, components `[A-Za-z0-9._-]` (not starting with `.`), no trailing slash, not a system directory such as `/`, `/etc` or `/srv`, and not beneath `/proc`, `/sys`, `/dev`, `/run`, `/tmp`, `/boot`, `/etc`, `/bin`, `/sbin`, `/lib`, `/lib64` or `/usr` |
| MA settings path | literal equality check in `audio_boot.load_config` | `ma_settings` (existing key) | must equal `install_root` + `/state/ma/settings.json` |
| MA state directory (legacy generation A `ma_reference.py`) | literal | derived: `install_root` + `/state/ma`; Compose working directory = `install_root` | from the boot configuration only, never from the environment |
| Enrollment root | `ma_enrollment_installer.ROOT`, installer directory list, unit `ReadWritePaths` | derived: `install_root` + `/state/ma-enrollment`; the root installer substitutes it for `@ENROLLMENT_ROOT@` in the unit (`ExecStart ... --root` and `ReadWritePaths`) | `validate_enrollment_root` |
| Generation-A settings display (`speaker_controller.py`) | literal | environment `GARAGE_MA_SETTINGS` of `garage-speakers.service` | absolute normalized path ending in `/settings.json`; if unset or invalid, the summary reports `unavailable` |

The hardware model stays pinned in code: USB `1397:0514`, ALSA card `UMC1820`, PCM 0,
12 channels `S24_3LE` at 48 kHz, and outputs `[3, 4]` or `[3, 4, 5]`.

Why the serial must be alphanumeric: it is written into a udev rule as
`ATTRS{serial}=="..."`. Quotes, backslashes and the glob characters `* ? [` would change
what that rule matches. If your interface reports a serial with other characters, the
code refuses it. Do not loosen the check; raise an issue instead.

## Exactly what the existing host needs

### 1. `/etc/garage-audio/audio-boot.json` (root, mode 0600, exact schema)

Add three keys. The schema now has exactly these ten keys:

```text
project, compose, environment, hook, images, receiver_binary_sha256,   (unchanged)
ma_settings                                                             (unchanged key; must be derived as below)
install_root, parent_interface, carrier_mac                             (NEW)
```

* `install_root`: the directory that holds `state/ma`. On the existing host this is
  exactly the current `ma_settings` value with `/state/ma/settings.json` removed.
* `parent_interface`: the interface the currently deployed code passes to
  `ip link add link ... name ga-lan`.
* `carrier_mac`: the `MAC` constant in the currently deployed `audio_network.py`. **Keep
  the same address.** Your DHCP server and switch already know it.

The old code requires exactly seven keys, and the new code requires exactly ten. The two
files cannot be shared. Each release needs its own copy (see [rollback](#rollback)).

A missing key fails like this:
`exact network-only boot schema required: missing key(s) carrier_mac, install_root, parent_interface (see docs/operations/host-config-migration.md)`.

### 2. `/etc/garage-audio/docker-device.json` (root-owned, not group/world writable)

**No new key.** `scripts/bootstrap-container-audio.py --apply` wrote this file earlier
from the old `IDENTITY`, so it already holds the serial. What is new:

* `identity.serial` is now the source of truth, checked against `validate_serial`.
* The rest of the file must still equal the reviewed model exactly. Types are now
  compared exactly as well: `1002.0` or `true` no longer pass as `1002` or `1`.
* Duplicate JSON keys are now refused.

The file the bootstrap wrote with `json.dumps` passes unchanged. Verify it with
`check-host-config --installed` (below).

`config/audio-device-policy.json` in the repository is now a template with `<SERIAL>`,
which the validator rejects. It is not the installed policy.

### 3. `.env` (Compose) and the frozen `deployment.env`

**No new variables.** `scripts/check-host-config --env` checks consistency:

* `GARAGE_MA_STATE_DIR` must equal `install_root` + `/state/ma`.
* `GARAGE_MA_ENROLLMENT_DIR`, if set, must equal `install_root` + `/state/ma-enrollment`.
* `GARAGE_MA_SETTINGS`, if present, must equal `install_root` + `/state/ma/settings.json`.

### 4. Unit and installer substitutions

| Unit / installer | Change |
|---|---|
| `config/system/garage-ma-enrollment.service` | Template now has `@ENROLLMENT_ROOT@` in `ExecStart` (`--root @ENROLLMENT_ROOT@`) and in `ReadWritePaths`. `scripts/install-ma-enrollment.py` reads `install_root` from the boot configuration and substitutes both. It refuses any leftover `@...@` token. |
| `scripts/install-ma-enrollment.py` | The bootstrap inventory (`--inventory`) must now also list `garage_audio/host_config.py`. Because of this, the inventory digest changes. |
| Already installed enrollment service | **Leave it alone on this redeploy.** The supported migration does not replace the installed enrollment unit, tmpfiles file or bootstrap. The old daemon's compiled-in root equals the root derived from `install_root`, so it keeps working. Do not copy the new `ma_enrollment_installer.py` over a running bootstrap: the new daemon requires `--root` and exits without it. If you later want to replace it, see [Replacing the enrollment bootstrap](#replacing-the-enrollment-bootstrap). Never hand-render the unit. |
| `scripts/install-audio-network.py` | Now also copies `audio_device.py`, `audio_recovery.py` and `host_config.py` into `/usr/local/libexec/garage-audio-network/garage_audio/`. `audio_boot` and the guard import all three. |
| Drop-in path (`audio-lifecycle.py` in the release directory) | The release's `garage_audio/` package must also contain `host_config.py`. |
| Audio image | Rebuild it. `Dockerfile.audio` and `Dockerfile.audio.cached` now copy `garage_audio/host_config.py`, which `audio_device.py` imports. |
| `garage-speakers.service` (legacy generation A only; unsupported) | Optional drop-in `Environment=GARAGE_MA_SETTINGS=<install_root>/state/ma/settings.json`. Without it, the settings summary reports `unavailable`. `ma_reference.py` now reads `install_root` from `/etc/garage-audio/audio-boot.json`. A generation-A host without that file fails closed, with MA marked unavailable. `build-admin-bundle.py`, `provision.py` and `freeze-connect-scoped.py` now include `host_config.py`. |
| Enrollment MA endpoint (`ma_endpoint` in the root-owned enrollment deployment input) | The installer and the admission builder now check it with `host_config.validate_ma_endpoint`: `http://music-assistant:8095` or `http://<RFC1918 IPv4>:8095`, nothing else. Any endpoint the old check accepted that is a valid address (no leading zeros) still passes; no change to the file is needed. The enrollment bootstrap inventory digest changes because both modules changed. |
| `scripts/bootstrap-container-audio.py` | Now requires exactly one of `--serial SERIAL` or `--policy PATH`. With `--policy`, it reads the serial from an existing root-owned policy. |
| Live tests (`tests/audio_network.py`, `audio_network_live.py`, `audio_boot_live.py`) | Read `parent_interface` and `carrier_mac` from the host's own `/etc/garage-audio/audio-boot.json`. |

The input manifest `config/audio-boot-inputs.json` now pins 45 files. Two are new:
`garage_audio/audio_recovery.py` and `garage_audio/host_config.py`. Regenerate it with
`python3 scripts/gen-audio-boot-inputs.py --write`. CI runs `--check`.

## Building the values from the live host

Build the new values from what the host runs today. Write them straight into a private
candidate file instead of copying them through the terminal. Run these steps as root on
the host, after reading them.

1. Find the `audio_network.py` the service actually imports. If
   `systemctl cat garage-audio-network.service` shows `audio-lifecycle.py` from a release
   directory, use `<release>/garage_audio/audio_network.py`. Otherwise use
   `/usr/local/libexec/garage-audio-network/garage_audio/audio_network.py`.
2. Back up the current boot configuration. It is the rollback copy:

   ```sh
   sudo install -m 0600 -o root -g root /etc/garage-audio/audio-boot.json /root/audio-boot.previous.json
   ```

3. Write the candidate. The script prints only the path it wrote:

   ```sh
   sudo python3 - /path/to/deployed/audio_network.py <<'EOF'
   import json, os, re, sys
   from pathlib import Path
   source = Path(sys.argv[1]).read_text()
   mac = re.search(r"^MAC = '([0-9a-f:]{17})'$", source, re.M).group(1)
   nic = re.search(r"'ip', 'link', 'add', 'link', '([^']+)', 'name', 'ga-lan'", source).group(1)
   config = json.loads(Path('/etc/garage-audio/audio-boot.json').read_text())
   suffix = '/state/ma/settings.json'
   assert config['ma_settings'].endswith(suffix)
   config.update(install_root=config['ma_settings'][:-len(suffix)], parent_interface=nic, carrier_mac=mac)
   target = '/root/audio-boot.candidate.json'
   fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
   with os.fdopen(fd, 'w') as out:
       json.dump(config, out, indent=2)
   print('wrote', target)
   EOF
   ```

   The redeploy changes the frozen `compose`, `environment` and `hook` sha256 values and
   the image IDs anyway. Update those as usual.
4. The serial needs no step: it is already in `/etc/garage-audio/docker-device.json`.

## Verifying before the redeploy

`scripts/check-host-config` is read-only and standard library only. It needs no network
and no Docker. It prints file names, key names and verdicts, never values.

```sh
# The candidate in this example lives under /root, so this needs sudo:
sudo python3 scripts/check-host-config --boot-config /root/audio-boot.candidate.json \
    --device-policy /etc/garage-audio/docker-device.json --env /path/to/.env

# On the host, against the installed files, with the runtime's ownership/mode checks:
sudo python3 scripts/check-host-config --installed \
    --boot-config /etc/garage-audio/audio-boot.json --device-policy /etc/garage-audio/docker-device.json
```

Exit status: 0 if every file passes, 1 if any fails. What it does not check: whether the
image IDs exist locally, whether the frozen file hashes match, and whether the USB device
is present. `audio_boot.load_config` and the device preflight check those at start.

## Switching over

Do this in one maintenance window, in this order. The old code rejects the ten-key file,
and the new code rejects the seven-key file, so the boot configuration and the running
release must change together. `audio-lifecycle.py` re-reads the boot configuration on
every generation: installing the ten-key file while the old release is still running will
fail the next recovery attempt.

1. Stop the owner: `sudo systemctl stop garage-audio-network.service`.
2. Install the new release in the usual way. If you also refresh the network helper under
   `/usr/local/libexec/garage-audio-network`, do that while the service is stopped.
   `scripts/install-audio-network.py` refuses existing targets, so that refresh is a
   manual move-aside of the previous helper, then a run of the installer; keep the
   previous helper so you can restore it.
3. Install the ten-key boot configuration:

   ```sh
   sudo install -m 0600 -o root -g root /root/audio-boot.candidate.json /etc/garage-audio/audio-boot.json
   ```

4. Verify the installed files: `sudo python3 scripts/check-host-config --installed
   --boot-config /etc/garage-audio/audio-boot.json --device-policy /etc/garage-audio/docker-device.json`.
5. Start the owner: `sudo systemctl start garage-audio-network.service`.

Leave the installed enrollment bootstrap and unit untouched (see above). Playback can
resume when the service starts, as usual.

## Replacing the enrollment bootstrap

Not part of the supported migration. Do it only if you want the new `--root` unit, and
only after the ten-key boot configuration and the new release are already in place.

`scripts/install-ma-enrollment.py` refuses to overwrite an existing unit, tmpfiles file
or bootstrap directory, so the sequence is:

1. Stop `garage-ma-enrollment.service` and `garage-ma-enrollment-admission.service`.
2. Move aside, do not delete, `/etc/systemd/system/garage-ma-enrollment.service`,
   `/etc/tmpfiles.d/garage-ma-enrollment.conf`, and the current bootstrap directory
   under `/usr/local/libexec/garage-ma-enrollment/`.
3. Run `scripts/install-ma-enrollment.py` against the new release and a bootstrap
   inventory that includes `garage_audio/host_config.py`. Never hand-render the unit:
   the installer substitutes `@ENROLLMENT_ROOT@` and `@BOOTSTRAP@`.
4. Reload systemd and start the new unit.

To undo this step, stop both units, move the new files aside, restore the three paths
you moved, reload systemd, and start the previous unit. The supported audio rollback
below assumes you did **not** replace the enrollment bootstrap.

## Rollback

Keep the previous frozen release, the previous network helper if you replaced it, and
`/root/audio-boot.previous.json`. To roll back:

1. Stop `garage-audio-network.service`.
2. Restore the previous release in the usual way. If you replaced the network helper,
   restore the previous helper as well.
3. Restore the seven-key boot configuration:

   ```sh
   sudo install -m 0600 -o root -g root /root/audio-boot.previous.json /etc/garage-audio/audio-boot.json
   ```

4. Start `garage-audio-network.service`.

No other host file changes format: the device policy, the udev rule and `.env` stay the
same. An enrollment bootstrap that you did not replace stays as it is.
