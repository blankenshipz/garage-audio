# Linux audio host tuning and 24/7 reliability guide

How to turn an Ubuntu or Debian mini-PC, or a Raspberry Pi used as a separate player, into an audio host that stays quiet, stable and
recoverable for months.

> **Two kinds of advice.** Text marked **Generic Linux** is common practice for any audio host. Text marked **Garage Audio** describes
> what this repository does, checked against its source. The host changes on this page were not tested on a reference host. They make
> dropouts less likely; nothing here can promise that there will be none.

**Using a Raspberry Pi?** The full Garage Audio stack needs x86_64 and [does not run on a Pi](operations/porting.md#amd64-only). The generic
advice still helps a Pi that is a separate player. See the [FAQ](FAQ_AND_DECISION_GUIDE.md#do-i-need-a-dedicated-linux-pc-or-does-a-raspberry-pi-45-work).

## Start here

Do the first five for any host. Leave the last two until you have measured a problem.

| Priority | Do this | It prevents |
|---|---|---|
| 1 | [Give the DAC its own USB port](#usb-hubs-and-irqs) | Dropouts from hubs, webcams and disks |
| 2 | [Keep the DAC awake](#keep-the-usb-dac-awake) | Clicks and disconnects from USB power saving |
| 3 | [Pin the DAC by identity](#pin-the-dac-by-identity) | Sound on the wrong device after a reboot |
| 4 | [Limit logs and watch the disk](#logs-and-disk-space) | A full disk after months of uptime |
| 5 | [Prepare the way back](#upgrades-backups-and-rollback) | An upgrade that you cannot undo |
| 6 | [Set the CPU governor](#cpu-governor) | Dropouts from slow clock changes |
| 7 | [Allow real-time scheduling](#real-time-scheduling) | Dropouts when other programs are busy |

**Before any change:** turn the amplifier off, change one thing at a time, and write down the old value. Starting
`garage-audio-network.service` [can make sound](audio-recovery.md#startup-sound-risk-important-activation-prerequisite), because Spotify can
resume by itself.

## Find the cause first

An *xrun* means that the program missed its deadline to fill or empty the sound buffer. You may hear a click or a gap. USB errors, weak
Wi-Fi and clipping can sound the same, and need a different fix.

These commands only read:

```sh
cat /proc/asound/cards                                  # which sound cards exist
lsusb -t                                                # which devices share a USB bus
cat /proc/pressure/cpu /proc/pressure/memory /proc/pressure/io
sudo journalctl -k -b --no-pager | grep -iE 'usb|xhci|under-?voltage' | tail -40
df -h / /var; df -i / /var                              # space, and number of files
```

| You see | Look at |
|---|---|
| USB disconnects, resets or `xhci` errors | Cable, port, hub, power supply |
| CPU or I/O pressure during a dropout | The other programs on the host, then the governor |
| Memory pressure or swapping | Too little RAM, or a program without a limit |
| Nothing on the host | [Network and Wi-Fi](guides/network-audio-and-wifi-tuning.md), then [what you hear](guides/sound-troubleshooting.md) |

**Garage Audio:** CamillaDSP works in chunks of 1024 frames at 48 kHz, about 21 ms each. This is a music system, not a low-latency studio
setup, so a stable USB path usually matters more than a real-time kernel. Do not run `aplay` or `speaker-test` on its DAC: the audio worker
must be the only user. If playback stopped, read the [fault code](guides/troubleshooting.md#playback-fault-codes) first.

## USB hubs and IRQs

**Generic Linux**

- Plug the DAC straight into the computer, with a short, good cable that cannot be pulled by accident.
- Keep webcams, USB disks and Wi-Fi sticks off its hub, and off its controller if you can. `lsusb -t` shows the tree. Two sockets next to
  each other can share a controller.
- If you must use a hub, choose a powered one and give it to the DAC alone.
- Leave IRQ settings alone at first. `grep -i xhci /proc/interrupts` shows how the load is spread. Pinning IRQs or isolating CPU cores
  by hand is easy to get wrong, and is lost or out of date after a hardware change.
- On a Raspberry Pi, use the recommended power supply. `vcgencmd get_throttled` should print `throttled=0x0`; other values report low
  voltage or throttling, now or since boot.

**Garage Audio:** if the policy identifies the DAC by USB port, moving it or changing a hub
[stops playback until you repeat the setup](hardware-profiles.md#serial-number-or-usb-port).

## Keep the USB DAC awake

**Generic Linux.** Linux normally leaves autosuspend off for a DAC, but TLP, `powertop --auto-tune` or a distribution rule can turn it on.
Look before you add a rule:

```sh
for d in /sys/bus/usb/devices/*/idVendor; do
  p=${d%/idVendor}
  echo "$(cat "$p/idVendor"):$(cat "$p/idProduct") $(cat "$p/power/control") $(cat "$p/product" 2>/dev/null)"
done
```

`on` means that the device stays awake. `auto` means that it may be suspended. For `auto`, create
`/etc/udev/rules.d/90-usb-dac-power.rules` with your DAC's ids instead of the placeholders:

```text
ACTION=="add|change", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="<VID>", ATTR{idProduct}=="<PID>", TEST=="power/control", ATTR{power/control}="on"
```

With the amplifier off and the audio service stopped, load the rule, unplug the DAC and plug it in again. Then repeat the check:

```sh
sudo udevadm control --reload-rules
```

If you use TLP, also add the DAC to `USB_DENYLIST` in its configuration, because it can change the value later.

This does not cure every click. Some DACs mute themselves or switch a relay when a stream starts or stops.

**Garage Audio** does not manage USB power, so this rule is yours. The bootstrap writes a different rule,
`/etc/udev/rules.d/99-garage-audio-docker.rules`, for the owner and mode of the DAC's sound nodes. **Do not edit that one or reuse its
name.**

## Pin the DAC by identity

**Generic Linux.** Card numbers such as `hw:1,0` can change at every boot. In your own ALSA configuration, use the card id from
`/proc/asound/cards`:

```text
hw:CARD=<CARD>,DEV=0
```

`ls -l /dev/snd/by-id/` helps to recognise a DAC. Those links point to the card's *control* device, so they are not a playback name.

**Garage Audio does not use `by-id` or a card number.** At every start it looks for the exact DAC that the policy describes, and refuses
a device that does not match. It never falls back to another card. Two root-owned files are involved:

| File | Mode | What it pins |
|---|---|---|
| `/etc/garage-audio/docker-device.json` | 0444 | **The DAC** |
| `/etc/garage-audio/audio-boot.json` | 0600 | **The release and the host**: `compose`, `environment` and `hook` with their sha256, `images`, `install_root`, `parent_interface`, `carrier_mac` and more. **Nothing about the DAC** |

A version 2 policy, for any DAC except the built-in UMC1820 case, has these fields:

| Field | Meaning |
|---|---|
| `identity.vendor`, `identity.product` | USB ids, four lower-case hex digits each |
| `identity.serial` | The DAC's serial number. Preferred |
| `identity.binding` | Instead of `serial`: `{"kind": "usb-port", "path": "1-2.3"}` |
| `identity.alsa_card`, `identity.pcm` | Card id and playback device number |
| `capabilities` | `channels`, `format` and `samplerate`, which must be one real mode of the DAC |
| `outputs` | Outputs counted from 1: left, right, then sub. **Four outputs also need a `layout`** |

Read the values, without root and without sound:

```sh
python3 scripts/bootstrap-container-audio.py --inspect
```

Then follow [set up your DAC](hardware-profiles.md#set-up-your-dac). Let the bootstrap write the policy, because it also makes the udev rule,
the `garage-dac` account and the lock file. Templates: [device policy](../examples/deploy/docker-device.example.json) and
[boot configuration](../examples/deploy/audio-boot.example.json). **Never copy `outputs` from another system:** a wrong order can send bass
to a tweeter.

## CPU governor

**Generic Linux.** See what you have:

```sh
cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_driver
cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_available_governors
cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor
```

| Governor | Use it when |
|---|---|
| `schedutil` | Your default, if it is offered. It follows the load, with less heat |
| `performance` | You measured dropouts that go away with it, and the cooling is good enough |
| `powersave` | With `intel_pstate` or `amd-pstate-epp` in active mode it still follows the load, and is a normal default. With most other drivers it stays at the lowest speed: avoid it |

To try `performance` until the next reboot:

```sh
echo performance | sudo tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor
```

If it helps, make it permanent with one tool only: your distribution's `cpupower` service, TLP or `power-profiles-daemon`. Two of them
overwrite each other. A hot garage can make a fanless PC throttle, so check the temperature in summer, and see the
[rack thermal guide](guides/amp-rack-thermal-and-power-guide.md).

A headless host should never sleep. This blocks suspend and hibernation:

```sh
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
```

**Garage Audio** does not change the governor or the sleep settings.

## Real-time scheduling

The setting depends on **how the program is started**. A line in `limits.conf` does nothing for a system service or a container.

| Started by | Where the limit comes from |
|---|---|
| A login session | PAM: `/etc/security/limits.d/` |
| A systemd system service | The unit: `LimitRTPRIO=` and `LimitMEMLOCK=` |
| Docker | The container's own `ulimits` and capabilities |

A limit is only a permission. The program must also ask for real-time priority.

### Login sessions

**Generic Linux**, for a player that you run yourself. Create `/etc/security/limits.d/95-audio.conf`:

```text
@audio   -   rtprio    90
@audio   -   memlock   524288
```

`memlock` is in KiB, so this is 512 MiB. Many guides use `unlimited`, which lets one faulty program lock all your memory. Add the player's
account to the group with `sudo usermod -aG audio <user>`, log in again, and check with `ulimit -r` and `ulimit -l`.

### systemd services

**Generic Linux**, as a drop-in for your own player's unit (`sudo systemctl edit <player>.service`):

```ini
[Service]
LimitRTPRIO=90
LimitMEMLOCK=512M
```

Restart that player, then check with `systemctl show <player>.service -p LimitRTPRIO -p LimitMEMLOCK`. Avoid
`CPUSchedulingPolicy=fifo` for a whole service: it also raises threads that do not need it, and a busy loop can starve the host.

### Docker

**Generic Linux**, in the Compose file of another audio container:

```yaml
services:
  player:
    ulimits:
      rtprio: 90
      memlock: 536870912   # bytes
```

Some programs also need `cap_add: [SYS_NICE]`. You do not need `privileged: true` for this.

**Do not add this to the Garage Audio containers:**

- They drop all capabilities. **The start is refused if the DAC worker has any `cap_add`** or is privileged.
- The Compose files are pinned by sha256, so an edited file is refused too.
- They set no real-time limits, and the project has not tested any. PipeWire's real-time module is loaded as optional, so do not assume
  that it gets a higher priority.
- The worker runs as uid 1002 and is the only owner of the DAC's nodes. The `audio` group plays no part, so adding yourself to it repairs
  nothing.

**What Garage Audio offers instead** is protection under load:

- The long-running containers have `oom_score_adj: -800`, so the kernel ends most other programs first when memory runs out.
- An [example drop-in](../config/system/garage-audio-network.service.d-resource-protection.conf.example) gives the supervising service memory,
  CPU and I/O priority. You install it by hand, and it does **not** cover the containers.
  See [resource protection](audio-recovery.md#resource-protection-and-its-limits).
- Limit the *other* programs on the host, for example with `MemoryMax=` or a container memory limit.

## Logs and disk space

### Docker logs

**Generic Linux.** Docker's default `json-file` log has no size limit. **Garage Audio** sets none in its Compose files either, so set it for
the whole host. If `/etc/docker/daemon.json` exists, add these keys to it instead of replacing it:

```json
{
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "10m",
    "max-file": "3"
  }
}
```

That is at most about 30 MB for each container. The values must be strings. Check the file while the music plays (Docker 23 or newer):

```sh
sudo dockerd --validate --config-file=/etc/docker/daemon.json
```

**Restarting Docker interrupts its containers**, so pick a quiet moment and turn the amplifier off. Save any container logs that you still
need. Then:

```sh
sudo systemctl stop garage-audio-network.service
sudo systemctl restart docker.service
sudo systemctl start garage-audio-network.service
```

The setting applies only to **new** containers. Garage Audio creates new ones at every start; recreate your other containers yourself. Check
the result:

```sh
sudo docker ps -q | xargs -r sudo docker inspect --format '{{.Name}} {{json .HostConfig.LogConfig}}'
```

### System journal

**Generic Linux.** Create `/etc/systemd/journald.conf.d/size.conf`, then run `sudo systemctl restart systemd-journald`:

```ini
[Journal]
SystemMaxUse=500M
```

### What to check each month

```sh
df -h / /var; df -i / /var
sudo docker system df
journalctl --disk-usage
sudo du -sh /var/lib/garage-audio-network
```

**Garage Audio** cleans up its own start records and the stopped containers of earlier runs, but only at the next start. It does **not**
remove old images, measurements, backups or the `audio-evidence` volume. See
[the disk fills up](guides/everyday-operations.md#the-disk-fills-up).

**Never put `docker system prune`, `docker image prune --all` or `docker volume prune` in a cron job here.** The images were built on this
host and are never downloaded, so a prune can delete the ones you need to start or to go back.
[Why, and what to do instead](guides/deployment-and-operations.md#never-prune-a-shared-audio-host-blindly).

## Why the service has `Restart=no`

For most services, `Restart=always` is good for uptime. For one that controls an amplifier, a blind restart can repeat a fault, and play
sound each time.

**Garage Audio** decides by the cause:

| Cause | What happens |
|---|---|
| DAC absent at the start, or no DHCP lease | It waits and tries again, without a limit |
| A container crash, a stalled guard or a timeout | It tries again after 5, 30 and 120 seconds, then exits with 1 |
| Docker or the network is not ready yet | The same three tries, then exit 75. With the recovery drop-in, systemd starts it again after 60 seconds, at most 4 starts in 30 minutes |
| Security, identity, permission or policy, or an unknown fault | It exits with 1 and **stays stopped** for a person to look at |

Check your host:

```sh
systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus
```

Expect `Restart=no` and `RestartForceExitStatus=75`. Do not add `Restart=always`, a watchdog script or a cron job that restarts it. After an
exit with 1, find the cause, then start it **once**. To hear about a fault early, use the optional
[notification hook](audio-recovery.md#notification-hook-optional).

This rule is for the service that controls the DAC. `Restart=on-failure` can be right for a program that never opens it.

## Upgrades, backups and rollback

**Garage Audio** upgrades by adding a new release directory next to the old one. Never edit a release in place.

1. **Before:** tag and save the running images, and fill in a copy of the
   [`ROLLBACK.md` template](../examples/deploy/ROLLBACK.example.md) while everything still works.
2. **Back up:** stop the service, then save the dashboard state, Music Assistant's data, `/etc/garage-audio`, the systemd units and the network
   helper. `garage-audio backup` alone does **not** cover all of these.
3. **Protect the backup:** it holds credentials. Keep it root-only, with an encrypted copy on another machine.
4. **Switch:** check the new files with `scripts/check-host-config`, start once with the amplifier down, and listen to every speaker at a low
   volume.
5. **Keep the way back** until the new release has survived a reboot and some days of normal use.

The exact commands are in [release upgrades](guides/deployment-and-operations.md#release-upgrades). The rollback template has not been run on
a real host yet, so read it before you need it.

**Generic Linux: updates of the operating system**

- Install security updates, but let kernel and Docker updates happen when you are there. An unattended Docker update can stop the music.
- Install the project's [`needrestart` exception](guides/troubleshooting.md#the-owner-was-restarted-by-a-package-upgrade), so that a library
  update does not restart the audio service.
- Reboot on purpose after a kernel update, with the amplifier off. Then run the
  [health checks](guides/deployment-and-operations.md#routine-health-checks).

## Undo a host change

| Change | Undo |
|---|---|
| USB power rule | Delete `90-usb-dac-power.rules`, reload the rules and plug the DAC in again |
| Governor tried with `tee` | Reboot, or write the old value back |
| Sleep blocked | `sudo systemctl unmask` with the same four targets |
| Login limits | Delete `95-audio.conf` and log in again |
| Docker log limits | Remove the keys, then stop, restart and start as above |
| Journal limit | Delete `size.conf` and restart `systemd-journald`. Deleted entries do not come back |

## Three hosts, three priorities

These are examples of intended use, not customer reports.

- **The dusty workshop mini-PC** plays Spotify all day and has a webcam for the 3D printer. The DAC gets its own port, the webcam moves to
  another controller, and logs get a limit. Real-time settings are not needed.
- **The shared home server** also runs a photo library that uses all memory at night. Memory limits for the photo library help more than any
  audio setting. Nobody schedules a Docker prune.
- **The Raspberry Pi on the patio** is a separate player in a Music Assistant group. It gets a good power supply, a DAC that stays awake, and
  login or service limits for its own player. The full stack stays on the x86_64 PC in the garage.

## Try it, then tell us

| You want to | Do this |
|---|---|
| **Try Garage Audio** | Run the [offline planners](guides/quickstart.md#try-the-offline-planners). No DAC, Docker or root needed |
| **Decide whether it fits** | Read the [FAQ and decision guide](FAQ_AND_DECISION_GUIDE.md) |
| **Build the full system** | Work through the [first-time setup checklist](guides/first-time-setup-checklist.md) |
| **Help others find it** | [Star the repository](https://github.com/blankenshipz/garage-audio) |
| **Share a hardware report** | [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the host, DAC, USB path, kernel and what changed |
| **Improve this guide** | Read [CONTRIBUTING](../CONTRIBUTING.md), then [open a pull request](https://github.com/blankenshipz/garage-audio/pulls) |

**A report of what did not help is useful too.** Remove serial numbers, addresses, host names and tokens before you post. Report a
vulnerability [privately](../SECURITY.md), not in an issue.
