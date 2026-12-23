# Uninstall the Docker stack

> **Not run on a real host.** This procedure was written by reading the installers
> (`scripts/install-audio-network.py`, `scripts/install-ma-enrollment.py`,
> `scripts/bootstrap-container-audio.py`, `scripts/install.sh`), the shipped units and the
> [install procedure](install.md). No command on this page has been tried on an installation.
> Read each one before you run it.

There is no uninstall script. You remove the parts by hand, in this order:

1. [Stop and disable](#1-stop-and-disable)
2. [Confirm that nothing is left running](#2-confirm-that-nothing-is-left-running)
3. [Remove units and helpers](#3-remove-units-and-helpers)
4. [Remove the Docker objects](#4-remove-the-docker-objects)
5. [Remove state and configuration](#5-remove-state-and-configuration)

Most parts are optional, so some files below will not exist on your host. Skip those. The legacy
native units (generation A) are not covered.

Placeholders: `<PROJECT_NAME>` is `project` in `/etc/garage-audio/audio-boot.json`
(`garage-audio-next` is the only value the code accepts), `<install_root>` is `install_root` in
the same file, and `<release>` is the name you chose for a release directory.

## Before you start

- **Decide what you want to keep.** Steps 4 and 5 delete data for good. Read
  [what to keep for a reinstall](#what-to-keep-for-a-reinstall) and make the backup now.
- **Turn the amplifier down or off.**
- Note the values you need after their files are gone:

  ```sh
  sudo python3 -c 'import json; c = json.load(open("/etc/garage-audio/audio-boot.json")); print(json.dumps({k: c[k] for k in ("project", "install_root", "carrier_mac", "carrier_image", "images", "compose", "environment")}, indent=2))'
  ```

## 1. Stop and disable

Stop the ops MCP server first if you installed it: with write access it can start the audio
service again.

```sh
sudo systemctl disable --now garage-audio-ops-mcp.service    # only if installed
sudo systemctl disable --now garage-audio-network.service
sudo systemctl disable --now garage-audio-status.service     # only if installed
```

Stopping the audio service ends the music and stops all its containers. It can take up to 90
seconds. Always stop the service, not single containers.

If you installed the Music Assistant enrollment units:

```sh
sudo systemctl stop garage-ma-enrollment-admission.service   # cannot be enabled, so only stop
sudo systemctl disable --now garage-ma-enrollment.service
```

If you ran the [dashboard alone](../guides/cli.md#without-a-dac-the-dashboard-alone), stop it with
the `docker compose ... down` command in `DASHBOARD-NEXT-STEPS.md`. Docker restarts that container
at every boot until you do.

## 2. Confirm that nothing is left running

```sh
systemctl is-active garage-audio-network.service             # expect: inactive
sudo docker ps --filter label=garage.audio.generation        # expect: no rows
pgrep -af 'garage_audio.audio_network --guard'               # expect: no output
```

`failed` instead of `inactive` also means stopped, but the last shutdown had a problem.

**Do not continue while the second command lists a container.** First run
`sudo systemctl stop garage-audio-network.service` again. If containers remain although the service
is stopped, stop each one with `sudo docker stop <container id>` and check again.

## 3. Remove units and helpers

**Audio service.** `scripts/install-audio-network.py` writes the unit and one directory. The
drop-ins and the `needrestart` file were copied by hand.

```sh
sudo rm /etc/systemd/system/garage-audio-network.service
sudo rm -r /etc/systemd/system/garage-audio-network.service.d
sudo rm /etc/needrestart/conf.d/90-garage-audio.conf
sudo rm -r /usr/local/libexec/garage-audio-network
```

The directory holds the DHCP hook `dhcp-hook`, `network-entry.py` and a `garage_audio/` package.

**Enrollment units, if installed.** `scripts/install-ma-enrollment.py` writes the service, the
`tmpfiles.d` entry and a directory named after the inventory's digest. The admission unit was
copied by hand.

```sh
sudo rm /etc/systemd/system/garage-ma-enrollment.service
sudo rm /etc/systemd/system/garage-ma-enrollment-admission.service
sudo rm /etc/tmpfiles.d/garage-ma-enrollment.conf
sudo rm -r /usr/local/libexec/garage-ma-enrollment /run/garage-ma-enrollment
```

**Optional units you copied by hand:**

```sh
sudo rm /etc/systemd/system/garage-audio-status.service
sudo rm /etc/systemd/system/garage-audio-ops-mcp.service
sudo rm /etc/polkit-1/rules.d/50-garage-audio-ops-mcp.rules
```

Then reload systemd:

```sh
sudo systemctl daemon-reload
systemctl list-unit-files 'garage-*'                         # expect: none of the units above
```

**DAC permissions.** `scripts/bootstrap-container-audio.py --apply` gave the DAC to the account
`garage-dac` (uid 1002), so other programs cannot use it. To undo that:

```sh
sudo rm /etc/udev/rules.d/99-garage-audio-docker.rules /etc/sysusers.d/garage-audio.conf
sudo udevadm control --reload-rules
```

Unplug the DAC and connect it again, or reboot, so that its device nodes get their normal owner.
`/etc/udev/rules.d/99-garage-audio-dac.rules` belongs to the legacy native units. The bootstrap only
rewrites it if it exists, and keeps the previous version in the directory you passed as `--receipt`.

## 4. Remove the Docker objects

Do not use `docker compose down` with the frozen Compose files: they need values that exist only
while the service runs. Do not use `docker system prune` either: it also removes objects of other
applications. Select by label instead.

**Containers and networks.** List them, check the list, then remove them. Repeat with
`label=com.docker.compose.project=garage-audio-dashboard` if you ran the dashboard alone.

```sh
sudo docker ps --all --filter label=garage.audio.generation
sudo docker ps --all --filter label=com.docker.compose.project=<PROJECT_NAME>
sudo docker rm <container id> ...

sudo docker network ls --filter label=garage.audio.generation
sudo docker network ls --filter label=com.docker.compose.project=<PROJECT_NAME>
sudo docker network rm <network id> ...
```

**Volumes.** The Compose files declare four: `audio-public`, `audio-events`, `audio-pipewire` and
`audio-evidence`. The first three hold only sockets and runtime files. **`audio-evidence` holds the
accepted DSP configuration and the tuning audit log**; save it first if you want them.

```sh
sudo docker volume ls --filter label=com.docker.compose.project=<PROJECT_NAME>
sudo docker volume rm <volume name> ...
```

**Images.** With the tags from the [install procedure](install.md#2-build-the-three-images):

```sh
sudo docker image rm garage-audio-ma:local garage-audio-audio:local garage-audio-dashboard:local
```

Earlier builds have lost their tag but still use disk space. Compare `sudo docker image ls --all`
with the image ids you noted, and remove what belongs to this project by id. The upstream Python and
Music Assistant images stay too; remove them only if nothing else uses them.

## 5. Remove state and configuration

**This cannot be undone.** Look at each directory before you delete it.

| Path | What it holds |
|---|---|
| `/var/lib/garage-audio-network` | Recovery state and the receipts of each start. They include private copies of Music Assistant's `settings.json` |
| `/var/lib/garage-audio` | The DAC lock file and, with agent tuning, the approval records |
| `/etc/garage-audio` | Boot configuration, device policy, tuning policy and `ma-enrollment/` |
| `/opt/garage-audio/releases` | Release copies, each with its `deployment.env`, which may contain API keys |
| `/etc/garage-audio-ops-mcp`, `/var/lib/garage-audio-ops-mcp` | Ops MCP configuration, its tokens, and its backups and correction history |
| `<install_root>/state` | Your data: Music Assistant (with its credentials), dashboard records, the access token and enrollment tokens. Also `music/`, if you kept your music there |
| The `--receipt` directories, for example `/root/garage-audio-receipts` | What the device bootstrap found and replaced |

```sh
sudo rm -r /var/lib/garage-audio-network /var/lib/garage-audio
sudo rm -r /etc/garage-audio
sudo rm -r /opt/garage-audio/releases
sudo rm -r /etc/garage-audio-ops-mcp /var/lib/garage-audio-ops-mcp
```

`GARAGE_MUSIC_DIR` and the other state directories in `deployment.env` may point outside
`<install_root>`. Check them, **move your music away if it is inside**, and only then remove
`<install_root>/state`.

**Accounts.** The bootstrap created the user `garage-dac` (uid 1002) and the group `garage-control`
(gid 1003). If nothing else uses them:

```sh
sudo userdel garage-dac
sudo groupdel garage-control
```

**What `scripts/install.sh` made.** It runs as an ordinary user and writes nothing in system
directories. Delete the setup directory (`./garage-audio-setup`, or the one you named with
`--output`), the virtual environment you named with `--venv`, and the checkout.

**Outside this host:**

- Delete the DHCP reservation for the carrier's MAC address on your router, if you made one.
- If you continue to use this Music Assistant data elsewhere, revoke the access tokens you made for
  Garage Audio, and set its stream and web server addresses again: the audio service changes them at
  every start.
- Remove the Garage Audio entries from your MCP clients.

`/run/garage-audio-lifecycle.lock` and `/run/garage-audio-carrier.lock` are empty lock files. They
disappear at the next reboot.

## What to keep for a reinstall

| Keep | How |
|---|---|
| Rooms, measurements, listening profiles, host policies and, if you ask for it, the accepted DSP configuration | `garage-audio backup`. See [backup and restore](backup-restore.md), which also lists what it leaves out |
| Music Assistant's data, including the Spotify Connect login | Not in that backup. Copy `<install_root>/state/ma` while the service is stopped. **It contains credentials** |
| Your music | Move it yourself |
| `carrier_mac` | In the boot configuration, and so in the backup. With the same value, a DHCP reservation still matches |

To reinstall the service but keep your data, do steps 1 to 3 and leave steps 4 and 5 out. Step 3 is
needed because both installers refuse to run while their earlier files exist. They never overwrite
or repair an installation.

Then follow the [install procedure](install.md) from the start.
