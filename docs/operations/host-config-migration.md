# Host configuration migration: per-install pins moved into config

Four values that used to be compiled into the source are now read from root-owned operator
configuration. They are the USB DAC serial, the macvlan parent interface, the carrier MAC
and the carrier image. Several paths are now derived from one install root: the Music Assistant settings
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
| USB DAC serial | `IDENTITY['serial']` in `audio_device.py` | `identity.serial` in `/etc/garage-audio/docker-device.json` (mounted in the worker as `/device-policy.json`) | `validate_serial`: 1 to 64 ASCII letters, digits, `-`, `_`, `.` or `:`; obvious placeholders refused |
| Macvlan parent interface | literal in `audio_network.Carrier.start` | `parent_interface` in `/etc/garage-audio/audio-boot.json` | `validate_interface`: 1 to 15 chars `[A-Za-z0-9._-]`, first char alphanumeric; not `lo`, not `ga-*` |
| Carrier MAC | `audio_network.MAC` | `carrier_mac` in `/etc/garage-audio/audio-boot.json` | `validate_mac`: lower-case `aa:bb:cc:dd:ee:ff`, unicast (bit 0x01 clear), locally administered (bit 0x02 set), not `xx:00:00:00:00:00` |
| Carrier image | `audio_network.IMAGE` | `carrier_image` in `/etc/garage-audio/audio-boot.json` | `validate_carrier_image`: `sha256:` plus 64 lower-case hex digits (local image id) or `<repository>@sha256:<digest>`; a tag is refused. It must be present locally at start |
| Install root | literals in five files | `install_root` in `/etc/garage-audio/audio-boot.json` | `validate_install_root`: absolute, normalized, components `[A-Za-z0-9._-]` (not starting with `.`), no trailing slash, not a system directory such as `/`, `/etc` or `/srv`, and not beneath `/proc`, `/sys`, `/dev`, `/run`, `/tmp`, `/boot`, `/etc`, `/bin`, `/sbin`, `/lib`, `/lib64` or `/usr` |
| MA settings path | literal equality check in `audio_boot.load_config` | `ma_settings` (existing key) | must equal `install_root` + `/state/ma/settings.json` |
| MA state directory (legacy generation A `ma_reference.py`) | literal | derived: `install_root` + `/state/ma`; Compose working directory = `install_root` | from the boot configuration only, never from the environment |
| Enrollment root | `ma_enrollment_installer.ROOT`, installer directory list, unit `ReadWritePaths` | derived: `install_root` + `/state/ma-enrollment`; the root installer substitutes it for `@ENROLLMENT_ROOT@` in the unit (`ExecStart ... --root` and `ReadWritePaths`) | `validate_enrollment_root` |
| Generation-A settings display (`speaker_controller.py`) | literal | environment `GARAGE_MA_SETTINGS` of `garage-speakers.service` | absolute normalized path ending in `/settings.json`; if unset or invalid, the summary reports `unavailable` |

