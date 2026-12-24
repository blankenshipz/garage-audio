# Deployment and operations

How to run Garage Audio on your own Linux host for the long term: pin the DAC, keep the service's stop behaviour intact,
upgrade with a way back, reach it remotely, and check it without disturbing the music.

> **Status:** written by reading the source and the shipped unit files. The two JSON templates were checked with the real
> validators. **No command that needs root, Docker, systemd, Tailscale or a DAC was run for this page**, and nobody has
> completed the full installation on a second host. Read [the known gaps](../operations/install.md#known-gaps) before you plan
> a date.

This page does not replace the [install procedure](../operations/install.md). It says what to get right around it.

| You want to | Go to |
|---|---|
| Know whether your host is suitable | [Host prerequisites](#host-prerequisites) |
| Fill in the two host files | [Pin your USB DAC and host](#pin-your-usb-dac-and-host) |
| Understand why the service stays stopped | [Why the unit has `Restart=no`](#why-the-unit-has-restartno) |
| Upgrade, or prepare for going back | [Release upgrades](#release-upgrades) |
| Use it from another place | [Remote access over Tailscale](#remote-access-over-tailscale) |
| See whether all is well | [Routine health checks](#routine-health-checks) |

| Template | For |
|---|---|
| [`audio-boot.example.json`](../../examples/deploy/audio-boot.example.json) | `/etc/garage-audio/audio-boot.json` |
| [`docker-device.example.json`](../../examples/deploy/docker-device.example.json) | `/etc/garage-audio/docker-device.json`, for a generic USB DAC with left, right and a powered sub |
| [`ROLLBACK.example.md`](../../examples/deploy/ROLLBACK.example.md) | Your rollback runbook, filled in before each upgrade |

Placeholders: `192.0.2.10` is the host's LAN address, `<user>@<audio-host>` an SSH target, `/srv/garage-audio` the install
root, and `<release>` the name you choose for one immutable copy of the source.

## Host prerequisites

| Need | Detail |
|---|---|
| **Linux x86_64 with systemd and root** | arm64 does not work: the CamillaDSP binary in the images is [amd64 only](../operations/porting.md#amd64-only) |
| **Docker Engine with Compose** | Rootful: [a negative `oom_score_adj`](../audio-recovery.md#resource-protection-and-its-limits) needs it. The Compose files use `!reset` and `!override`. The repository does not state a minimum version |
| **Host commands** | `ip`, `nsenter`, `nft`, `busybox`, `tcpdump`, `fuser`, `udevadm`, `systemd-sysusers` and `/usr/bin/python3` |
| **Python 3.13 or newer** | For the `garage-audio` command |
| **A USB DAC that ALSA sees** | 2 to 32 channels, 44.1 to 192 kHz; prefer 48 kHz. Only the Behringer UMC1820 has been used on real hardware |
| **Nobody else uses that DAC** | A desktop PipeWire or PulseAudio that holds it blocks the setup |
| **A wired LAN port** | The audio system is a second device on your network, with its own MAC address and its own DHCP lease |
| **Free ids** | Uid 1002 must be free. Uid 1000 owns the state ([details](../operations/porting.md#fixed-uids-and-gids-1000-to-1003)) |

Check most of it without changing anything:

```sh
garage-audio doctor --phase preinstall
```

**Isolation.** Keep the dashboard, the status page and the MCP servers on loopback or a private network. The one part that has to
be on the LAN is the speaker itself: Spotify finds it by mDNS, so the phone must be on the same network. No part belongs on the
internet.

## Pin your USB DAC and host

Two root-owned files bind the installation to your host. Nothing in them has a silent default for your hardware, and nothing is
filled in by discovery: a DAC that does not match is refused.

| File | Owner, mode | What it fixes |
|---|---|---|
| `/etc/garage-audio/audio-boot.json` | root, **0600** | The frozen Compose files, environment file and DHCP hook with their sha256, the image ids, install root, network interface and carrier MAC |
| `/etc/garage-audio/docker-device.json` | root, **0444** | The one DAC that may be opened, its format, and which output feeds which speaker |

The loader enforces this. The boot file may have no group or world permission at all. The device policy may be read by everyone, but
not written by group or others.

### Boot configuration

Start from the [template](../../examples/deploy/audio-boot.example.json), or let `garage-audio init` write a candidate that already
has your install root, interface and a generated carrier MAC ([`init`](cli.md#init)).

- Eleven keys are required. `ma_enrollment`, `carrier_network` and `notify_hook` are optional, and the template shows their
  defaults. **Any other key is refused**, also a comment. Older releases may refuse the last two.
- `ma_settings` must be `install_root` followed by `/state/ma/settings.json`.
- Images are local `sha256:` ids, never tags. Use the audio image id for the three `audio-*` roles, and normally for `carrier_image`.
- The same ids belong in the frozen environment file.

What each value may look like, and each error message: [porting](../operations/porting.md#the-boot-configuration-at-a-glance). The
frozen files themselves are [install step 7](../operations/install.md#7-frozen-inputs-and-boot-configuration).

### Device policy

A version 1 policy is only for the UMC1820. **Every other DAC needs version 2**, which the
[template](../../examples/deploy/docker-device.example.json) uses. It has the values of the built-in profile
`generic-usb-multichannel`:

| Field | Template | Replace with |
|---|---|---|
| `vendor`, `product` | `<VID>`, `<PID>` | The USB ids, four lower-case hex digits each |
| `alsa_card` | `<CARD>` | The ALSA card id |
| `serial` | `<SERIAL>` | Your unit's serial. Without a usable one, bind the [USB port](../hardware-profiles.md#serial-number-or-usb-port) instead |
| `capabilities` | 8 channels, `S32_LE`, 48000 | **One real mode of your DAC.** All three must match together |
| `outputs` | `[1, 2, 3]` | Left, right, sub, counted from 1. Three outputs mean 2.1. Two are stereo; four also need a `layout` |

Read the real values from the DAC. This needs no root and plays nothing:

```sh
python3 scripts/bootstrap-container-audio.py --inspect
```

**Let the bootstrap write the installed file.** The policy alone is not enough: the DAC also needs its udev rule, the `garage-dac`
account and a lock file, and the bootstrap makes all of them from the same values. Without `--apply` it only compares your
description with the DAC:

```sh
python3 scripts/bootstrap-container-audio.py --serial <SERIAL> \
  --vendor <VID> --product <PID> --card-id <CARD> \
  --channels 8 --format S32_LE --rate 48000 --outputs 1,2,3
```

Then apply it as in [install step 5c](../operations/install.md#5c-apply), with the amplifier off. Use the template to review and plan,
and to compare with the result.

### Check the candidates

```sh
python3 scripts/check-host-config \
  --boot-config /path/to/audio-boot.json --device-policy /path/to/docker-device.json
```

It uses the validators of the service, changes nothing, and prints key names but never values. **An unedited template fails, on
purpose**, so that a copy cannot start the service by accident:

```text
FAIL boot config examples/deploy/audio-boot.example.json: ValueError: install_root: absolute path without trailing slash required
FAIL device policy examples/deploy/docker-device.example.json: ValueError: identity.vendor: four lower-case hex digits required
```

It stops at the first problem in each file, so repeat it until both lines start with `ok`. Then install the boot configuration and
check the installed files, now including owner and mode:

```sh
sudo install -d -o root -g root -m 0755 /etc/garage-audio
sudo install -o root -g root -m 0600 /path/to/audio-boot.json /etc/garage-audio/audio-boot.json
sudo python3 scripts/check-host-config --installed \
  --boot-config /etc/garage-audio/audio-boot.json --device-policy /etc/garage-audio/docker-device.json
```

**`ok` is about form, not about your host.** The command does not check that the images exist, that each sha256 matches its file, or
that the DAC is attached. In particular, it accepts a sha256 that still holds a placeholder. The service checks the images and
files at every start.

## Why the unit has `Restart=no`

`garage-audio-network.service` is the supervisor of the whole audio stack. It retries what is worth retrying by itself, and its exit
status says whether systemd may help:

| What happened | Who acts | Exit |
|---|---|---|
| No DHCP lease, or the DAC is off at the start | The service waits and retries without a limit | None |
| Container crash, stalled guard, driver timeout, changed address | The service retries after 5, 30 and 120 seconds | **1** when the retries are used up |
| Docker, network or name resolution not ready yet | The same three retries | **75** when they are used up |
| Security, ownership, DAC identity, permission or policy problem, or anything unknown | **A person** | **1** at once |

- **The base unit has `Restart=no`.** Exit 1 stays stopped.
- **The recovery drop-in adds `RestartForceExitStatus=75`**, so systemd restarts only that status: after 60 seconds, and at most 4
  starts in 30 minutes. It does not change `Restart=no`.

**Never override this with `Restart=always` or `Restart=on-failure`**, in a drop-in, with a watchdog script or through an agent.
systemd sees only "exit 1". It cannot tell a harmless timeout from a changed DAC or a foreign device that holds the MAC address. A
blind restart would repeat the fault and could play sound each time, because Spotify can resume by itself. The containers
have `restart: "no"` for the same reason; never start one by hand.

Check what is installed:

```sh
systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus
```

Expect `Restart=no` and `RestartForceExitStatus=75`. Some early versions of the base unit had `Restart=on-failure`; replace such a
unit. The full reasoning: [audio recovery](../audio-recovery.md#why-systemd-restart-is-not-the-safety-net).

After exit 1, find the cause, then start the service **once**. [Troubleshooting](troubleshooting.md) lists the messages.

## Release upgrades

An upgrade is a new release directory next to the old one, and a boot configuration that points to it. Never edit a release in place:
its files are pinned by sha256, and the next start would refuse them. The old directory, the old images and the backup are your way
back.

### 1. Prepare while the music plays

1. Read the [changelog](../../CHANGELOG.md) and [host configuration migration](../operations/host-config-migration.md).
2. **Give the running images a second name.** A new build moves the `:local` tag, and an image without a tag is what a cleanup removes
   first. In a root shell (`sudo -i`):

   ```sh
   PRIOR=<prior-release>
   BACKUP=<BACKUP_DIR>          # a new directory, for example below /root
   umask 077
   install -d -o root -g root -m 0700 "$BACKUP" "$BACKUP/systemd" "$BACKUP/libexec"
   python3 -c 'import json; c = json.load(open("/etc/garage-audio/audio-boot.json")); print("\n".join(sorted({c["carrier_image"], *c["images"].values()})))' > "$BACKUP/images.txt"

   n=0; tags=
   while read -r image; do
     n=$((n + 1)); tag="garage-audio-rollback:$PRIOR-$n"
     docker image tag "$image" "$tag" && tags="$tags $tag"
   done < "$BACKUP/images.txt"
   docker image save --output "$BACKUP/images.tar" $tags
   ```

   This covers all roles, **including the carrier and the patched Music Assistant image**. No registry has them, and a rebuild gives a
   different id. The file is several gigabytes.
3. [Build the new images](../operations/install.md#2-build-the-three-images) and note their ids.
4. Create the new directory `/opt/garage-audio/releases/<new-release>`
   ([install steps 7 and 8](../operations/install.md#7-frozen-inputs-and-boot-configuration)). Its `garage_audio/` package also needs
   `hardware_profile.py`, which the file list in step 8 leaves out: `audio_device.py` imports it.
5. Write the new boot configuration as a candidate outside `/etc/garage-audio`, and check it with `check-host-config` from the **new**
   checkout.
6. Copy [`ROLLBACK.example.md`](../../examples/deploy/ROLLBACK.example.md) to `<BACKUP_DIR>/ROLLBACK.md` and fill in the record.

### 2. Stop and back up

Turn the amplifier down. In the same root shell:

```sh
systemctl stop garage-audio-network.service
docker ps --filter label=garage.audio.generation          # expect: no rows

/path/to/.venv/bin/garage-audio backup --state /srv/garage-audio/state/dashboard/data --output "$BACKUP"
cp -a /srv/garage-audio/state/ma "$BACKUP/ma"
cp -a /etc/garage-audio "$BACKUP/etc-garage-audio"
cp -a /etc/systemd/system/garage-audio-network.service /etc/systemd/system/garage-audio-network.service.d "$BACKUP/systemd/"
cp -a /usr/local/libexec/garage-audio-network "$BACKUP/libexec/"
find "/opt/garage-audio/releases/$PRIOR" -type f -exec sha256sum {} + > "$BACKUP/release.sha256"
```

| Part | Why it is separate |
|---|---|
| `garage-audio backup` | Rooms, measurements and profiles, checked with `garage-audio backup verify`. It leaves out Music Assistant, credentials, units and images ([what is in it](../operations/backup-restore.md#what-is-in-a-backup)) |
| `ma` | Music Assistant's accounts, queues and Spotify login. Copy it only while the service is stopped |
| `etc-garage-audio`, `systemd`, `libexec` | The exact host files that the prior release ran with |
| `release.sha256` | Shows later that nobody changed the prior release |

To save the accepted DSP configuration too, add [`--worker-evidence`](../operations/backup-restore.md#making-a-backup).

**This directory holds credentials.** Keep it root-only, and keep a second copy on another machine, encrypted.

### 3. Switch over

1. **Only if the network helper changed:** its installer refuses to run while earlier files exist. Move
   `/usr/local/libexec/garage-audio-network` and the base unit into a directory below `<BACKUP_DIR>`, then do
   [install step 6](../operations/install.md#6-install-the-network-helper). The DHCP hook may then have a new sha256.
2. Install the new boot configuration with mode 0600, and set the new release in `ExecStart` of the
   [recovery drop-in](../operations/install.md#8-owner-unit-and-drop-ins). **These two change together**: one release cannot always read
   the configuration of another.
3. Run `systemctl daemon-reload`, then `check-host-config --installed` from the new checkout.
4. Start once, with the amplifier still down: `systemctl start garage-audio-network.service`.
5. Do the [health checks](#routine-health-checks), then play something at a low volume and listen to every speaker.

### 4. Go back if you have to

Follow your `ROLLBACK.md`. Decide by the state, not by impatience: `waiting_for_dhcp` and `waiting_for_device` are not faults of the
release. The steps in short: keep the evidence, stop, check the old images, put the old configuration, unit and helper back, check with
the **old** checkout, start once.

- **`scripts/rollback` and `scripts/admin-dac-rollback` are not for this stack.** They belong to the legacy native installation.
- [`docker-rollback.md`](../docker-rollback.md) is the contract of the reference host, not a procedure to replay.
- If the wiring changed, copying the old device policy back is not enough and can destroy a tweeter. Use
  [changing the speaker layout](../hardware-profiles.md#changing-the-speaker-layout).

Keep the prior release, its images and the backup until the new one has survived a reboot and some days of normal use. Then remove old
images one by one, by id.

### Never prune a shared audio host blindly

Do not run `docker system prune`, `docker image prune --all` or `docker volume prune` here:

- **While the service is stopped, nothing protects its containers.** `docker system prune` removes every stopped container, unused
  network and untagged image. With `--all` it also removes each image that no container uses.
- **After an upgrade, no container uses the old images.** The service removes the stopped containers of earlier runs at its next start.
  So `--all` deletes exactly the images you need to go back.
- **The service never downloads an image.** Without them, neither release starts.
- **`docker volume prune --all` can delete the `audio-evidence` volume** with the accepted DSP configuration, and a prune also reaches the
  objects of every other application on the host.

Look first with `sudo docker system df`, and see [the disk fills up](everyday-operations.md#the-disk-fills-up).

## Remote access over Tailscale

The rule: **services listen on loopback, and you travel to them.** Tailscale makes the host reachable for your own devices; SSH carries
the rest. The project does not install or configure Tailscale.

### SSH tunnel (recommended)

It changes nothing on the audio host. With Tailscale SSH, or an ordinary SSH key, run this on your computer:

```sh
ssh -N -L 8098:127.0.0.1:8098 <user>@<audio-host>
```

Then open `http://127.0.0.1:8098` and enter the dashboard token. Keep the local port 8098: the dashboard accepts only the exact
`host:port` values in `GARAGE_APP_AUTHORITIES`, and the example has this one. For the [status page](cli.md#status-page), use port 8099
in the same way.

**An AI agent needs no port at all:** the MCP server runs over SSH stdio, with a
[ready template](mcp-client-setup.md#remote-over-ssh-or-tailscale).

### What the dashboard publishes

`compose.dashboard.yaml` publishes port 8098 on loopback **and on the address in `GARAGE_LAN_IP`**. That variable is required, so there is
no loopback-only setting in the shipped file. To limit the second address:

- **Set `GARAGE_TRUSTED_LAN_AUTHORITY=` to an empty value.** Otherwise everybody on that network can open a view-only session without the
  token, read your data and stop the music.
- Or set `GARAGE_LAN_IP` to the host's tailnet address and list it with its port in `GARAGE_APP_AUTHORITIES`. Then the dashboard is not on
  the LAN, and tailnet addresses always need the token. The address must exist before the service starts, so test a reboot.

Both belong in the frozen environment file: put it in a new release directory, and update its path and sha256 in the boot configuration.

### Tailscale Serve, never Funnel

`tailscale serve --bg 8098` gives the dashboard an HTTPS name inside your tailnet. It needs preparation: the name must be in
`GARAGE_APP_AUTHORITIES` and `GARAGE_APP_HTTPS_AUTHORITIES`, and **the shipped Compose file does not pass the second variable on**. You
have to add that line to your frozen copy and update its sha256. See
[Tailscale, hostnames and HTTPS](../dashboard.md#tailscale-hostnames-and-https).

**Never use Tailscale Funnel, a router port forward or another public tunnel.** Those put the dashboard on the internet, which it is not
made for.

### What must stay private

| Never publish, proxy or forward | Why |
|---|---|
| CamillaDSP websocket (TCP 1234), Soloist's control port, the PipeWire socket | [No login](../../SECURITY.md#do-not-publish-control-sockets), and they control the signal to your amplifier |
| The worker's control socket in the `audio-public` volume | It is for the dashboard only |
| The Docker socket | Whoever reaches it is root on the host |
| MCP over HTTP (8766 and 8770) | A token is required, but there is no TLS. Use the SSH tunnel |

Limit in your tailnet's access rules who reaches the audio host. Give agents an account without `sudo` and outside the `docker` group. More:
[which address to listen on](../../SECURITY.md#which-address-to-listen-on).

## Routine health checks

These only read. They open no sound device and can run while music plays.

**1. Is the service running?** The recorded state below does not prove it.

```sh
systemctl is-active garage-audio-network.service
```

**2. What state did it record?**

```sh
sudo PYTHONPATH=/opt/garage-audio/releases/<release> python3 -B -m garage_audio.audio_recovery status
```

A healthy host shows this, among other lines:

```text
state: ready
retries: 0
retries remaining: 3
heartbeat age (s): 0.63
```

| Look at | Healthy | Otherwise |
|---|---|---|
| `state` | `ready` | [What each state means](everyday-operations.md#reading-the-status-page). Do not restart in `backoff` or a `waiting_for_...` state |
| `retries` | `0` | The number of recoveries since the service was started. With `ready`, it has recovered, and the number can stay for days. Find the cause if it grows |
| `heartbeat age` | A few seconds, below the 12-second default tolerance | The guard is slow: look for memory, CPU or disk pressure |

`ready` does not prove that Spotify is logged in, or that you hear anything. For a script, add `--json`. For a page that works while the
dashboard is down, use `garage-audio status-page`.

**3. Is the right DAC attached?** From a checkout, compare it with the installed policy:

```sh
python3 scripts/bootstrap-container-audio.py --policy /etc/garage-audio/docker-device.json
ls -ln /dev/snd/
```

The first prints JSON with `"inspect_only": true`, or says what differs. In the second, the DAC's playback and control nodes belong to
`1002 1003` with mode `crw-------`. **Never add `--apply` for a check.** A DAC that was switched off while the service ran can leave the state
at `ready`, so this is worth a look when Play is refused.

**4. Is anything else wrong?**

```sh
sudo "$(command -v garage-audio)" doctor --phase running
curl -fsS http://127.0.0.1:8098/healthz
journalctl -u garage-audio-network.service -n 50 --no-pager
sudo docker system df
```

`doctor` exits with 1 only for a real failure and names the fix. `/healthz` says only that the dashboard answers.

| When | Do |
|---|---|
| Weekly, or after a network change | Checks 1 and 2 |
| After moving a cable or replugging the DAC | Check 3 |
| Monthly | All four, and `garage-audio backup` with a copy on another machine |
| After an update of the operating system | Checks 1 and 2, and install the [needrestart exception](troubleshooting.md#the-owner-was-restarted-by-a-package-upgrade) if it is missing |

**Not for a routine check:** restarting the service, `docker restart`, test tones, or `aplay` and `speaker-test` on the DAC. They interrupt
the music, make sound, or break the ownership of the device.

## Related

- [Install procedure](../operations/install.md), [porting](../operations/porting.md) and [uninstall](../operations/uninstall.md)
- [Everyday operations](everyday-operations.md): router restart, power cut, full disk
- [Troubleshooting](troubleshooting.md) and [audio recovery](../audio-recovery.md)
- [Backup and restore](../operations/backup-restore.md)
- [Safety invariants](safety-invariants.md) and the [security policy](../../SECURITY.md)
