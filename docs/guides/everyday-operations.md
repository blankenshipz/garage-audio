# Everyday operations

What to do when something ordinary happens: the router restarts, the DAC is off, the power fails,
the disk fills up.

> Written by reading the source. The situations are covered by tests with fakes, or not at all; none
> was tried on a real host for this page.

This page is about the full Docker stack, run by `garage-audio-network.service` with the
[recovery drop-in](../operations/install.md#8-owner-unit-and-drop-ins). Without the drop-in the
service neither waits nor retries, records no state and never cleans up receipts.

**Turn the amplifier down before you start or restart the service, and when it is about to come
back by itself.** Spotify can resume a session on its own, so sound can start without anyone
pressing Play.

## At a glance

| What happened | State | What you do |
|---|---|---|
| [The router restarted](#the-router-restarted) | `waiting_for_dhcp` | Nothing. The service resumes by itself |
| [The DAC was off when the service started](#the-dac-was-switched-off) | `waiting_for_device` | Switch it on. The service resumes by itself |
| [The DAC was switched off while the service was running](#the-dac-was-switched-off) | Usually still `ready` | Switch it on, restart the service, press Play |
| [The power failed](#after-a-power-cut) | Depends | Check that the service starts at boot |
| [The disk is filling up](#the-disk-fills-up) | Any | Find out what is using it. Old receipts are removed for you |
| `terminal` or `exhausted` | | The service gave up. Find the cause, then start it once. See [troubleshooting](troubleshooting.md) |

## Reading the status page

When the audio service waits or has given up, the dashboard is down too. The status page still works:

```sh
sudo "$(command -v garage-audio)" status-page          # http://127.0.0.1:8099/ until Ctrl-C
sudo "$(command -v garage-audio)" status-page --once   # print the page and exit
```

To have it always available, also from your phone, install the
[optional unit](cli.md#keeping-it-running).

Read the page from the top: the state, what it means, then **What to do**.

| State | Meaning | Your part |
|---|---|---|
| `starting` | The service is setting up | Wait |
| `ready` | The startup checks passed. This does not prove that Spotify is logged in or that you can hear anything | None |
| `backoff` | Something failed that is worth retrying. Next try after 5, 30, then 120 seconds | Wait. Do not restart |
| `waiting_for_dhcp` | No network address from the router | Check the router and the cable |
| `waiting_for_device` | The DAC is absent or off | Switch it on |
| `stopped` | Someone stopped the service | Start it when you want it |
| `terminal` | A failure that needs a person. It is never retried | Find the cause, then start once |
| `exhausted` | Three retries were not enough | Find the cause, then start once |
| `unknown` | No readable record | Run the page as root, and check that the service has ever run |

- **Retries remaining** counts down from 3. It goes back to 3 after the service has been `ready` for
  6 hours, or when you start the service again. The two waiting states do not use it up.
- **Outage attempts** counts the tries in the current wait. It has no limit.
- **The page shows the last record. It does not prove that the service is running.** Check that with
  `systemctl status garage-audio-network.service`.

## The router restarted

**Usually you do nothing.** The audio system has its own network address, separate from the host's,
which it gets from your router by DHCP.

- **The router was back before the lease ran out, with the same address:** the service keeps running.
- **The lease was lost:** the service stops the audio and shows `waiting_for_dhcp`. It tries again
  after 5, 30, 60 and 120 seconds, then every 300 seconds, without a limit. Allow a little over
  5 minutes after the router is back.
- **The router gave out a different address:** the service sets itself up again with the new one and
  shows `backoff` meanwhile. This uses one of the three retries. A
  [DHCP reservation](#give-the-audio-system-a-fixed-address) avoids it.

Do not restart the service while it waits; that gains nothing before the router is ready. Playback
needs a new Play afterwards, which Spotify may send by itself.

If it still waits long after the router is back, check the cable and whether the router has free
addresses. Details: [recovery](../audio-recovery.md).

## The DAC was switched off

**Off when the service starts:** the state is `waiting_for_device`. The service tries again with the
same delays as above, without a limit. Switch the DAC on and it continues within 5 minutes. To
continue at once:

```sh
sudo systemctl restart garage-audio-network.service
```

**Switched off while the service runs:** playback stops with the reason `device_missing`. If nothing
was playing, you notice at the next Play, which is refused. The service itself keeps running, so the
status page can still say `ready`. Switch the DAC on, restart the service with the command above,
then press Play.

If you switch the DAC off every night, the simplest routine is to switch it on first and restart the
service afterwards.

A DAC that is connected but does not match the device policy is an error, not a wait. The state is
then `terminal`. See [hardware profiles](../hardware-profiles.md).

## After a power cut

1. **Turn the amplifier down before the host has started.**
2. Check whether the service starts at boot:

   ```sh
   systemctl is-enabled garage-audio-network.service
   ```

   `disabled` means that you start it yourself: `sudo systemctl start garage-audio-network.service`.
   The install procedure leaves it disabled on purpose, because enabling it accepts that
   [sound can start at every boot](../operations/install.md#9-first-start).
3. If it is enabled, give it time. The host often boots faster than the router. The service then
   shows `waiting_for_dhcp` and continues by itself, and `waiting_for_device` works the same way for
   a DAC that is still off.
4. Check `systemctl status garage-audio-network.service`, then the status page.

**Until the service starts, the status page shows the record from before the power cut**, possibly
`ready`. The page adds a note when it can tell that the host has restarted, but it cannot always
tell. Trust `systemctl status`.

You need not clean anything up. The containers of the interrupted run do not start again by
themselves, and the next start removes them. A dashboard that you run
[alone](cli.md#without-a-dac-the-dashboard-alone) is different: Docker starts it again at boot.

## The disk fills up

Each start of the audio system, including each retry, creates a directory of receipts,
`/var/lib/garage-audio-network/generation-<number>`. **Old ones are removed automatically at the next
start**, so many retries do not fill the disk with them.

What stays:

- receipts that are among the **newest 20** and also **no older than 30 days**. A receipt that fails
  either test is removed;
- always, whatever the age: the current receipt, the newest one, and the newest one that records a
  failure, so that you can still see what went wrong.

The same step removes stopped containers and unused networks of earlier runs. It spends at most about
20 seconds on that and leaves the rest for the next start. While the service runs without a restart,
nothing is removed.

It does **not** clean up:

| What | Look with |
|---|---|
| Docker images from earlier builds | `sudo docker system df` |
| The `audio-evidence` volume, which gets a few small files at each Play | `sudo docker system df --verbose` |
| Measurements and other dashboard records | `sudo du -sh <GARAGE_DASHBOARD_DATA_DIR>` |
| Backups you made | Where you put them |
| The system journal | `journalctl --disk-usage` |

To see how much the receipts use: `sudo du -sh /var/lib/garage-audio-network`.

**Do not run `docker system prune`, `docker image prune --all` or `docker volume prune` to make
room**, least of all while the service is stopped. The images were built on this host and the service
never downloads them, so it cannot start without them. The volumes hold your accepted DSP
configuration. Remove single old images by id, and compare them first with the ids in
`/etc/garage-audio/audio-boot.json`.

Do not delete the receipts of a running service, and copy the newest failed one before you clean up
by hand: you need it for a bug report. Receipts are private; do not publish them.

## Give the audio system a fixed address

If the router hands out a different address, the music stops while the service sets itself up again. A
DHCP reservation on the router prevents that. The reservation belongs to the **carrier MAC address**,
which you chose during installation. It is not the MAC address of the host's network card.

1. Read the carrier MAC address, `<CARRIER_MAC>` below:

   ```sh
   sudo python3 -c 'import json; print(json.load(open("/etc/garage-audio/audio-boot.json"))["carrier_mac"])'
   ```

2. While the service is `ready`, read its current address. It is the value of `ip`:

   ```sh
   sudo sh -c 'cat "$(ls -td /var/lib/garage-audio-network/generation-* | head -1)/lease.json"'
   ```

3. On the router, reserve that address for `<CARRIER_MAC>`. Find the device by its MAC address, not
   by its name. Each router calls this differently: "address reservation", "static lease", "static
   DHCP".
4. If you reserved the current address, you are done. If you chose another one, turn the amplifier
   down and restart the service, so that the change happens now and not in the middle of a song.

Keep `carrier_mac` as it is: with another value the router sees a new device, and the reservation no
longer applies. Two installations on one network need different values. The rules are in
[porting](../operations/porting.md).

**Reserve the host's own address too.** The dashboard uses the host's address (for example
`http://192.0.2.10:8098`), which is written in your environment file as `GARAGE_LAN_IP`. That
reservation belongs to the MAC address of `<PARENT_INTERFACE>`, shown by
`ip link show <PARENT_INTERFACE>`.