For a version 1 device policy the hardware model stays pinned in code: USB `1397:0514`, ALSA card `UMC1820`, PCM 0,
12 channels `S24_3LE` at 48 kHz, and outputs `[3, 4]` or `[3, 4, 5]`. A version 2 policy describes
[another interface](porting.md#to-use-a-different-interface).

Why the serial's characters are restricted: it is written into a udev rule as
`ATTRS{serial}=="..."`. Quotes, backslashes and the glob characters `* ? [` would change
what that rule matches. If your interface reports a serial with other characters, the
code refuses it. Do not loosen the check; use a USB port binding instead.

## Exactly what the existing host needs

### 1. `/etc/garage-audio/audio-boot.json` (root, mode 0600, exact schema)

Add four keys. The schema now requires exactly these eleven keys:

```text
project, compose, environment, hook, images, receiver_binary_sha256,   (unchanged)
ma_settings                                                             (unchanged key; must be derived as below)
install_root, parent_interface, carrier_mac, carrier_image              (NEW)
```

* `install_root`: the directory that holds `state/ma`. On the existing host this is
  exactly the current `ma_settings` value with `/state/ma/settings.json` removed.
* `parent_interface`: the interface the currently deployed code passes to
  `ip link add link ... name ga-lan`.
* `carrier_mac`: the `MAC` constant in the currently deployed `audio_network.py`. **Keep
  the same address.** Your DHCP server and switch already know it.
* `carrier_image`: the `IMAGE` constant in the currently deployed `audio_network.py`, as long
  as that image is still on the host, or the id of the audio image you build for the
  redeploy. The owner refuses to start if the image is absent; it never pulls.

Three more keys are optional. You can leave all of them out.

| Optional key | Default | Values |
|---|---|---|
| `ma_enrollment` | `"disabled"` | `"disabled"` or `"enabled"`; see below |
| `carrier_network` | DHCP with the hostname `garage-audio` | `{"mode": "dhcp", "hostname": "<name>"}` or `{"mode": "static", "address": "<CARRIER_IPV4>/24", "gateway": "<ROUTER_IPV4>"}`; `hostname` and `gateway` may be left out ([porting](porting.md#carrier-address-carrier_network)) |
| `notify_hook` | `"disabled"` | `"disabled"` or `{"path": "<absolute path>", "sha256": "<sha256-of-the-hook>"}` ([notification hook](../audio-recovery.md#notification-hook-optional)) |

`carrier_network` and `notify_hook` have **not yet been verified on real hardware or with a real
router**. Older releases refuse both keys as unknown, so remove them before you go back to one.
Even without the key, the carrier now sends the DHCP hostname `garage-audio` instead of a new name
for each generation. Its MAC address is unchanged.

About `ma_enrollment`: **the
old code started `garage-ma-enrollment-admission.service` in every generation; the new code
does so only with `"enabled"`.** If this host uses enrollment, add the key and make sure that
unit is installed ([install, step 8](install.md#8-owner-unit-and-drop-ins)).

The old code requires exactly seven keys, and the new code requires the eleven above. The two
files cannot be shared. Each release needs its own copy (see [rollback](#rollback)).

A missing key fails like this:
`exact network-only boot schema required: missing key(s) carrier_image, carrier_mac, install_root, parent_interface (see docs/operations/host-config-migration.md)`.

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

The input manifest `config/audio-boot-inputs.json` now also pins
`garage_audio/audio_recovery.py`, `garage_audio/host_config.py` and `garage_audio/audio_config.py`
(50 files in total). **The manifest's own sha256 therefore changes: update the digest you pin and
pass to `scripts/install-audio-network.py` when you deploy.** After a change to a listed file,
regenerate the manifest with `python3 scripts/gen-audio-boot-inputs.py --write`. CI runs `--check`,
which also prints the number of pinned files.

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
   image = re.search(r"^IMAGE = '(sha256:[0-9a-f]{64})'$", source, re.M).group(1)
   nic = re.search(r"'ip', 'link', 'add', 'link', '([^']+)', 'name', 'ga-lan'", source).group(1)
   config = json.loads(Path('/etc/garage-audio/audio-boot.json').read_text())
   suffix = '/state/ma/settings.json'
   assert config['ma_settings'].endswith(suffix)
   config.update(install_root=config['ma_settings'][:-len(suffix)], parent_interface=nic, carrier_mac=mac,
                 carrier_image=image)
   target = '/root/audio-boot.candidate.json'
   fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
   with os.fdopen(fd, 'w') as out:
       json.dump(config, out, indent=2)
   print('wrote', target)
   EOF
   ```

   The redeploy changes the frozen `compose`, `environment` and `hook` sha256 values and
   the image IDs anyway. Update those as usual. Add `ma_enrollment` if this host uses it, and
   replace `carrier_image` if you will remove the old image.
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

Do this in one maintenance window, in this order. The old code rejects the new file,
and the new code rejects the seven-key file, so the boot configuration and the running
release must change together. `audio-lifecycle.py` re-reads the boot configuration on
every generation: installing the new file while the old release is still running will
fail the next recovery attempt.

1. Stop the owner: `sudo systemctl stop garage-audio-network.service`.
2. Install the new release in the usual way. If you also refresh the network helper under
   `/usr/local/libexec/garage-audio-network`, do that while the service is stopped.
   `scripts/install-audio-network.py` refuses existing targets, so that refresh is a
   manual move-aside of the previous helper, then a run of the installer; keep the
   previous helper so you can restore it.
3. Install the new boot configuration:

   ```sh
   sudo install -m 0600 -o root -g root /root/audio-boot.candidate.json /etc/garage-audio/audio-boot.json
   ```

4. Verify the installed files: `sudo python3 scripts/check-host-config --installed
   --boot-config /etc/garage-audio/audio-boot.json --device-policy /etc/garage-audio/docker-device.json`.
5. Start the owner: `sudo systemctl start garage-audio-network.service`.

Leave the installed enrollment bootstrap and unit untouched (see above). Playback can
resume when the service starts, as usual.

## Agent tuning: what an existing host needs

This release also adds agent tuning (measurement sweeps and corrections through the
device worker, see the [README](../../README.md#agent-tuning)). **Nothing below has been
run on real hardware**, and nothing is done for you: the owner decides each step. If you
skip the optional steps the host plays music as before and every hardware apply and
measurement is refused.

Do all of it with the amplifier at minimum and playback paused, inside the maintenance
window of [Switching over](#switching-over). Details and the key tables are in
[install, step 10](install.md#10-agent-tuning-optional).

1. **Rebuild the images (required on redeploy).** Build the dashboard image first, then
   the audio image on top of it (`BASE_IMAGE=<new dashboard image id>`); the audio image
   contains new worker modules. Put the new ids into `AUDIO_IMAGE` and `DASHBOARD_IMAGE`
   in the frozen environment file, and the image ids and the environment file's sha256
   into `/etc/garage-audio/audio-boot.json`. `compose.audio-hardware.yaml` changed (two
   new read-only mounts), so its sha256 in the boot configuration changes too. If you
   refresh the network helper, give `scripts/install-audio-network.py` the new
   `config/audio-boot-inputs.json` digest. Keep the old image ids, frozen files and
   helper for [rollback](#rollback).
2. **Create the two mount sources (required on redeploy).**

   ```sh
   sudo install -d -o root -g root -m 0755 /etc/garage-audio/tuning
   sudo install -d -o root -g root -m 0755 /var/lib/garage-audio/approvals
   ```

   The worker mounts both directories read-only. Empty means "tuning disabled". What
   Docker does when a source is missing was not tested, so create them.
3. **Tuning policy (optional; this is the switch).** Install
   `/etc/garage-audio/tuning/tuning.json` (root:root 0644) from
   `config/audio-tuning.example.json` and decide `hardware_apply`, `measurement`,
   `confirm_seconds`, `measurement_max_dbfs` and the four `protection` keys. Check it:

   ```sh
   sudo python3 scripts/check-host-config --tuning /etc/garage-audio/tuning/tuning.json
   ```

   A file that exists but is unusable refuses playback (`tuning_policy_invalid`).
   Without the file the default protection still applies: a limiter at −1 dBFS on every
   routed output and, with a sub, a 20 Hz high-pass on it. This changes the compiled
   graph for an existing configuration even if you never enable tuning.
4. **The agent's account.** Confirm that the account running the ops MCP server and the
   agent (`<ops-user>`) is not root, has no `sudo` and is **not in the `docker` group**,
   and cannot write `/etc/garage-audio/tuning`, the approvals directory or the root-owned
   release copy. **Otherwise approval is not independent:** the agent could write its own
   approval record. If that account is in the `docker` group today, remove it before you
   enable `hardware_apply` or `measurement`, or accept that the human step protects
   nothing.
5. **Sub on output 5 (optional).** In `/etc/garage-audio/docker-device.json`, change
   `"outputs": [3, 4]` to `[3, 4, 5]`. The default layout becomes `powered-sub-2.1` with
   an 80 Hz LR4 crossover. Before the first Play: sub gain at minimum, its own low-pass
   at maximum or bypassed, phase 0, auto-standby off. If a saved accepted configuration
   with the stereo layout exists, the worker fails closed until the 2.1 layout is
   proposed and approved through the apply path, or the owner removes the saved state.
6. **Ops server configuration (operator-owned file).** Set `worker.url` (the dashboard on
   host loopback) and `worker.token_file` (the dashboard automation token in a file owned
   by `<ops-user>`, mode 0600), `allow_write: true`, `allow_measure: true`,
   `camilladsp.channels` `{"left": 2, "right": 3, "sub": 4}`, `measurement.record_argv`,
   `measurement.mic`, `measurement.capture_channels`, `measurement.mic_channel` and
   `measurement.calibration.import_dir`. `measurement.play_argv` is unused in worker
   mode and `measurement.loopback` must be null. **Remove `user_confirmed` from any
   client prompt or script:** the argument no longer exists and is rejected as a schema
   error.
7. **Microphone access.** `<ops-user>` needs read access to the microphone's ALSA
   capture node (usually the `audio` group). Do not change the ownership of the
   interface's playback or control nodes.
8. **Each tuning session**, by a person in a host shell, from the root-owned release
   copy:

   ```sh
   sudo scripts/approve-audio-change measure --minutes 30 --max-dbfs -18
   sudo scripts/approve-audio-change apply <proposal id shown on the dashboard>
   ```

To turn tuning off again, set both switches to `false` (or remove `tuning.json`) and run
`sudo scripts/approve-audio-change revoke`.

## Replacing the enrollment bootstrap

Not part of the supported migration. Do it only if you want the new `--root` unit, and
only after the new boot configuration and the new release are already in place.

`scripts/install-ma-enrollment.py` refuses to overwrite an existing unit, tmpfiles file
or bootstrap directory, so the sequence is:

1. Stop `garage-ma-enrollment.service` and `garage-ma-enrollment-admission.service`.
2. Move aside, do not delete, `/etc/systemd/system/garage-ma-enrollment.service`,
   `/etc/tmpfiles.d/garage-ma-enrollment.conf`, and the current bootstrap directory
   under `/usr/local/libexec/garage-ma-enrollment/`.
3. Run `scripts/install-ma-enrollment.py` against the new release and a bootstrap
   inventory that includes `garage_audio/host_config.py`. Never hand-render that unit:
   the installer substitutes `@ENROLLMENT_ROOT@` and `@BOOTSTRAP@`.
4. If you use the admission unit, render it again: its `@BOOTSTRAP@` must be the
   `WorkingDirectory` of the new `garage-ma-enrollment.service`. This one you do render by
   hand ([install, step 8](install.md#8-owner-unit-and-drop-ins)).
5. Reload systemd and start the new unit.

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
same. The tuning directories and `tuning.json` are not read by the previous release and
can stay. If you changed `outputs` to `[3, 4, 5]`, decide whether to change it back; a
saved 2.1 configuration does not match a stereo policy. An enrollment bootstrap that you did not replace stays as it is.
